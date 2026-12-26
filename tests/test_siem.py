"""Backlog B8.1: the audit log streamed to a SIEM (PL3.R5).

The line format and the settings need no database; the Forward class is skipped like
test_service.py unless the service packages are installed and EVALS_TEST_DATABASE_URL is set.
"""
import json
import os
import unittest
from importlib.util import find_spec
from types import SimpleNamespace as NS
from unittest import mock

from .test_service import NEEDS_DB, TempDatabase

ROW = {"tenant_id": "acme", "seq": 3, "at": "2026-12-26T10:00:00.123456Z", "actor": "user:u_1",
       "action": "evaluation.start", "target": "evaluation:abc", "input_hash": "1" * 64,
       "prev_hash": "2" * 64, "hash": "3" * 64}


class FakeHttp:
    def __init__(self, status=200):
        self.status, self.posts = status, []

    def post(self, url, content, headers):
        self.posts.append((url, [json.loads(x) for x in content.decode().split("\n")], headers))
        return NS(status_code=self.status)


class Format(unittest.TestCase):

    def test_pl3_r5_a_row_is_an_hec_event_with_no_input(self):
        from evalservice import siem
        found = json.loads(siem.line(ROW))
        self.assertEqual((found["source"], found["sourcetype"]), ("agent-evals", "agent-evals:audit"))
        self.assertEqual(found["event"], ROW)
        self.assertAlmostEqual(found["time"], 1798279200.123456, places=5)

    @unittest.skipUnless(find_spec("httpx"), "needs requirements-service.txt (httpx)")
    def test_pl3_r5_a_refused_post_names_the_status_only(self):
        from evalservice import siem
        settings = NS(siem_url="https://siem.example.com/services/collector",
                      siem_authorization="Splunk tok-123")
        http = FakeHttp()
        siem.post(http, settings, [siem.line(ROW)])
        self.assertEqual(http.posts[0][2]["Authorization"], "Splunk tok-123")
        with self.assertRaises(siem.SiemError) as failed:
            siem.post(FakeHttp(503), settings, [siem.line(ROW)])
        self.assertEqual(str(failed.exception), "the SIEM answered 503")

    def test_pl3_r5_the_url_is_checked_and_the_header_is_not_shown(self):
        from evalservice import config
        for bad in ("ftp://siem", "https://user:pw@siem.example.com", "siem.example.com"):
            with self.subTest(bad=bad), mock.patch.dict(os.environ, {"EVALS_SIEM_URL": bad}), \
                    self.assertRaises(ValueError):
                config.from_env()
        with mock.patch.dict(os.environ, {"EVALS_SIEM_URL": "http://vector:8080/audit",
                                          "EVALS_SIEM_AUTHORIZATION": "Bearer hidden"}):
            settings = config.from_env()
        self.assertEqual(settings.siem_url, "http://vector:8080/audit")
        self.assertNotIn("hidden", repr(settings))


@NEEDS_DB
class Forward(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from evalservice import config, db
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        cls.settings = config.Settings(database_url=cls.database.url,
                                       siem_url="https://siem.example.com/collector",
                                       siem_authorization="Splunk tok")

    @classmethod
    def owner(cls, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(cls.database.url, row_factory=dict_row) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def setUp(self):
        for table in ("siem_cursors", "audit_events", "audit_heads"):
            self.owner(f"DELETE FROM {table}")
        for tenant in ("acme", "globex"):
            self.owner("INSERT INTO tenants VALUES (%s, %s) ON CONFLICT DO NOTHING",
                       (tenant, tenant.title()))

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def write(self, tenant, n):
        from evalservice import audit, scoped
        from evalservice.scoped import TenantContext
        conn = self.connect()
        for i in range(n):
            with scoped.tx(conn, TenantContext(tenant, "admin", "test")):
                audit.record(conn, TenantContext(tenant, "admin", "test"), "test.write",
                             f"thing:{i}", {"secret": "never-sent", "n": i})

    def test_pl3_r5_every_chain_is_sent_in_order_once(self):
        from evalservice import siem
        self.write("acme", 3)
        self.write("globex", 2)
        http = FakeHttp()
        self.assertEqual(siem.forward_all(self.connect(), self.settings, http), 5)
        by_tenant = {p[1][0]["event"]["tenant_id"]: [e["event"]["seq"] for e in p[1]]
                     for p in http.posts}
        self.assertEqual(by_tenant, {"acme": [1, 2, 3], "globex": [1, 2]})
        self.assertNotIn("never-sent", json.dumps(http.posts))
        self.assertEqual(siem.forward_all(self.connect(), self.settings, http), 0)
        self.write("acme", 1)
        siem.forward_all(self.connect(), self.settings, http)
        self.assertEqual([e["event"]["seq"] for e in http.posts[-1][1]], [4])
        stored = {r["tenant_id"]: r["seq"] for r in self.owner("SELECT * FROM siem_cursors")}
        self.assertEqual(stored, {"acme": 4, "globex": 2})

    def test_pl3_r5_a_failed_post_is_sent_again(self):
        from evalservice import siem
        self.write("acme", 2)
        with self.assertLogs("evalservice.siem", "WARNING") as logged:
            self.assertEqual(siem.forward_all(self.connect(), self.settings, FakeHttp(500)), 0)
        self.assertIn("the SIEM answered 500", logged.output[0])
        self.assertEqual(self.owner("SELECT * FROM siem_cursors"), [])
        http = FakeHttp()
        self.assertEqual(siem.forward_all(self.connect(), self.settings, http), 2)

    def test_pl3_r5_batches_and_no_url_sends_nothing(self):
        from evalservice import siem
        self.write("acme", 5)
        http = FakeHttp()
        self.assertEqual(siem.forward_all(self.connect(), self.settings.with_(siem_url=None),
                                          http), 0)
        self.assertEqual(http.posts, [])
        with mock.patch.object(siem, "BATCH", 2):
            sizes = [siem.forward_all(self.connect(), self.settings, http) for _ in range(4)]
        self.assertEqual(sizes, [2, 2, 1, 0])


if __name__ == "__main__":
    unittest.main()
