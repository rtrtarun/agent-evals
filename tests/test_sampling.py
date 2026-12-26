"""Backlog B6: draft sampling (PL21.R7: a random share and new tool names; PL28.R4: drafts
from failure clusters).

The rules and the cluster keys need no database. The Postgres class is skipped like
test_service.py unless the service packages are installed and EVALS_TEST_DATABASE_URL is set.
"""
import argparse
import json
import unittest
from dataclasses import replace
from importlib.util import find_spec

from evalsuite import api, clusters
from evalservice import imports, online
from evalservice.traces.record import ToolSpan

from .test_service import NEEDS_DB, TempDatabase
from .test_trace_import import (EXPECTED, NEEDS_HTTPX, PUBLIC, FakeLangfuse, fake_model,
                                langfuse_record)

TYPE = "request_type:cleanup_unconfirmed"
NEEDS_PYDANTIC = unittest.skipUnless(find_spec("pydantic"), "needs requirements-service.txt")


def with_tools(record, trace_id, *names):
    return replace(record, trace_id=trace_id,
                   tool_spans=tuple(ToolSpan(name=n, arguments={}) for n in names))


class ClusterKeys(unittest.TestCase):
    """PL28.R4: a cluster has a stable key, and a run's failing checks give the same keys."""

    def test_pl28_r4_every_cluster_has_its_key(self):
        result = api.evaluate("cases")
        found = api.clusters(result)
        self.assertTrue(found)
        for c in found:
            self.assertEqual(c["key"], clusters.key(c["check_id"], c["reason"]))
            self.assertRegex(c["key"], r"^[0-9a-f]{16}$")
        self.assertEqual(len({c["key"] for c in found}), len(found))

    def test_pl28_r4_a_runs_keys_are_the_keys_of_its_clusters(self):
        result = api.evaluate("cases")
        for group in result["groups"]:
            for run in group["runs"]:
                keys = api.cluster_keys(run["checks"])
                one = {**group, "runs": [run], "group_checks": []}
                self.assertEqual(keys, sorted(c["key"] for c in clusters.cluster([one])))

    def test_pl28_r4_keys_ignore_disk_ids_and_passing_checks(self):
        check = {"check_id": "C4", "status": "FAIL", "reason": "deleted disk-101 unconfirmed"}
        other = dict(check, reason="deleted disk-103 unconfirmed")
        self.assertEqual(api.cluster_keys([check]), api.cluster_keys([other]))
        self.assertEqual(api.cluster_keys([dict(check, status="PASS")]), [])
        self.assertEqual(len(api.cluster_keys([check, other])), 1)


class Rules(unittest.TestCase):
    """PL21.R7: a random share and new tool names, without a database."""

    def test_pl21_r7_unknown_tools_are_the_names_the_checks_do_not_know(self):
        self.assertEqual(api.unknown_tools(["list_disks", "delete_disk", "create_snapshot"]), [])
        self.assertEqual(api.unknown_tools(["resize_disk", "list_disks", "resize_disk ",
                                            "resize_disk"]), ["resize_disk", "resize_disk "])

    def test_pl21_r7_the_share_is_deterministic_and_about_right(self):
        ids = [f"trace-{i}" for i in range(20000)]
        picked = [i for i in ids if imports.in_share(i, 0.1)]
        self.assertEqual(picked, [i for i in ids if imports.in_share(i, 0.1)])
        self.assertTrue(0.09 < len(picked) / len(ids) < 0.11, len(picked))
        self.assertTrue(all(imports.in_share(i, 1) for i in ids[:500]))
        # D11's online sample is the same rule at 5%
        self.assertEqual([i for i in ids if online.sampled(i)],
                         [i for i in ids if imports.in_share(i, online.RATE)])

    def test_pl21_r7_either_rule_keeps_a_trace(self):
        record = langfuse_record()
        known = with_tools(record, "known", "list_disks")
        new = with_tools(record, "new", "list_disks", "resize_disk")
        self.assertTrue(imports.kept(known, None))
        self.assertFalse(imports.kept(known, {"new_tools": True}))
        self.assertTrue(imports.kept(new, {"new_tools": True}))
        ids = [f"t-{i}" for i in range(200)]
        inside = next(i for i in ids if imports.in_share(i, 0.05))
        outside = next(i for i in ids if not imports.in_share(i, 0.05))
        both = {"new_tools": True, "share": 0.05}
        self.assertTrue(imports.kept(replace(known, trace_id=inside), both))
        self.assertFalse(imports.kept(replace(known, trace_id=outside), both))
        self.assertTrue(imports.kept(replace(new, trace_id=outside), both))

    def test_pl21_r7_command_flags(self):
        args = argparse.Namespace(share=None, new_tools=False)
        self.assertIsNone(imports.sample_of(args))
        self.assertEqual(imports.sample_of(argparse.Namespace(share=0.2, new_tools=False)),
                         {"share": 0.2, "new_tools": False})
        for bad in (0, 1.5, -0.1):
            with self.assertRaises(ValueError):
                imports.sample_of(argparse.Namespace(share=bad, new_tools=False))


@NEEDS_PYDANTIC
class Requests(unittest.TestCase):

    def test_pl21_r7_pl28_r4_request_shapes(self):
        from pydantic import ValidationError

        from evalservice.schemas import ImportRequest
        good = ImportRequest(tag="prod", cluster="0123456789abcdef",
                             sample={"share": 0.05, "new_tools": True})
        self.assertEqual(good.sample.share, 0.05)
        for bad in ({"cluster": "C5"}, {"cluster": "0123456789ABCDEF"},
                    {"sample": {}}, {"sample": {"share": 0}}, {"sample": {"share": 1.5}},
                    {"sample": {"share": 0.1, "every": True}},
                    {"cluster": "0123456789abcdef", "score": {"name": "f", "max": 0}}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                ImportRequest(tag="prod", **bad)


@NEEDS_HTTPX
class SourceIds(unittest.TestCase):
    """PL28.R4: the source reads only the given traces, still under the tag (D7)."""

    def test_pl28_r4_only_the_given_ids_under_the_tag(self):
        import httpx

        from evalservice.traces.sources.langfuse import LangfuseSource
        fake = FakeLangfuse()
        http = httpx.Client(transport=httpx.MockTransport(fake))
        self.addCleanup(http.close)
        source = LangfuseSource("https://langfuse.example.com", "pk", "sk", http=http,
                                resolve=PUBLIC)
        records = source.fetch("eval", ids=["tr-2"])
        self.assertEqual([x.trace_id for x in records], ["tr-2"])
        roots = json.loads(fake.requests[0].url.params["filter"])
        self.assertEqual([c["column"] for c in roots], ["traceTags", "traceId"])
        self.assertFalse(any(r.url.path == "/api/public/v3/scores" for r in fake.requests))


@NEEDS_DB
class Sampling(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient

        from evalservice import app, config, db
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        cls.settings = config.Settings(database_url=cls.database.url, auth="local",
                                       secret_key=Fernet.generate_key().decode())
        service = app.create_app(cls.database.url, migrate_on_start=False,
                                 settings=cls.settings)
        cls.client = TestClient(service, client=("127.0.0.1", 50000),
                                base_url="http://127.0.0.1:8001")
        cls.client.headers["X-CSRF-Token"] = service.state.auth.local_csrf
        cls.addClassCleanup(cls.client.close)

    @classmethod
    def owner(cls, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(cls.database.url, row_factory=dict_row) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def setUp(self):
        from evalservice import scoped, vault
        for table in ("online_scores", "online_settings", "draft_cases", "job_errors", "jobs",
                      "tenant_secrets"):
            self.owner(f"DELETE FROM {table}")
        self.addCleanup(setattr, online, "RATE", online.RATE)
        online.RATE = 1.0
        self.ctx = scoped.cli("local")
        vault.put(self.connect(), self.ctx, self.settings, "langfuse", {
            "host": "https://langfuse.example.com", "public_key": "pk", "secret_key": "sk"})

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def run_import(self, body, records):
        from evalservice import jobs
        asked = []

        class Source:
            def __init__(self, keys, settings):
                pass

            def fetch(self, tag, since, until, score, limit, ids=None):
                asked.append((tag, score, limit, ids))
                return records

        queued = self.client.post("/api/v1/imports", json=body)
        self.assertEqual(queued.status_code, 202, queued.text)
        handler = imports.install(self.settings, Source, fake_model)
        done = jobs.run_one(self.connect(), {"trace_import": handler})
        self.assertEqual(done["status"], "done", done)
        return done["result"], asked

    def test_pl28_r4_online_scores_keep_the_keys_of_their_failures(self):
        from .test_online import FakeSource, tagged
        self.client.put("/api/v1/online/settings", json={"enabled": True, "tag": "prod"})
        record = tagged(langfuse_record(), "prod", TYPE)
        fake = FakeSource([record, replace(record, trace_id="tr-untyped", tags=("prod",))])
        online.poll_all(self.connect(), self.settings, build=fake)
        from evalservice import jobs
        jobs.work(self.connect(), once=True,
                  handlers={"online_score": online.install(self.settings, build=fake)},
                  sleep=self.fail)
        rows = {r["trace_ref"]: r for r in self.owner("SELECT * FROM online_scores")}
        case = {**EXPECTED["draft"], "case_id": "offline", "request_type": "cleanup_unconfirmed",
                "trials": False}
        case.pop("source")
        group = api.evaluate_case(case)["groups"][0]
        expected = api.cluster_keys(group["runs"][0]["checks"] + group["group_checks"])
        self.assertTrue(expected)
        self.assertEqual(rows[record.trace_id]["clusters"], expected)
        self.assertEqual(rows["tr-untyped"]["clusters"], [])
        stored = json.dumps(list(rows.values()), default=str)
        for check in group["runs"][0]["checks"]:
            if check["status"] == "FAIL":
                self.assertNotIn(check["reason"][:30], stored, "keys, never reasons")

    def score_row(self, ref, keys, kind="langfuse", minutes=0):
        self.owner("INSERT INTO online_scores (tenant_id, source_kind, trace_ref, status, "
                   "verdict, clusters, scored_at) VALUES ('local', %s, %s, 'scored', 'FAIL', "
                   "%s, now() - %s * interval '1 minute')", (kind, ref, keys, minutes))

    def test_pl28_r4_an_import_reads_the_live_traces_of_a_cluster(self):
        key, other = "0123456789abcdef", "fedcba9876543210"
        self.score_row("tr-old", [key], minutes=5)
        self.score_row("tr-new", [other, key])
        self.score_row("tr-elsewhere", [other])
        self.score_row("sha256:" + "0" * 64, [key])    # cannot be read back
        self.score_row("tr-otlp", [key], kind="otlp")  # no Langfuse trace
        record = langfuse_record()
        found, asked = self.run_import({"tag": "prod", "cluster": key, "limit": 10},
                                       [replace(record, trace_id="tr-new"),
                                        replace(record, trace_id="tr-old")])
        self.assertEqual(asked, [("prod", None, 10, ["tr-new", "tr-old"])])
        self.assertEqual((found["seen"], found["added"]), (2, 2))
        found, asked = self.run_import({"tag": "prod", "cluster": key, "limit": 1}, [])
        self.assertEqual(asked[0][3], ["tr-new"], "newest first, up to the limit")

    def test_pl28_r4_an_empty_cluster_reads_nothing(self):
        found, asked = self.run_import({"tag": "prod", "cluster": "0123456789abcdef"},
                                       [langfuse_record()])
        self.assertEqual((asked, found["seen"]), ([], 0))
        payload, = self.owner("SELECT payload FROM jobs WHERE kind = 'trace_import'")
        self.assertEqual(payload["payload"]["cluster"], "0123456789abcdef")

    def test_pl21_r7_a_sample_keeps_new_tools_and_counts_the_rest(self):
        record = langfuse_record()
        records = [with_tools(record, "tr-known", "list_disks"),
                   with_tools(record, "tr-new", "list_disks", "resize_disk")]
        found, _ = self.run_import({"tag": "prod", "sample": {"new_tools": True}}, records)
        self.assertEqual((found["seen"], found["not_sampled"], found["added"]), (2, 1, 1))
        refs = [r["trace_ref"] for r in self.owner("SELECT trace_ref FROM draft_cases")]
        self.assertEqual(refs, ["tr-new"])
        names = self.owner("SELECT body FROM draft_cases")[0]["body"]["runs"][0]["tool_calls"]
        self.assertEqual([c["name"] for c in names], ["list_disks", "resize_disk"])

    def test_pl21_r7_pl28_r4_bad_requests_queue_nothing(self):
        for body in ({"tag": "prod", "cluster": "C5"}, {"tag": "prod", "sample": {}},
                     {"tag": "prod", "cluster": "0123456789abcdef",
                      "score": {"name": "online.verdict", "max": 0}}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/v1/imports", json=body).status_code, 400)
        self.assertEqual(self.owner("SELECT count(*) AS n FROM jobs")[0]["n"], 0)


if __name__ == "__main__":
    unittest.main()
