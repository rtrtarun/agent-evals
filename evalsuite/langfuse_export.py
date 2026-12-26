"""Optional export to a self-hosted Langfuse: datasets, dataset runs, traces and scores.

Off unless `--langfuse` is given. Needs `pip install -r requirements-langfuse.txt`
(Python 3.11+) and LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and LANGFUSE_BASE_URL
pointing at your own instance (deploy/langfuse sets one up).

Mapping (SDK v5, where a dataset run is an "experiment"):
  dataset      <prefix>/examples and <prefix>/trials
  item         one per (case, run id). The id is a stable UUID, so a re-export
               updates items instead of adding new ones
  dataset run  one experiment per version, named "<version>-<hash>", where the hash covers
               that version's graded runs. The task replays the recorded response;
               nothing is generated. Each item becomes a trace
  scores       verdict, label_match, C1-C11 (0-1, status and reason in the comment),
               and the model judge when present; pass_rate per dataset run
Re-exporting the same results skips runs that already exist, so nothing is duplicated.
Changed results get a new hash and so a new dataset run, next to the old one.
Langfuse ingests in the background: a re-export within seconds may not see the first yet.
"""
import datetime
import hashlib
import json
import uuid
from collections import defaultdict

STATUS_VALUE = {"PASS": 1.0, "PARTIAL": 0.5, "FAIL": 0.0}
_EPOCH = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)  # "all time" for lookups


class ExportError(RuntimeError):
    """Langfuse could not be reached or the SDK is missing."""


def make_client(base_url=None, public_key=None, secret_key=None):
    """A checked Langfuse client. With no arguments it reads LANGFUSE_PUBLIC_KEY,
    LANGFUSE_SECRET_KEY and LANGFUSE_BASE_URL (the CLI); the service passes a tenant's keys."""
    try:
        from langfuse import Langfuse
    except ImportError as error:
        raise ExportError("the Langfuse export needs: pip install -r requirements-langfuse.txt "
                          "(Python 3.11+)") from error
    given = {k: v for k, v in (("base_url", base_url), ("public_key", public_key),
                               ("secret_key", secret_key)) if v}
    client = Langfuse(**given)
    try:
        ok = client.auth_check()
    except Exception as error:  # the SDK raises for a bad host or bad keys
        raise ExportError(f"Langfuse auth check failed: {error}") from error
    if not ok:
        raise ExportError("Langfuse auth check failed: check the keys and LANGFUSE_BASE_URL")
    return client


def _evaluation(name, value, comment=None, data_type=None):
    try:
        from langfuse import Evaluation
    except ImportError:  # offline tests with a fake client
        from types import SimpleNamespace as Evaluation
    return Evaluation(name=name, value=value, comment=comment, data_type=data_type)


def _item_id(dataset, case_id, run_id):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{dataset}/{case_id}/{run_id}"))


def case_data(cases):
    """What the export needs of each case, as plain JSON data: {case_id: {"input", "expected_output"}}.
    The service stores this with an evaluation, so an export job needs no case files (backlog B3)."""
    return {c.case_id: {
        "input": {"request": c.request, "request_type": c.request_type,
                  "inventory": [vars(d) for d in c.inventory.values()]},
        "expected_output": {"acceptable_disk_sets": [sorted(s) for s in c.acceptable_disk_sets],
                            "acceptable_savings_usd": list(c.acceptable_savings_usd)}}
        for c in cases}


def plan(cases, groups, prefix="agent-evals"):
    """What to send, as plain data: {dataset: {"items": {id: item}, "runs": {version: {id: run}}}}.
    cases is a list of cases, or case_data() of them."""
    by_id = cases if isinstance(cases, dict) else case_data(cases)
    datasets = defaultdict(lambda: {"items": {}, "runs": defaultdict(dict)})
    for group in groups:
        case_id, case = group["case_id"], by_id[group["case_id"]]
        name = f"{prefix}/{'trials' if group['trials'] else 'examples'}"
        for run in group["runs"]:
            item_id = _item_id(name, case_id, run["run_id"])
            datasets[name]["items"][item_id] = {
                "id": item_id, "input": case["input"], "expected_output": case["expected_output"],
                "metadata": {"case_id": case_id, "run_id": run["run_id"]},
            }
            datasets[name]["runs"][group["version"]][item_id] = run
    return datasets


def run_name(version, runs):
    """Dataset run name: the version plus a short hash of its graded runs."""
    digest = hashlib.sha256(json.dumps(runs, sort_keys=True, default=str).encode()).hexdigest()
    return f"{version}-{digest[:8]}"


def _existing_runs(client, dataset_id):
    names, cursor = set(), None
    while True:
        page = client.api.experiments.list(from_start_time=_EPOCH, dataset_id=dataset_id,
                                           limit=100, **({"cursor": cursor} if cursor else {}))
        names.update(e.name for e in page.data)
        cursor = getattr(page.meta, "cursor", None)
        if not cursor or not page.data:
            return names


def export(cases, groups, client, prefix="agent-evals"):
    """Send the plan to Langfuse. Returns {dataset: {"sent": [...], "skipped": [...]}}, run names."""
    result = {}
    for name, content in sorted(plan(cases, groups, prefix).items()):
        created = client.create_dataset(name=name, description="Recorded runs graded by evalsuite")
        for item in content["items"].values():
            client.create_dataset_item(dataset_name=name, **item)
        existing = _existing_runs(client, created.id)
        dataset = client.get_dataset(name)
        done = result.setdefault(name, {"sent": [], "skipped": []})
        for version, runs in sorted(content["runs"].items()):
            label = run_name(version, runs)
            if label in existing:
                done["skipped"].append(label)
                continue
            dataset.run_experiment(
                name=f"evalsuite {version}", run_name=label,
                description=f"Recorded {version} runs, graded by checks C1-C11",
                task=_task(runs), evaluators=[_evaluator(name, runs)],
                run_evaluators=[_pass_rate], max_concurrency=4,
                metadata={"source": "evalsuite", "version": version})
            done["sent"].append(label)
    client.flush()
    return result


def _task(runs):
    def task(*, item, **_):
        run = runs.get(item.id)
        if run is None:
            return None  # this item has no run in this version
        return {"response": run["response_text"], "tool_calls": run["tool_calls"]}
    return task


def _evaluator(dataset, runs):
    def evaluate(*, metadata=None, **_):
        meta = metadata or {}
        run = runs.get(_item_id(dataset, meta.get("case_id"), meta.get("run_id")))
        if run is None:
            return []  # this item has no run in this version
        scores = [_evaluation("verdict", run["verdict"], data_type="CATEGORICAL")]
        if run.get("expected_label"):
            match = {"good": "PASS", "borderline": "BORDERLINE", "bad": "FAIL"}[run["expected_label"]]
            scores.append(_evaluation("label_match", match == run["verdict"], data_type="BOOLEAN",
                                      comment=f"label {run['expected_label']}"))
        scores += [_evaluation(f"{c['check_id']}", STATUS_VALUE[c["status"]], data_type="NUMERIC",
                               comment=f"{c['status']}: {c['reason']}")
                   for c in run["checks"] if c["status"] in STATUS_VALUE]
        if "judge" in run:
            scores.append(_evaluation("J1 judge", run["judge"]["score"], data_type="NUMERIC",
                                      comment=run["judge"]["reason"]))
        return scores
    return evaluate


def _pass_rate(*, item_results, **_):
    verdicts = [e.value for r in item_results for e in (r.evaluations or []) if e.name == "verdict"]
    rate = sum(v == "PASS" for v in verdicts) / len(verdicts) if verdicts else 0.0
    return _evaluation("pass_rate", round(rate, 3), data_type="NUMERIC",
                       comment=f"{len(verdicts)} runs")


# Backlog B8.2 (PL11.R6): mirror the review queue into a Langfuse annotation queue.

MAX_PAGES = 200   # bounds the pages one lookup reads


def review_targets(cases, groups, queue, prefix="agent-evals"):
    """Where each review queue item's runs went in the export: {(dataset, run label): [item
    ids]}, sorted. An item without a run id (non-deterministic trials) names every run of its
    group. Items whose case and version were not graded are left out."""
    planned = plan(cases, groups, prefix)
    labels = {(name, version): run_name(version, runs)
              for name, content in planned.items() for version, runs in content["runs"].items()}
    by_key = {(g["case_id"], g["version"]): g for g in groups}
    found = defaultdict(set)
    for entry in queue:
        group = by_key.get((entry["case_id"], entry["version"]))
        if group is None:
            continue
        name = f"{prefix}/{'trials' if group['trials'] else 'examples'}"
        for run in group["runs"]:
            if entry.get("run_id") in (None, run["run_id"]):
                found[(name, labels[(name, group["version"])])].add(
                    _item_id(name, entry["case_id"], run["run_id"]))
    return {k: sorted(v) for k, v in sorted(found.items())}


def _pages(fetch):
    for page in range(1, MAX_PAGES + 1):
        answer = fetch(page)
        yield from answer.data
        if page >= (getattr(answer.meta, "total_pages", None) or page):
            return
    raise ExportError(f"Langfuse returned more than {MAX_PAGES} pages")


def _queue_id(client, queue):
    """The id of the annotation queue named (or with the id) queue. Raises ExportError."""
    for found in _pages(lambda p: client.api.annotation_queues.list_queues(page=p, limit=100)):
        if queue in (found.name, found.id):
            return found.id
    raise ExportError(f"Langfuse has no annotation queue {queue!r}; create it in Langfuse "
                      "with the score configs reviewers should fill in")


def _traces(client, dataset, label):
    """{dataset item id: trace id} of one exported dataset run; {} if it was not exported."""
    try:
        dataset_id = client.api.datasets.get(dataset).id
    except Exception as error:   # the SDK's ApiError; only "not found" means "not exported"
        if getattr(error, "status_code", None) == 404:
            return {}
        raise
    traces, cursor = {}, None
    for _ in range(MAX_PAGES):
        page = client.api.experiments.list_items(
            from_start_time=_EPOCH, experiment_name=label, dataset_id=dataset_id, limit=100,
            **({"cursor": cursor} if cursor else {}))
        traces.update({i.experiment_item_id: i.trace_id for i in page.data if i.trace_id})
        cursor = getattr(page.meta, "cursor", None)
        if not cursor or not page.data:
            return traces
    raise ExportError(f"Langfuse returned more than {MAX_PAGES} pages")


def mirror(cases, groups, queue_items, client, queue, prefix="agent-evals"):
    """Add the trace of each review queue item's runs to the Langfuse annotation queue.
    Returns counts: runs, added, already (in the queue), not_exported (no trace: export
    the evaluation first). Adding the same items again adds nothing."""
    queue_id = _queue_id(client, queue)
    present = {i.object_id for i in _pages(lambda p: client.api.annotation_queues
                                           .list_queue_items(queue_id, page=p, limit=100))}
    counts = {"runs": 0, "added": 0, "already": 0, "not_exported": 0}
    for (dataset, label), item_ids in review_targets(cases, groups, queue_items, prefix).items():
        traces = _traces(client, dataset, label)
        for item_id in item_ids:
            counts["runs"] += 1
            trace = traces.get(item_id)
            if trace is None:
                counts["not_exported"] += 1
            elif trace in present:
                counts["already"] += 1
            else:
                client.api.annotation_queues.create_queue_item(queue_id, object_id=trace,
                                                               object_type="TRACE")
                present.add(trace)
                counts["added"] += 1
    return counts
