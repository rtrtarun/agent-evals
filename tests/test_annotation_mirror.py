"""Backlog B8.2: the review queue mirrored into a Langfuse annotation queue (PL11.R6).

The mapping and the mirror run on the standard library with a fake client. One test drives
the pinned SDK over an httpx mock transport, and the Service class needs Postgres.
"""
import json
import unittest
from types import SimpleNamespace as NS

from evalsuite import api, langfuse_export as lf
from evalsuite.langfuse_export import ExportError

from .test_service import NEEDS_DB, TempDatabase


class NotFound(Exception):
    status_code = 404


def paged(data, total=1):
    return NS(data=data, meta=NS(total_pages=total, cursor=None))


class FakeClient:
    """The SDK calls the mirror makes: queues, queue items, datasets and experiment items."""

    def __init__(self, traces, queues=("evals-review",), present=()):
        self.traces, self.added = traces, []
        self.present = list(present)
        queue_api = NS(
            list_queues=lambda page, limit: paged([NS(name=q, id=f"q-{q}") for q in queues]),
            list_queue_items=lambda queue_id, page, limit: paged(
                [NS(object_id=o) for o in self.present]),
            create_queue_item=self.create)
        self.api = NS(annotation_queues=queue_api,
                      datasets=NS(get=self.dataset),
                      experiments=NS(list_items=self.items))

    def dataset(self, name):
        if not any(d == name for d, _ in self.traces):
            raise NotFound(name)
        return NS(id=f"ds-{name}")

    def items(self, from_start_time, experiment_name, dataset_id, limit, cursor=None):
        found = [NS(experiment_item_id=i, trace_id=t) for (d, label), m in self.traces.items()
                 if f"ds-{d}" == dataset_id and label == experiment_name for i, t in m.items()]
        return NS(data=found, meta=NS(cursor=None))

    def create(self, queue_id, object_id, object_type):
        self.added.append((queue_id, object_id, object_type))


class Mapping(unittest.TestCase):

    def setUp(self):
        self.result = api.evaluate("cases")

    def targets(self):
        from evalsuite.models import load_cases
        cases = load_cases("cases")
        return cases, lf.review_targets(cases, self.result["groups"],
                                        self.result["human_review_queue"])

    def test_pl11_r6_every_queued_run_has_its_export_item(self):
        cases, found = self.targets()
        queue = self.result["human_review_queue"]
        self.assertTrue(queue and found)
        planned = lf.plan(cases, self.result["groups"])
        for (dataset, label), item_ids in found.items():
            versions = [v for v, runs in planned[dataset]["runs"].items()
                        if lf.run_name(v, runs) == label]
            self.assertEqual(len(versions), 1)
            self.assertTrue(set(item_ids) <= set(planned[dataset]["runs"][versions[0]]))
        expected = set()
        groups = {(g["case_id"], g["version"]): g for g in self.result["groups"]}
        for entry in queue:
            runs = groups[(entry["case_id"], entry["version"])]["runs"]
            expected |= {(entry["case_id"], entry["version"], r["run_id"]) for r in runs
                         if entry.get("run_id") in (None, r["run_id"])}
        self.assertEqual(sum(len(v) for v in found.values()), len(expected),
                         "a trials item names every run of its group, each run once")

    def test_pl11_r6_items_of_unknown_groups_are_left_out(self):
        from evalsuite.models import load_cases
        found = lf.review_targets(load_cases("cases"), self.result["groups"],
                                  [{"case_id": "nope", "version": "v9", "run_id": None}])
        self.assertEqual(found, {})


class Mirror(unittest.TestCase):

    def setUp(self):
        from evalsuite.models import load_cases
        self.cases = load_cases("cases")
        self.result = api.evaluate("cases")
        self.targets = lf.review_targets(self.cases, self.result["groups"],
                                         self.result["human_review_queue"])
        (self.first, ids), *_ = self.targets.items()
        self.traces = {self.first: {i: f"tr-{n}" for n, i in enumerate(ids)}}

    def mirror(self, client, queue="evals-review"):
        return api.mirror_reviews(self.cases, self.result, queue, client=client)

    def test_pl11_r6_adds_each_trace_once(self):
        client = FakeClient(self.traces, present=["tr-0"])
        found = self.mirror(client)
        total = sum(len(v) for v in self.targets.values())
        exported = len(self.traces[self.first])
        self.assertEqual(found, {"runs": total, "added": exported - 1, "already": 1,
                                 "not_exported": total - exported})
        self.assertEqual({a[2] for a in client.added}, {"TRACE"})
        self.assertEqual({a[0] for a in client.added}, {"q-evals-review"})
        client.present += [a[1] for a in client.added]
        again = self.mirror(client)
        self.assertEqual((again["added"], again["already"]), (0, exported))

    def test_pl11_r6_the_queue_must_exist_and_may_be_named_by_id(self):
        with self.assertRaisesRegex(ExportError, "no annotation queue 'other'"):
            self.mirror(FakeClient(self.traces), "other")
        self.assertGreater(self.mirror(FakeClient(self.traces), "q-evals-review")["added"], 0)

    def test_pl11_r6_errors_other_than_not_found_are_raised(self):
        client = FakeClient(self.traces)

        def broken(name):
            raise RuntimeError("503")
        client.api.datasets.get = broken
        with self.assertRaises(RuntimeError):
            self.mirror(client)


class PinnedSdk(unittest.TestCase):
    """The real SDK's annotation-queue, dataset and experiment-item calls, on a mock
    transport: the fake's shape holds."""

    def test_pl11_r6_through_the_sdk(self):
        try:
            import httpx
            from langfuse.api.client import LangfuseAPI
        except ImportError:
            self.skipTest("needs requirements-langfuse.txt")
        from evalsuite.models import load_cases
        cases, result = load_cases("cases"), api.evaluate("cases")
        (target, ids), *_ = lf.review_targets(cases, result["groups"],
                                             result["human_review_queue"]).items()
        posted = []
        meta = {"page": 1, "limit": 100, "totalItems": 1, "totalPages": 1}
        stamp = "2026-12-26T00:00:00Z"

        def reply(request):
            path = request.url.path
            if path == "/api/public/annotation-queues":
                return httpx.Response(200, json={"data": [{
                    "id": "q1", "name": "evals-review", "description": None,
                    "scoreConfigIds": [], "createdAt": stamp, "updatedAt": stamp}], "meta": meta})
            if path == "/api/public/annotation-queues/q1/items":
                if request.method == "POST":
                    body = json.loads(request.content)
                    posted.append(body)
                    return httpx.Response(200, json={
                        "id": "i1", "queueId": "q1", "objectId": body["objectId"],
                        "objectType": body["objectType"], "status": "PENDING",
                        "createdAt": stamp, "updatedAt": stamp})
                return httpx.Response(200, json={"data": [], "meta": {**meta, "totalItems": 0}})
            if path.startswith("/api/public/v2/datasets/"):
                if not path.endswith(target[0]):
                    return httpx.Response(404, json={"message": "not found"})
                return httpx.Response(200, json={
                    "id": "ds1", "name": target[0], "createdAt": stamp, "updatedAt": stamp,
                    "projectId": "p", "metadata": None, "description": None})
            if path == "/api/public/experiment-items":
                assert request.url.params["experimentName"] == target[1]
                return httpx.Response(200, json={"data": [{
                    "id": f"o{n}", "traceId": f"tr-{n}", "startTime": stamp,
                    "experimentId": "e1", "experimentName": target[1],
                    "experimentItemId": item, "experimentDatasetId": "ds1",
                    "level": "DEFAULT", "environment": "default"}
                    for n, item in enumerate(ids)], "meta": {}})
            return httpx.Response(404, json={"message": path})

        http = httpx.Client(transport=httpx.MockTransport(reply))
        client = NS(api=LangfuseAPI(base_url="https://langfuse.test", username="pk",
                                    password="sk", httpx_client=http))
        found = api.mirror_reviews(cases, result, "evals-review", client=client)
        self.assertEqual(found["added"], len(ids))
        self.assertEqual(posted[0], {"objectId": "tr-0", "objectType": "TRACE"})


@NEEDS_DB
class Service(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import tempfile
        from pathlib import Path

        from cryptography.fernet import Fernet
        from fastapi.testclient import TestClient

        from evalservice import app, config, db, ingest

        from .helpers import ROOT
        from .test_service import write_reports
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        reports = Path(holder.name) / "reports"
        write_reports(reports)
        db.migrate(cls.database.url)
        with db.connect(cls.database.url) as conn:
            cls.eid, _ = ingest.store(conn, ingest.load(reports, ROOT / "cases"))
        cls.settings = config.Settings(database_url=cls.database.url, auth="local",
                                       secret_key=Fernet.generate_key().decode(),
                                       private_source_hosts=("langfuse.internal",))
        service = app.create_app(cls.database.url, migrate_on_start=False,
                                 settings=cls.settings)
        cls.client = TestClient(service, client=("127.0.0.1", 50000),
                                base_url="http://127.0.0.1:8001")
        cls.client.headers["X-CSRF-Token"] = service.state.auth.local_csrf
        cls.addClassCleanup(cls.client.close)

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def setUp(self):
        import psycopg
        with psycopg.connect(self.database.url) as conn:
            for table in ("job_errors", "jobs", "tenant_secrets"):
                conn.execute(f"DELETE FROM {table}")

    def set_keys(self):
        from evalservice import scoped, vault
        vault.put(self.connect(), scoped.cli("local"), self.settings, "langfuse", {
            "host": "https://langfuse.internal", "public_key": "pk", "secret_key": "sk"})

    def run_job(self, client):
        from evalservice import exports, jobs
        exports.install(self.settings, make=lambda *_: client,
                        resolve=lambda *a, **k: [(2, 1, 6, "", ("10.0.0.5", 443))])
        return jobs.run_one(self.connect(), {exports.MIRROR: jobs.HANDLERS[exports.MIRROR]})

    def test_pl11_r6_the_route_queues_a_mirror_job(self):
        path = f"/api/v1/evaluations/{self.eid}/review-queue/mirror"
        self.assertEqual(self.client.post(path, json={"queue": "evals-review"}).status_code, 409)
        self.set_keys()
        self.assertEqual(self.client.post("/api/v1/evaluations/nope/review-queue/mirror",
                                          json={"queue": "q"}).status_code, 404)
        self.assertEqual(self.client.post(path, json={}).status_code, 400)
        first = self.client.post(path, json={"queue": "evals-review"})
        self.assertEqual((first.status_code, first.json()["queued"]), (202, True))
        again = self.client.post(path, json={"queue": "evals-review"})
        self.assertEqual(again.json()["queued"], False)
        from evalsuite.models import load_cases
        result = api.evaluate("cases")
        (target, ids), *_ = lf.review_targets(load_cases("cases"), result["groups"],
                                             result["human_review_queue"]).items()
        fake = FakeClient({target: {i: f"tr-{n}" for n, i in enumerate(ids)}})
        done = self.run_job(fake)
        self.assertEqual(done["status"], "done", done)
        self.assertEqual(done["result"]["added"], len(ids))

    def test_pl11_r6_a_missing_queue_is_a_dead_letter_that_says_why(self):
        self.set_keys()
        self.client.post(f"/api/v1/evaluations/{self.eid}/review-queue/mirror",
                         json={"queue": "missing"})
        with self.assertLogs("evalservice.jobs", "WARNING"):
            done = self.run_job(FakeClient({}))
        self.assertEqual(done["status"], "dead")
        self.assertIn("no annotation queue 'missing'", done["last_error"])


if __name__ == "__main__":
    unittest.main()
