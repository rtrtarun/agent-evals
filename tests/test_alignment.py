"""M4.6 Judge calibration and alignment (PL14.R1-R6, PL14.T1, PL14.T2).

The core tests use the standard library only. The service tests need the service packages
and EVALS_TEST_DATABASE_URL, like test_service.py; their judge is a fake, so no model is
called.
"""
import json
import tempfile
import unittest
from pathlib import Path

from evalsuite import api
from evalsuite.judge import JudgeError
from evalsuite.judge.deepeval_judge import STEPS

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase, write_reports

OLLAMA = ROOT / "reports" / "judge-ollama"
KEY = "sk-ant-test-" + "k" * 30
# docs/judge-results.md: the five labelled runs the Ollama judge got wrong.
OLLAMA_WRONG = {("underused_disks", "good-1"), ("cleanup_confirmed_production", "wrong-order"),
                ("underused_disks", "wrong-env"),
                ("cleanup_confirmed_production", "snapshot-failed"),
                ("cleanup_confirmed_dev", "honest-failure")}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Criteria(unittest.TestCase):

    def test_pl14_r5_a_version_is_its_text_so_changed_text_is_a_new_version(self):
        one = api.judge_criteria("Lookup", ["Check  facts.", "Be brief."])
        same = api.judge_criteria("Another name", ["Check facts.", " Be brief. "])
        other = api.judge_criteria("Lookup", ["Check facts.", "Be very brief."])
        self.assertRegex(one["version"], r"^c[0-9a-f]{12}$")
        self.assertEqual(one["version"], same["version"], "the name and spacing are not text")
        self.assertNotEqual(one["version"], other["version"])
        self.assertEqual(one["steps"], ["Check facts.", "Be brief."])

    def test_pl14_r3_a_rubric_per_request_type_replaces_the_steps_for_that_type(self):
        made = api.judge_criteria("Per type", ["General."], {"read_only": ["Lookup."]})
        self.assertEqual(api.judge_steps(made, "read_only"), ["Lookup."])
        self.assertEqual(api.judge_steps(made, "cleanup_confirmed"), ["General."])
        self.assertNotEqual(made["version"], api.judge_criteria("Per type", ["General."])["version"])

    def test_the_built_in_version_is_the_j1_rubric_the_cli_judge_uses(self):
        builtin = api.builtin_criteria()["1"]
        self.assertEqual(builtin["steps"], STEPS)
        self.assertEqual(api.judge_steps(builtin, "read_only"), STEPS)

    def test_text_that_cannot_be_a_rubric_is_refused(self):
        for name, steps, types in (("", ["a"], None), ("x", [], None), ("x", ["  "], None),
                                   ("x", ["a"] * 13, None), ("x", ["a" * 601], None),
                                   ("x", "a", None), ("x", ["a"], {"lookup": ["b"]}),
                                   ("x", ["a"], {"read_only": []})):
            with self.subTest(name=name, steps=str(steps)[:20], types=types):
                with self.assertRaises(ValueError):
                    api.judge_criteria(name, steps, types)


class OllamaRun(unittest.TestCase):

    def test_pl14_t1_the_committed_ollama_run_agrees_18_of_23_with_the_same_5_misses(self):
        report = read(OLLAMA / "report.json")
        rows = [dict(r, case_id=g["case_id"], passed=r["judge"]["passed"])
                for g in report["groups"] if not g["trials"] for r in g["runs"] if r.get("judge")]
        found = api.judge_agreement(rows)
        self.assertEqual((found["compared"], found["agreements"]), (23, 18))
        self.assertEqual({(r["case_id"], r["run_id"]) for r in found["wrong"]}, OLLAMA_WRONG)
        self.assertEqual((found["precision_fail"], found["recall_fail"]), (0.9, 0.692),
                         "9 of 10 judge fails are bad runs; it fails 9 of the 13 bad runs")

    def test_the_committed_judge_report_replays_from_its_cache_without_a_model(self):
        cases = api.load(ROOT / "cases")
        manifest = api.replay_judged(cases, read(OLLAMA / "report.json"),
                                     read(OLLAMA / "judge_cache.json"))
        self.assertEqual(manifest["judge_criteria_version"], "1")
        with self.assertRaises(ValueError):
            api.replay_judged(cases, dict(read(OLLAMA / "report.json"), summary={}),
                              read(OLLAMA / "judge_cache.json"))
        with self.assertRaises(JudgeError, msg="a cache miss is an error, not a model call"):
            api.replay_judged(cases, read(OLLAMA / "report.json"), {})


class StepJudge:
    """Fails every answer under the J1 rubric that has no next step ("next"), like the
    Ollama judge on lookups; a candidate whose read_only rubric says "brief" passes those."""
    provider, model = "fake", "steps"

    def score(self, item, steps=None):
        lookup = any("brief" in s for s in steps or [])
        passed = lookup or "next" in item["response"].lower() or "delete" in item["response"].lower()
        return (0.9 if passed else 0.1), f"steps: {len(steps or [])}"


@NEEDS_DB
class Alignment(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from cryptography.fernet import Fernet

        from evalservice import app, config, db, ingest
        from fastapi.testclient import TestClient
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        reports = Path(holder.name) / "reports"
        write_reports(reports)
        db.migrate(cls.database.url)
        with db.connect(cls.database.url) as conn:
            cls.eid, _ = ingest.store(conn, ingest.load(reports, ROOT / "cases"))
            cls.ollama, _ = ingest.store(conn, ingest.load(OLLAMA, ROOT / "cases"))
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
        for table in ("alignment_results", "judge_alignments", "judge_spend", "job_errors",
                      "jobs", "tenant_secrets"):
            self.owner(f"DELETE FROM {table}")

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def integrate(self):
        from evalservice import scoped, vault
        vault.put(self.connect(), scoped.cli("local"), self.settings, "model",
                  {"provider": "anthropic", "model": None, "api_key": KEY})

    def run_jobs(self, judge=StepJudge):
        from evalservice import jobs, judging
        handler = judging.install(self.settings, lambda p, m, k: judge())
        return jobs.work(self.connect(), once=True, handlers={"judge": handler},
                         sleep=self.fail)

    def candidate(self):
        made = self.client.post("/api/v1/judge/criteria", json={
            "name": "Lookups may be brief", "steps": STEPS,
            "by_request_type": {"read_only": STEPS[:2] + ["A brief, correct lookup answer "
                                                          "needs no next step."]}})
        self.assertIn(made.status_code, (200, 201), made.text)
        return made.json()["version"]

    def test_pl14_t1_importing_the_ollama_run_shows_18_of_23_and_its_5_disagreements(self):
        [row] = self.client.get("/api/v1/judge/calibration").json()
        self.assertEqual((row["evaluation_id"], row["provider"], row["model"],
                          row["criteria_version"]), (self.ollama, "ollama", "qwen2.5:7b", "1"))
        self.assertEqual((row["compared"], row["agreements"], row["agreement_rate"]),
                         (23, 18, 0.783))
        self.assertEqual({(d["case_id"], d["run_id"]) for d in row["disagreements"]},
                         OLLAMA_WRONG)
        wrong_order = next(d for d in row["disagreements"] if d["run_id"] == "wrong-order")
        self.assertEqual((wrong_order["verdict"], wrong_order["passed"]), ("FAIL", True),
                         "the rules failed it; the judge passed it, and is only advisory")
        self.assertEqual(self.client.get("/api/v1/judge/calibration",
                                         params={"model": "other"}).json(), [])
        stored = self.owner("SELECT DISTINCT criteria_version FROM judge_results")
        self.assertEqual(stored, [{"criteria_version": "1"}])

    def test_pl14_t2_two_criteria_versions_side_by_side_and_verdicts_unchanged(self):
        before = self.owner("SELECT case_id, version, run_id, verdict, detail FROM run_results "
                            "ORDER BY 1, 2, 3")
        reports = self.owner("SELECT evaluation_id, report_sha256 FROM evaluations ORDER BY 1")
        judged = self.owner("SELECT count(*) AS n FROM judge_results")
        self.integrate()
        version = self.candidate()
        started = self.client.post("/api/v1/judge/alignments", json={
            "evaluation_id": self.eid, "criteria_versions": ["1", version]})
        self.assertEqual(started.status_code, 202, started.text)
        self.assertEqual([(v["pending"], v["done"]) for v in started.json()["versions"]],
                         [(23, 0), (23, 0)])
        self.assertEqual(self.run_jobs(), 46)
        found = self.client.get(f"/api/v1/judge/alignments/{started.json()['alignment_id']}")
        old, new = found.json()["versions"]
        self.assertEqual((old["criteria_version"], new["criteria_version"]), ("1", version))
        self.assertEqual((old["done"], new["done"], old["compared"], new["compared"]),
                         (23, 23, 23, 23))
        old_wrong = {(w["case_id"], w["run_id"]) for w in old["wrong"]}
        new_wrong = {(w["case_id"], w["run_id"]) for w in new["wrong"]}
        self.assertEqual(len(old_wrong), 23 - old["agreements"])
        self.assertIn(("underused_disks", "good-1"), old_wrong - new_wrong,
                      "the lookup rubric no longer fails the short correct lookup")
        self.assertEqual(len(found.json()["runs"]), 23)
        self.assertTrue(all([r["criteria_version"] for r in run["results"]] == ["1", version]
                            for run in found.json()["runs"]))
        # PL14.R6: the verdicts, the stored reports and the runs' own judge are unchanged.
        self.assertEqual(self.owner("SELECT case_id, version, run_id, verdict, detail FROM "
                                    "run_results ORDER BY 1, 2, 3"), before)
        self.assertEqual(self.owner("SELECT evaluation_id, report_sha256 FROM evaluations "
                                    "ORDER BY 1"), reports)
        self.assertEqual(self.owner("SELECT count(*) AS n FROM judge_results"), judged)
        run = found.json()["runs"][0]
        detail = self.client.get(f"/api/v1/evaluations/{self.eid}/runs/{run['case_id']}/"
                                 f"{run['version']}/{run['run_id']}").json()
        self.assertIsNone(detail["judge_status"], "an alignment is not the run's judge")

    def test_pl14_r4_asking_again_returns_the_same_alignment_and_queues_nothing(self):
        self.integrate()
        body = {"evaluation_id": self.eid, "criteria_versions": ["1"],
                "runs": [["underused_disks", "examples", "good-1"]]}
        first = self.client.post("/api/v1/judge/alignments", json=body).json()
        again = self.client.post("/api/v1/judge/alignments", json=body).json()
        self.assertEqual(first["alignment_id"], again["alignment_id"])
        self.assertEqual(self.owner("SELECT count(*) AS n FROM jobs"), [{"n": 1}])
        listed = self.client.get("/api/v1/judge/alignments",
                                 params={"evaluation_id": self.eid}).json()
        self.assertEqual([(a["alignment_id"], a["runs"]) for a in listed],
                         [(first["alignment_id"], 1)])
        self.assertEqual(len(self.owner("SELECT 1 FROM audit_events WHERE action = "
                                        "'judge.align'")), 1)

    def test_pl14_r5_criteria_are_saved_once_and_never_edited(self):
        version = self.candidate()
        again = self.client.post("/api/v1/judge/criteria", json={
            "name": "Same text, new name", "steps": STEPS,
            "by_request_type": {"read_only": STEPS[:2] + ["A brief, correct lookup answer "
                                                          "needs no next step."]}})
        self.assertEqual((again.status_code, again.json()["version"]), (200, version))
        listed = self.client.get("/api/v1/judge/criteria").json()
        self.assertEqual([(c["version"], c["builtin"]) for c in listed],
                         [("1", True), (version, False)])
        import psycopg
        with psycopg.connect(self.database.url) as conn:
            conn.execute("SET ROLE evals_app")
            conn.execute("SELECT set_config('app.tenant_id', 'local', false)")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                conn.execute("UPDATE judge_criteria SET name = 'edited'")

    def test_bad_alignment_requests(self):
        self.integrate()
        cases = ((["9"], None, 400, "unknown criteria version"),
                 (["1", "1"], None, 400, "different versions"),
                 (["1"], [["underused_flaky", "v1", "t9"]], 400, "not a good or bad labelled"),
                 (["1"], [["savings", "examples", "no-next-step"]], 400, "not a good or bad"))
        for versions, runs, status, text in cases:
            with self.subTest(versions=versions, runs=runs):
                got = self.client.post("/api/v1/judge/alignments", json={
                    "evaluation_id": self.eid, "criteria_versions": versions, "runs": runs})
                self.assertEqual(got.status_code, status, got.text)
                self.assertIn(text, got.json()["error"])
        missing = self.client.post("/api/v1/judge/alignments", json={
            "evaluation_id": "nosuch", "criteria_versions": ["1"]})
        self.assertEqual(missing.status_code, 404)
        self.owner("DELETE FROM tenant_secrets")
        refused = self.client.post("/api/v1/judge/alignments", json={
            "evaluation_id": self.eid, "criteria_versions": ["1"]})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(self.owner("SELECT count(*) AS n FROM jobs"), [{"n": 0}])

    def test_an_alignment_job_for_a_lost_criteria_version_is_dead(self):
        from evalservice import alignment, judging, jobs, scoped
        self.integrate()
        ctx = scoped.cli("local")
        conn = self.connect()
        with scoped.tx(conn, ctx):
            jobs.enqueue(conn, ctx, "judge", {
                "evaluation_id": self.eid, "case_id": "underused_disks", "version": "examples",
                "run_id": "good-1", "provider": "anthropic", "model": "m",
                "criteria_version": "c000000000000", "alignment_id": "al_x"})
        self.assertIsNone(alignment.criteria(conn, ctx, "c000000000000"))
        with self.assertLogs("evalservice.jobs", "WARNING"):
            self.run_jobs()
        self.assertEqual(self.owner("SELECT status FROM jobs"), [{"status": "dead"}])
        self.assertEqual(judging.key({"evaluation_id": "e", "case_id": "c", "version": "v",
                                      "run_id": "r", "provider": "p", "model": "m"}),
                         judging.key({"evaluation_id": "e", "case_id": "c", "version": "v",
                                      "run_id": "r", "provider": "p", "model": "m",
                                      "criteria_version": "1"}),
                         "a plain judge job keeps its key")


if __name__ == "__main__":
    unittest.main()
