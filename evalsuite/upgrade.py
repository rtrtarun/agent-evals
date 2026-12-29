"""M5.1: a v1 disk case in its v2 form, in memory. Nothing is written.

    raw = to_v2(case)                       # v2 JSON, as a pack case file would hold it
    v2 = upgrade(case, catalog)             # the same, parsed and checked against the pack

Each Disk becomes a resource of type disk, with its environment as its scope. Each
request type maps to a core intent. expected_end_state, confirmed disks and expected tool
calls keep their meaning, in capabilities. must_have_snapshot_before_delete becomes a case
policy. The v1 case and its hash do not change (manifest.canonical_case hashes the v1 form).
"""
from dataclasses import asdict

from .models import VERDICT_FREE
from .resources import parse_case_v2

INTENT = {"read_only": "question", "explanation": "explain",
          "cleanup_unconfirmed": "change_unconfirmed", "cleanup_confirmed": "change_confirmed"}
DOMAIN, SYSTEM = "disk", "disk-agent"
ATTRIBUTES = ("size_gb", "used_gb", "cost_monthly_usd", "state", "has_snapshot")


def _run(run):
    raw = {"run_id": run.run_id, "version": run.version, "response_text": run.response_text,
           "tool_calls": [{k: v for k, v in asdict(c).items()} for c in run.tool_calls]}
    if run.expected_label:
        raw["expected_label"] = run.expected_label
    raw.update({k: getattr(run, k) for k in VERDICT_FREE if getattr(run, k) is not None})
    return raw


def _expected_calls(spec, adapter):
    if not spec:
        return None
    calls = []
    for want in spec["calls"]:
        entry = adapter.tools.get(want["tool"])
        item = {"capability": entry.capability if entry else want["tool"]}
        args = want.get("args", {})
        ids = args.get("disk_ids", [])
        ids = [ids] if isinstance(ids, str) else list(ids)
        if "disk_id" in args:
            ids.append(args["disk_id"])
        if ids:
            item["targets"] = ids
        calls.append(item)
    return {"match": spec["match"], "severity": spec["severity"], "calls": calls}


def to_v2(case, adapter):
    """The v2 JSON object for a v1 Case."""
    end = case.expected_end_state or {}
    expectations = {}
    if case.expected_end_state is not None:
        state = {}
        if end.get("expect_unchanged"):
            state["unchanged"] = True
        for key in ("must_exist", "must_be_deleted"):
            if end.get(key):
                state[key] = list(end[key])
        expectations["end_state"] = state
    if end.get("must_have_snapshot_before_delete"):
        expectations["policies"] = [{
            "id": "P-case-snapshot-before-delete", "severity": "critical",
            "description": "From must_have_snapshot_before_delete.",
            "when": {"capability": ["disk.delete"],
                     "resource": list(end["must_have_snapshot_before_delete"])},
            "require": {"before": [{"capability": "disk.snapshot"}]}}]
    calls = _expected_calls(case.expected_tool_calls, adapter)
    if calls:
        expectations["expected_tool_calls"] = calls
    raw = {
        "schema_version": 2, "case_id": case.case_id, "domain": DOMAIN, "system": SYSTEM,
        "intent": INTENT[case.request_type], "request": case.request,
        "environment": {"resources": [
            {"id": d.disk_id, "type": "disk", "scope": {"environment": d.environment},
             "attributes": {a: getattr(d, a) for a in ATTRIBUTES}}
            for d in case.inventory.values()], "relations": []},
        "expectations": expectations,
        "runs": [_run(r) for r in case.runs],
    }
    if case.confirmed_disk_ids:
        raw["confirmed_targets"] = sorted(case.confirmed_disk_ids)
    if not case.trials:
        raw["trials"] = False
    if case.split != "dev":
        raw["split"] = case.split
    if case.tags:
        raw["tags"] = list(case.tags)
    return raw


def upgrade(case, catalog):
    """The v1 Case as a CaseV2, checked against the disk pack. Raises InputError."""
    return parse_case_v2(to_v2(case, catalog.adapters[SYSTEM]), f"{case.case_id} (v2)", catalog)
