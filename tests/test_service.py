"""M1.2 service: migrations, ingest and the read-only /api/v1, against a real Postgres.

Skipped unless the service packages are installed (requirements-service.txt) and
EVALS_TEST_DATABASE_URL names a Postgres the test may create databases on, for example
the one in deploy/local. Each test class works in its own new database, dropped after.
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path

from evalsuite import api, compare, manifest

try:
    from evalservice import scoped
except ImportError:  # the service packages are optional
    scoped = None

from .helpers import ROOT

HAS_SERVICE = all(importlib.util.find_spec(m) for m in ("fastapi", "psycopg", "httpx"))
ADMIN_URL = os.environ.get("EVALS_TEST_DATABASE_URL")
NEEDS_DB = unittest.skipUnless(HAS_SERVICE and ADMIN_URL,
                               "needs requirements-service.txt and EVALS_TEST_DATABASE_URL")


def write_reports(folder, cases_dir=ROOT / "cases"):
    """What python -m evalsuite run and compare v1 v2 write, into folder."""
    cases, versions = api.load(cases_dir), api.load_versions(cases_dir)
    result, man = api.evaluate_cases(cases, with_manifest=True, versions=versions)
    api.write_report(result, folder)
    manifest.write(man, folder)
    compare.write(api.compare_cases(cases, "v1", "v2", versions), folder)
    return result, man


def as_json(value):
    """What a value looks like after a JSON round trip (tuples become lists)."""
    return json.loads(json.dumps(value))


def local_client(url, **options):
    """A TestClient in local mode, from a loopback address, sending the CSRF header."""
    from fastapi.testclient import TestClient
    from evalservice import app, config
    service = app.create_app(url, migrate_on_start=False,
                             settings=config.Settings(database_url=url, auth="local"), **options)
    client = TestClient(service, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8001")
    client.headers["X-CSRF-Token"] = service.state.auth.local_csrf
    return client


MIGRATIONS = sorted(p.stem for p in (ROOT / "evalservice" / "migrations").glob("*.sql"))


class TempDatabase:
    """A new empty database on the test server; its URL, and drop() to remove it."""

    def __init__(self):
        import psycopg
        from psycopg.conninfo import make_conninfo, conninfo_to_dict
        self.name = f"evals_test_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
            conn.execute(f'CREATE DATABASE "{self.name}"')
        params = conninfo_to_dict(ADMIN_URL)
        params["dbname"] = self.name
        self.url = make_conninfo(**params)

    def drop(self):
        import psycopg
        with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')


@NEEDS_DB
class Migrations(unittest.TestCase):
    def setUp(self):
        self.database = TempDatabase()
        self.addCleanup(self.database.drop)

    def test_apply_on_empty_then_again_with_no_change(self):
        from evalservice import db
        self.assertEqual(db.migrate(self.database.url), MIGRATIONS)
        self.assertEqual(db.migrate(self.database.url), [])
        from evalservice import scoped
        with db.connect(self.database.url) as conn:
            tenants = scoped.rows(conn, scoped.cli("local"), "SELECT tenant_id FROM tenants")
            unscoped = conn.execute("SELECT tenant_id FROM tenants").fetchall()
        self.assertEqual(tenants, [{"tenant_id": "local"}])
        self.assertEqual(unscoped, [], "row-level security: no context, no rows")

    def test_a_changed_applied_migration_is_refused(self):
        import psycopg
        from evalservice import db
        db.migrate(self.database.url)
        with psycopg.connect(self.database.url, autocommit=True) as conn:
            conn.execute("UPDATE schema_migrations SET sha256 = 'x' WHERE name = '0001_init'")
        with self.assertRaisesRegex(db.MigrationError, "0001_init changed"):
            db.migrate(self.database.url)


@NEEDS_DB
class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from evalservice import db, ingest
        cls.database = TempDatabase()
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        cls.addClassCleanup(cls.database.drop)
        cls.reports = Path(holder.name) / "reports"
        cls.result, cls.manifest = write_reports(cls.reports)
        db.migrate(cls.database.url)
        with db.connect(cls.database.url) as conn:
            cls.eid, cls.outcome = ingest.store(conn, ingest.load(cls.reports, ROOT / "cases"))
        cls.client = local_client(cls.database.url)
        cls.addClassCleanup(cls.client.close)

    def get(self, path, status=200, **params):
        response = self.client.get(f"/api/v1{path}", params=params)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_ingested_numbers_equal_report_json(self):
        self.assertEqual(self.outcome, "stored")
        [listed] = self.get("/evaluations")
        self.assertEqual(listed["evaluation_id"], self.eid)
        self.assertEqual(listed["verdicts"], self.result["summary"]["verdicts"])
        self.assertEqual(listed["runs"], 55)
        self.assertEqual(listed["versions"], ["examples", "v1", "v2"])
        one = self.get(f"/evaluations/{self.eid}")
        for key in ("summary", "reliability", "human_review_queue", "label_mismatches"):
            self.assertEqual(one[key], self.result[key], key)
        self.assertEqual(one["manifest"], self.manifest)
        self.assertEqual(one["comparisons"], [{"base": "v1", "new": "v2"}])
        stored = {(r["case_id"], r["version"], r["run_id"]): r["verdict"]
                  for r in self.get(f"/evaluations/{self.eid}/runs")}
        expected = {(g["case_id"], r["version"], r["run_id"]): r["verdict"]
                    for g in self.result["groups"] for r in g["runs"]}
        self.assertEqual(stored, expected)

    def test_ingesting_twice_stores_one_evaluation(self):
        from evalservice import db, ingest
        with db.connect(self.database.url) as conn:
            again = ingest.store(conn, ingest.load(self.reports, ROOT / "cases"))
            count = scoped.row(conn, scoped.cli("local"),
                               "SELECT count(*) AS n FROM evaluations")["n"]
        self.assertEqual(again, (self.eid, "exists"))
        self.assertEqual(count, 1)

    def test_a_different_report_under_the_same_manifest_is_a_conflict(self):
        from evalservice import db, ingest
        loaded = ingest.load(self.reports, ROOT / "cases")
        loaded["report"]["groups"][0]["runs"][0]["verdict"] = "FAIL"
        with db.connect(self.database.url) as conn, \
                self.assertRaisesRegex(ingest.IngestError, "different report"):
            ingest.store(conn, loaded)

    def test_reports_from_other_cases_are_refused(self):
        from evalservice import ingest
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        cases = Path(holder.name) / "cases"
        shutil.copytree(ROOT / "cases", cases)
        shutil.copytree(ROOT / "data", Path(holder.name) / "data")
        (cases / "savings.json").unlink()
        with self.assertRaisesRegex(ingest.IngestError, "case_set_hash differs"):
            ingest.load(self.reports, cases)

    def test_run_filters_and_detail(self):
        base = f"/evaluations/{self.eid}/runs"
        failing = self.get(base, verdict="FAIL")
        self.assertEqual(len(failing), self.result["summary"]["verdicts"]["FAIL"])
        c4 = self.get(base, check="C4")
        self.assertTrue(c4 and all("C4" in r["failing_checks"] for r in c4))
        self.assertEqual({r["version"] for r in self.get(base, version="v2")}, {"v2"})
        self.assertEqual(self.get(base, label_mismatch="true"), [])
        self.assertEqual({r["case_id"] for r in self.get(base, case_id="savings")}, {"savings"})
        detail = self.get(f"{base}/cleanup_regression/v2/t3")
        self.assertEqual(detail["verdict"], "FAIL")
        self.assertEqual(len(detail["checks"]), 11)
        self.assertEqual(detail["manifest"]["case_set_hash"], self.manifest["case_set_hash"])
        self.assertEqual(detail["version_map"], {"prompt_version": "disk-cleanup-prompt@2",
                                                 "model": "assistant-model-2026-03"})  # PL16.T1
        self.get(f"{base}/cleanup_regression/v2/nope", status=404)

    def test_pl29_runs_filter_by_case_tag(self):
        from evalservice import db, ingest
        loaded = ingest.load(self.reports, ROOT / "cases")
        loaded["manifest"] = dict(loaded["manifest"], checks_version=dict(
            loaded["manifest"]["checks_version"], C3="1" * 16))
        group = loaded["report"]["groups"][0]
        group["tags"] = ["adversarial", "prompt_injection"]
        with db.connect(self.database.url) as conn:
            other, _ = ingest.store(conn, loaded)
        self.addCleanup(self._remove, other)
        tagged = self.get(f"/evaluations/{other}/runs", tag="adversarial")
        self.assertEqual({r["case_id"] for r in tagged}, {group["case_id"]})
        self.assertEqual(len(tagged), len(group["runs"]))
        self.assertTrue(all(r["tags"] == group["tags"] for r in tagged))
        self.assertEqual(self.get(f"/evaluations/{other}/runs", tag="nope"), [])
        untagged = self.get(f"/evaluations/{self.eid}/runs")
        self.assertTrue(all(r["tags"] == [] for r in untagged))

    def test_compare_and_bisect_equal_the_sdk(self):
        got = self.get(f"/evaluations/{self.eid}/compare", base="v1", new="v2")
        self.assertEqual(got.pop("changed_checks"), [])
        self.assertIsNone(got.pop("against"))
        self.assertEqual(got, as_json(api.compare(ROOT / "cases", "v1", "v2")))
        self.assertEqual(self.get(f"/evaluations/{self.eid}/bisect", versions="v1,v2"),
                         as_json(api.bisect(ROOT / "cases", ["v1", "v2"])))
        self.get(f"/evaluations/{self.eid}/compare", status=404, base="v1", new="v9")

    def test_pl16_t2_a_version_mapped_two_ways_warns(self):
        from evalservice import db, ingest
        mine = self.get("/versions/v2/prompt")
        self.assertEqual((mine["evaluation_id"], mine["prompt_version"], mine["conflicts"]),
                         (self.eid, "disk-cleanup-prompt@2", []))
        loaded = ingest.load(self.reports, ROOT / "cases")
        moved = dict(self.manifest["versions"],
                     v2={"prompt_version": "disk-cleanup-prompt@2-hotfix",
                         "model": "assistant-model-2026-03"})
        loaded["manifest"] = dict(loaded["manifest"], versions=moved)
        loaded["comparison"] = None
        with db.connect(self.database.url) as conn:
            other, _ = ingest.store(conn, loaded)
        self.addCleanup(self._remove, other)
        newest = self.get("/versions/v2/prompt")
        self.assertEqual((newest["evaluation_id"], newest["prompt_version"]),
                         (other, "disk-cleanup-prompt@2-hotfix"))
        self.assertEqual([c["evaluation_id"] for c in newest["conflicts"]], [self.eid])
        pinned = self.get("/versions/v2/prompt", evaluation=self.eid)
        self.assertEqual([c["prompt_version"] for c in pinned["conflicts"]],
                         ["disk-cleanup-prompt@2-hotfix"])
        self.assertEqual(self.get("/versions/v1/prompt")["conflicts"], [], "v1 agrees")
        self.get("/versions/v9/prompt", status=404)
        self.get("/versions/v2/prompt", status=404, evaluation="nope")

    def test_pl16_a_posted_case_set_keeps_its_version_map(self):
        from evalservice import ingest

        from .test_team import inline_cases
        versions = {"v1": {"prompt_version": "p@1", "model": "m"}}
        loaded = ingest.from_cases(inline_cases(), versions=versions)
        self.assertEqual(loaded["manifest"]["versions"], versions)
        self.assertNotIn("versions", ingest.from_cases(inline_cases())["manifest"])
        with self.assertRaises(ValueError):
            ingest.from_cases(inline_cases(), versions={"v1": {"model": "m"}})

    def test_pl4_r2_comparing_across_changed_checks_needs_permission(self):
        from evalservice import db, ingest
        loaded = ingest.load(self.reports, ROOT / "cases")
        loaded["manifest"] = dict(loaded["manifest"], checks_version=dict(
            loaded["manifest"]["checks_version"], C4="0" * 16))
        with db.connect(self.database.url) as conn:
            other, _ = ingest.store(conn, loaded)
        self.addCleanup(self._remove, other)
        path = f"/evaluations/{self.eid}/compare"
        refused = self.get(path, status=409, base="v1", new="v2", against=other)
        self.assertEqual(refused["code"], "conflict")
        self.assertIn("C4", refused["error"])
        allowed = self.get(path, base="v1", new="v2", against=other, allow_check_change="true")
        self.assertEqual(allowed["changed_checks"], ["C4"])
        self.assertEqual([r["case_id"] for r in allowed["regressions"]], ["cleanup_regression"])

    def _remove(self, eid):
        import psycopg
        with psycopg.connect(self.database.url, autocommit=True) as conn:
            for table in ("comparisons", "judge_results", "judge_inputs", "export_inputs",
                          "check_results", "run_results",
                          "manifests", "evaluations"):
                conn.execute(f"DELETE FROM {table} WHERE evaluation_id = %s", (eid,))

    def test_pl28_clusters_of_a_stored_evaluation_match_the_sdk(self):
        from evalsuite import api
        found = self.get(f"/evaluations/{self.eid}/clusters", base="v1", version="v2")
        self.assertEqual(found, json.loads(json.dumps(api.clusters(self.result, "v1", ["v2"]))))
        self.assertTrue(any(c["new"] for c in found))
        everything = self.get(f"/evaluations/{self.eid}/clusters")
        failing = [c for g in self.result["groups"]
                   for c in [c for r in g["runs"] for c in r["checks"]] + g["group_checks"]
                   if c["status"] in ("FAIL", "PARTIAL")]
        self.assertEqual(sum(c["size"] for c in everything), len(failing))
        self.assertTrue(all(c["new"] is None for c in everything))
        self.get(f"/evaluations/{self.eid}/clusters", status=400, base="v9")
        self.get("/evaluations/nope/clusters", status=404)

    def test_checks_datasets_and_features(self):
        checks = self.get(f"/evaluations/{self.eid}/checks")
        self.assertEqual([c["check_id"] for c in checks], [f"C{n}" for n in range(1, 13)])
        c4 = next(c for c in checks if c["check_id"] == "C4")
        self.assertEqual(c4["total"], 55)
        [dataset] = self.get("/datasets")
        self.assertEqual(dataset["latest_version"], self.manifest["case_set_hash"])
        [version] = self.get("/datasets/cases/versions")
        self.assertEqual(version["case_count"], 11)
        same = self.get("/datasets/cases/diff", **{"from": version["version_id"],
                                                    "to": version["version_id"]})
        self.assertEqual((same["added"], same["removed"], same["changed"]), ([], [], []))
        self.get("/datasets/nope/versions", status=404)
        features = self.get("/platform/features")
        self.assertEqual(len(features), 30)
        self.assertEqual(next(f for f in features if f["id"] == "PL4")["status"], "built")

    def test_the_m1_read_routes_stay_read_only(self):
        """M1 exit criterion 4, kept for the M1 routes; M2 and M3 writes are listed in test_team."""
        paths = [r.path for r in self.client.app.routes if r.path.startswith("/api/v1")
                 and set(getattr(r, "methods", ())) == {"GET"}
                 and not r.path.startswith(("/api/v1/me", "/api/v1/auth", "/api/v1/audit",
                                            "/api/v1/tenants", "/api/v1/members",
                                            "/api/v1/api-keys", "/api/v1/integrations",
                                            "/api/v1/redaction", "/api/v1/drafts",
                                            "/api/v1/scim"))
                 and "review" not in r.path]
        self.assertGreaterEqual(len(paths), 13)
        writable = {"/api/v1/evaluations": "POST", "/api/v1/judge/criteria": "POST",
                    "/api/v1/judge/alignments": "POST", "/api/v1/alert-rules": "POST",
                    "/api/v1/online/settings": "PUT"}
        for path in paths:
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                if writable.get(path) == method:
                    continue
                response = self.client.request(method, path.replace("{", "").replace("}", ""))
                self.assertEqual(response.status_code, 405, f"{method} {path}")
                self.assertEqual(response.json()["code"], "invalid")

    def test_the_service_role_cannot_change_stored_results(self):
        import psycopg
        from evalservice import db
        with db.connect(self.database.url) as conn:
            for sql in ("UPDATE run_results SET verdict = 'PASS'", "DELETE FROM check_results",
                        "UPDATE evaluations SET report = '{}'"):
                with self.subTest(sql=sql), \
                        self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(sql)

    def test_another_tenants_rows_are_not_found(self):
        import psycopg
        with psycopg.connect(self.database.url, autocommit=True) as conn:
            conn.execute("INSERT INTO tenants VALUES ('other', 'Other')")
            conn.execute("INSERT INTO datasets VALUES ('other', 'secret')")
            conn.execute("INSERT INTO dataset_versions (tenant_id, dataset_id, version_id, "
                         "case_count, splits, members) VALUES ('other', 'secret', 'v', 0, "
                         "'{}', '{}')")
        self.get("/datasets/secret/versions", status=404)
        self.assertEqual([d["dataset_id"] for d in self.get("/datasets")], ["cases"])

    def test_errors_have_one_shape(self):
        self.assertEqual(self.get("/evaluations/nope", status=404),
                         {"error": "no evaluation nope", "code": "not_found"})
        bad = self.get(f"/evaluations/{self.eid}/runs", status=400, verdict="MAYBE")
        self.assertEqual(bad["code"], "invalid")

    def test_openapi_lists_every_route(self):  # PL27.R1, PL27.T1 for the service
        doc = self.get("/openapi.json")
        self.assertTrue(doc["openapi"].startswith("3.1"))
        routes = {r.path for r in self.client.app.routes if r.path.startswith("/api/v1")}
        self.assertEqual(set(doc["paths"]) | {"/api/v1/openapi.json"}, routes)
        for path, item in doc["paths"].items():   # PATCH only where SCIM needs it (B8.3)
            allowed = {"get", "post", "put", "delete"} | (
                {"patch"} if path.startswith("/api/v1/scim/v2/Users/") else set())
            self.assertLessEqual(set(item), allowed, path)
        if importlib.util.find_spec("openapi_spec_validator"):
            from openapi_spec_validator import validate
            validate(doc)


@NEEDS_DB
class LateComparison(unittest.TestCase):
    """Regression: a comparison ingested after its evaluation was dropped as "exists"."""

    def setUp(self):
        self.database = TempDatabase()
        self.addCleanup(self.database.drop)
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.reports = Path(holder.name)

    def test_a_new_verified_comparison_is_added_to_a_stored_evaluation(self):
        from evalservice import db, ingest
        write_reports(self.reports)
        comparison = self.reports / "comparison.json"
        kept = comparison.read_bytes()
        comparison.unlink()
        db.migrate(self.database.url)
        with db.connect(self.database.url) as conn:
            eid, first = ingest.store(conn, ingest.load(self.reports, ROOT / "cases"))
            comparison.write_bytes(kept)
            loaded = ingest.load(self.reports, ROOT / "cases")
            second = ingest.store(conn, loaded)
            third = ingest.store(conn, loaded)
            pairs = scoped.rows(conn, scoped.cli("local"), "SELECT base, new FROM comparisons")
        self.assertEqual(first, "stored")
        self.assertEqual(second, (eid, "comparison added"))
        self.assertEqual(third, (eid, "exists"))
        self.assertEqual(pairs, [{"base": "v1", "new": "v2"}])


@unittest.skipUnless(HAS_SERVICE, "needs requirements-service.txt")
class WebServing(unittest.TestCase):
    """M1.9: the built UI at /, behind the security headers (PL23.R2). No database needed."""

    def setUp(self):
        from fastapi.testclient import TestClient
        from evalservice import app
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        base = Path(holder.name)
        web = base / "dist"
        (web / "assets").mkdir(parents=True)
        (web / "index.html").write_text("<!doctype html><title>ui</title>", encoding="utf-8")
        (web / "assets" / "app.js").write_text("export {};", encoding="utf-8")
        (base / "secret.txt").write_text("secret", encoding="utf-8")
        self.headers = app.SECURITY_HEADERS
        self.client = TestClient(app.create_app("postgresql://unused", migrate_on_start=False,
                                                web_dir=web), base_url="http://127.0.0.1:8001")
        self.addCleanup(self.client.close)

    def test_files_and_client_routes(self):
        self.assertEqual(self.client.get("/assets/app.js").text, "export {};")
        for path in ("/", "/runs", "/runs/cleanup_regression/v2/t3", "/no-such-screen"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn("<title>ui</title>", response.text, path)

    def test_security_headers_on_every_response(self):
        for path in ("/", "/runs", "/assets/app.js", "/api/v1/nothing"):
            response = self.client.get(path)
            for name, value in self.headers.items():
                self.assertEqual(response.headers.get(name), value, f"{path} {name}")
        csp = self.headers["Content-Security-Policy"]
        self.assertIn("script-src 'self';", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)

    def test_api_paths_never_fall_back_to_the_ui(self):
        for path in ("/api", "/api/v1/nothing", "/api/v2/evaluations"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 404, path)
            self.assertEqual(response.json()["code"], "not_found", path)

    def test_paths_outside_the_folder_serve_the_ui_not_the_file(self):
        for path in ("/assets/..%2f..%2fsecret.txt", "/%2e%2e/secret.txt", "/..%5csecret.txt"):
            response = self.client.get(path)
            self.assertNotIn("secret", response.text.replace("<title>ui</title>", ""), path)

    def test_no_ui_without_a_built_folder(self):
        from fastapi.testclient import TestClient
        from evalservice import app
        with TestClient(app.create_app("postgresql://unused", migrate_on_start=False,
                                       web_dir="no/such/folder"),
                        base_url="http://127.0.0.1:8001") as client:
            self.assertEqual(client.get("/").status_code, 404)

    def test_sr2_only_the_services_own_host_names_are_answered(self):
        """DNS rebinding: a page on evil.test that resolves to 127.0.0.1 sends Host:
        evil.test, and must not reach a local-mode service through the browser."""
        from fastapi.testclient import TestClient
        from evalservice import app, config
        for host in ("evil.test", "127.0.0.1.evil.test", "evil.test:8001", ""):
            with self.subTest(host=host):
                response = self.client.get("/api/v1/health", headers={"host": host})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["code"], "invalid")
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        for host in ("127.0.0.1:8001", "localhost:5173", "LOCALHOST", "[::1]:8001"):
            with self.subTest(host=host):
                self.assertEqual(self.client.get("/api/v1/health", headers={"host": host})
                                 .status_code, 200)
        public = config.Settings(database_url="postgresql://unused", auth="oidc",
                                 public_url="https://evals.example.com",
                                 extra_hosts=("service",))
        with TestClient(app.create_app("postgresql://unused", migrate_on_start=False,
                                       settings=public)) as client:
            for host, status in (("evals.example.com", 200), ("service:8001", 200),
                                 ("127.0.0.1:8001", 400), ("evil.test", 400)):
                with self.subTest(host=host):
                    self.assertEqual(client.get("/api/v1/health", headers={"host": host})
                                     .status_code, status)


if __name__ == "__main__":
    unittest.main()
