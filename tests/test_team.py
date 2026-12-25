"""M2 Team: tenant scoping, sign-in and roles, audit, tenants and review, against Postgres.

Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set. Each class works in its own new database.
"""
import json
import re
import unittest
from pathlib import Path

from evalsuite import api

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase, local_client

try:
    from evalservice import scoped
except ImportError:  # the service packages are optional
    scoped = None

SERVICE = ROOT / "evalservice"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def inline_cases():
    """The sample cases as the HTTP API takes them: each inventory inline, not a file path."""
    cases = []
    for path in sorted((ROOT / "cases").glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if "inventory_ref" in raw:
            ref = path.parent / raw.pop("inventory_ref")
            raw["inventory"] = json.loads(ref.read_text(encoding="utf-8"))
        cases.append(raw)
    return cases


def tenant_tables(conn):
    """Every table with a tenant_id column, and whether row-level security is on."""
    return {r["table_name"]: r["rls"] for r in conn.execute(
        "SELECT c.table_name, k.relrowsecurity AS rls FROM information_schema.columns c "
        "JOIN pg_class k ON k.relname = c.table_name AND k.relkind = 'r' "
        "JOIN pg_namespace n ON n.oid = k.relnamespace AND n.nspname = c.table_schema "
        "WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id'").fetchall()}


@NEEDS_DB
class TenantScoping(unittest.TestCase):
    """M2.1: row-level security, the scoped layer and the first write route (PL1.R1, R2)."""

    @classmethod
    def setUpClass(cls):
        from evalservice import db
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        cls.client = local_client(cls.database.url)
        cls.addClassCleanup(cls.client.close)

    def connect(self):
        from evalservice import db
        return db.connect(self.database.url)

    def test_every_tenant_table_has_row_level_security_and_a_policy(self):
        import psycopg
        with psycopg.connect(self.database.url) as conn:
            conn.row_factory = __import__("psycopg.rows").rows.dict_row
            tables = tenant_tables(conn)
            policies = {r["tablename"] for r in conn.execute(
                "SELECT tablename FROM pg_policies WHERE policyname = 'tenant_isolation'")}
        self.assertGreaterEqual(len(tables), 10)
        self.assertEqual([t for t, on in tables.items() if not on], [])
        self.assertEqual(sorted(set(tables) - policies), [])

    def test_without_a_context_the_service_role_sees_no_row(self):
        with self.connect() as conn:
            self.assertEqual(conn.execute("SELECT * FROM tenants").fetchall(), [])
            self.assertEqual(len(scoped.rows(conn, scoped.cli("local"),
                                             "SELECT * FROM tenants")), 1)

    def test_a_row_for_another_tenant_cannot_be_written(self):
        import psycopg
        with self.connect() as conn, self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with scoped.tx(conn, scoped.cli("local")):
                conn.execute("INSERT INTO datasets VALUES ('other', 'smuggled')")

    def test_post_evaluations_stores_what_the_sdk_grades(self):
        cases = inline_cases()
        first = self.client.post("/api/v1/evaluations", json={"cases": cases})
        self.assertEqual(first.status_code, 201, first.text)
        eid = first.json()["evaluation_id"]
        again = self.client.post("/api/v1/evaluations", json={"cases": cases})
        self.assertEqual((again.status_code, again.json()),
                         (200, {"evaluation_id": eid, "outcome": "exists"}))
        expected = api.evaluate_cases(api.parse_cases(cases))
        with self.connect() as conn:
            stored = scoped.row(conn, scoped.cli("local"), "SELECT report, started_by FROM "
                                "evaluations WHERE evaluation_id = %s", (eid,))
        self.assertEqual(canonical(stored["report"]), canonical(expected))
        self.assertEqual(stored["started_by"], "local")
        cli = api.evaluate(ROOT / "cases")
        self.assertEqual(stored["report"]["summary"], cli["summary"])
        self.assertEqual(canonical(stored["report"]["groups"]), canonical(cli["groups"]))

    def test_bad_cases_are_a_400_and_a_file_reference_is_refused(self):
        bad = self.client.post("/api/v1/evaluations", json={"cases": [{"case_id": "x"}]})
        self.assertEqual((bad.status_code, bad.json()["code"]), (400, "invalid"))
        raw = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
        ref = self.client.post("/api/v1/evaluations", json={"cases": [raw]})
        self.assertEqual(ref.status_code, 400)
        self.assertIn("inventory_ref is not accepted", ref.json()["error"])
        extra = self.client.post("/api/v1/evaluations", json={"cases": [raw], "tenant": "x"})
        self.assertEqual(extra.status_code, 400, "the body cannot name a tenant (PL1.R2)")

    def test_local_mode_serves_loopback_only_and_writes_need_the_csrf_header(self):
        from fastapi.testclient import TestClient
        remote = TestClient(self.client.app, client=("10.1.2.3", 50000))
        self.addCleanup(remote.close)
        self.assertEqual(remote.get("/api/v1/evaluations").status_code, 401)
        bare = TestClient(self.client.app, client=("127.0.0.1", 50000))
        self.addCleanup(bare.close)
        self.assertEqual(bare.get("/api/v1/evaluations").status_code, 200)
        refused = bare.post("/api/v1/evaluations", json={"cases": inline_cases()})
        self.assertEqual((refused.status_code, refused.json()["code"]), (403, "forbidden"))

    def test_a_body_over_the_limit_is_refused_before_it_is_read(self):
        from fastapi.testclient import TestClient
        from evalservice import app as service, config
        limited = service.create_app(self.database.url, migrate_on_start=False,
                                     settings=config.Settings(database_url=self.database.url,
                                                              max_body_bytes=1000))
        client = TestClient(limited, client=("127.0.0.1", 50000))
        self.addCleanup(client.close)
        response = client.post("/api/v1/evaluations", content=b"{" + b" " * 5000 + b"}",
                               headers={"Content-Type": "application/json"})
        self.assertEqual((response.status_code, response.json()["code"]), (413, "too_large"))

    def test_only_tenants_py_may_leave_the_tenant_scope(self):
        users = [p.name for p in SERVICE.rglob("*.py")
                 if re.search(r"platform_tx|evals_platform", p.read_text(encoding="utf-8"))]
        self.assertTrue(set(users) <= {"scoped.py", "tenants.py"}, users)


@NEEDS_DB
class UpgradeFromM1(unittest.TestCase):
    def test_the_m2_migrations_keep_every_m1_row(self):
        import psycopg
        from evalservice import db
        database = TempDatabase()
        self.addCleanup(database.drop)
        db.migrate(database.url, until="0002_app_role")
        tables = ("tenants", "datasets", "dataset_versions")
        with psycopg.connect(database.url, autocommit=True) as conn:
            conn.execute("INSERT INTO datasets VALUES ('local', 'cases')")
            conn.execute("INSERT INTO dataset_versions (tenant_id, dataset_id, version_id, "
                         "case_count, splits, members) VALUES ('local', 'cases', 'v', 0, "
                         "'{}', '{}')")
            before = {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
        self.assertIn("0003_tenancy", db.migrate(database.url))
        with psycopg.connect(database.url) as conn:
            after = {t: [r[:len(before[t][0])] for r in conn.execute(f"SELECT * FROM {t}")]
                     for t in tables}
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
