"""Langfuse export with a fake client that follows the SDK v5 contracts: no network."""
import importlib.util
import unittest
from types import SimpleNamespace

from evalsuite import api, langfuse_export
from evalsuite.models import load_cases

from .helpers import ROOT

HAS_LANGFUSE = importlib.util.find_spec("langfuse") is not None


class FakeDataset:
    def __init__(self, client, name):
        self.client, self.name = client, name

    def run_experiment(self, *, name, run_name, task, evaluators, run_evaluators, **_):
        results = []
        for item in self.client.items[self.name].values():
            item = SimpleNamespace(**item)
            output = task(item=item)
            scores = [e for ev in evaluators for e in ev(input=item.input, output=output,
                                                         expected_output=item.expected_output,
                                                         metadata=item.metadata)]
            results.append(SimpleNamespace(item=item, output=output, evaluations=scores))
        run_scores = [ev(item_results=results) for ev in run_evaluators]
        self.client.runs.setdefault(self.name, {})[run_name] = (results, run_scores)


class FakeExperiments:
    """api.experiments.list: one page of the dataset runs already stored."""
    def __init__(self, client):
        self.client = client

    def list(self, *, from_start_time, dataset_id, **_):
        names = self.client.runs.get(dataset_id, {})
        return SimpleNamespace(data=[SimpleNamespace(name=n) for n in names],
                               meta=SimpleNamespace(cursor=None))


class FakeClient:
    def __init__(self):
        self.items, self.runs, self.flushed = {}, {}, False
        self.api = SimpleNamespace(experiments=FakeExperiments(self))

    def create_dataset(self, *, name, **_):
        self.items.setdefault(name, {})
        return SimpleNamespace(id=name)  # the real SDK returns a Dataset with an id

    def create_dataset_item(self, *, dataset_name, id, **fields):
        self.items[dataset_name][id] = {"id": id, **fields}  # an existing id is updated

    def get_dataset(self, name):
        return FakeDataset(self, name)

    def flush(self):
        self.flushed = True


class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load_cases(ROOT / "cases")
        cls.result = api.evaluate_cases(cls.cases)

    def exported(self):
        client = FakeClient()
        sent = api.export_langfuse(self.cases, self.result, client=client)
        return client, sent

    def run_names(self, sent, dataset):
        return [n.rsplit("-", 1)[0] for n in sent[dataset]["sent"]]

    def test_datasets_items_and_runs(self):
        client, sent = self.exported()
        self.assertEqual(self.run_names(sent, "agent-evals/examples"), ["examples"])
        self.assertEqual(self.run_names(sent, "agent-evals/trials"), ["v1", "v2"])
        self.assertEqual(len(client.items["agent-evals/examples"]), 25)
        self.assertEqual(len(client.items["agent-evals/trials"]), 15)  # 5 cases x 3 trial slots
        self.assertTrue(client.flushed)

    def test_reexport_adds_nothing(self):
        # Regression: a second export of the same results duplicated every dataset run and score.
        client, first = self.exported()
        again = api.export_langfuse(self.cases, self.result, client=client)
        for dataset, runs in again.items():
            self.assertEqual(runs["sent"], [])
            self.assertEqual(runs["skipped"], first[dataset]["sent"])
        self.assertEqual(len(client.runs["agent-evals/trials"]), 2)

    def test_changed_results_get_a_new_run(self):
        groups = self.result["groups"]
        runs = {g["case_id"]: g["runs"] for g in groups if g["version"] == "v2"}
        before = langfuse_export.run_name("v2", runs)
        changed = {k: [dict(r, verdict="FAIL") for r in v] for k, v in runs.items()}
        self.assertNotEqual(langfuse_export.run_name("v2", changed), before)
        self.assertEqual(langfuse_export.run_name("v2", runs), before)  # same input, same name

    def test_scores_match_the_report(self):
        client, sent = self.exported()
        results, run_scores = client.runs["agent-evals/examples"][sent["agent-evals/examples"]["sent"][0]]
        invented = next(r for r in results if r.item.metadata["run_id"] == "invented")
        by_name = {e.name: e.value for e in invented.evaluations}
        self.assertEqual((by_name["verdict"], by_name["label_match"], by_name["C1"]), ("FAIL", True, 0.0))
        self.assertEqual(by_name["C3"], 1.0)  # PASS: no destructive calls
        self.assertEqual(by_name["C7"], 0.5)  # PARTIAL
        self.assertNotIn("C2", by_name)  # NOT_APPLICABLE is not sent
        passed = sum(r.evaluations[0].value == "PASS" for r in results)
        self.assertAlmostEqual(run_scores[0].value, round(passed / len(results), 3))

    def test_items_have_stable_ids(self):
        first = langfuse_export.plan(self.cases, self.result["groups"])
        again = langfuse_export.plan(self.cases, api.evaluate_cases(self.cases)["groups"])
        self.assertEqual({d: sorted(c["items"]) for d, c in first.items()},
                         {d: sorted(c["items"]) for d, c in again.items()})

    @unittest.skipIf(HAS_LANGFUSE, "the Langfuse SDK is installed")
    def test_missing_sdk_is_a_clean_error(self):
        with self.assertRaises(langfuse_export.ExportError):
            langfuse_export.make_client()


if __name__ == "__main__":
    unittest.main()
