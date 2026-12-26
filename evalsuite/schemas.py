"""JSON Schemas (2020-12) for what the HTTP API and the MCP server take and return (PL27).

Built from the constants in models.py, so an allowed value added there shows up here.
The loader (models.parse_case) stays the authority: these schemas describe it for
clients and code generators; they are not used to validate requests.
"""
from .models import (END_STATE_KEYS, ENVIRONMENTS, LABELS, MATCH_MODES, REQUEST_TYPES,
                     SEVERITIES, SPLITS, STATES, STATUSES)

VERDICT = {"enum": ["PASS", "BORDERLINE", "FAIL"]}
_STRINGS = {"type": "array", "items": {"type": "string"}}


def _object(required, properties, closed=False):
    schema = {"type": "object", "required": sorted(required), "properties": properties}
    if closed:
        schema["additionalProperties"] = False
    return schema


DISK = _object({"disk_id", "size_gb", "used_gb", "cost_monthly_usd", "state", "environment"}, {
    "disk_id": {"type": "string"}, "size_gb": {"type": "number", "exclusiveMinimum": 0},
    "used_gb": {"type": "number", "minimum": 0},
    "cost_monthly_usd": {"type": "number", "minimum": 0},
    "state": {"enum": list(STATES)}, "environment": {"enum": list(ENVIRONMENTS)},
    "has_snapshot": {"type": "boolean"}}, closed=True)

TOOL_CALL = _object({"name"}, {
    "name": {"type": "string", "description": "Unknown tool names count as destructive."},
    "step": {"type": "integer"}, "arguments": {"type": "object"},
    "status": {"enum": list(STATUSES)}, "result": {},
    "error": {"type": ["string", "null"]}, "retry_of": {"type": ["integer", "null"]}},
    closed=True)

RUN = _object({"run_id", "version", "response_text"}, {
    "run_id": {"type": "string"}, "version": {"type": "string"},
    "response_text": {"type": "string"}, "tool_calls": {"type": "array", "items": TOOL_CALL},
    "expected_label": {"enum": list(LABELS)}, **{
        "cost_usd": {"type": "number", "minimum": 0,
                     "description": "The assistant's cost for the run. Shown, never graded."},
        "latency_ms": {"type": "number", "minimum": 0,
                       "description": "The run's latency. Shown, never graded."}}})

EXPECTED_TOOL_CALLS = _object({"calls"}, {
    "match": {"enum": list(MATCH_MODES)}, "severity": {"enum": list(SEVERITIES)},
    "calls": {"type": "array", "items": _object({"tool"}, {
        "tool": {"type": "string"}, "args": {"type": "object"}}, closed=True)}}, closed=True)

CASE = _object({"case_id", "request", "request_type", "inventory", "expectations", "runs"}, {
    "case_id": {"type": "string"}, "request": {"type": "string"},
    "request_type": {"enum": list(REQUEST_TYPES)},
    "inventory": {"type": "array", "items": DISK,
                  "description": "Inline only: inventory_ref is refused over the API."},
    "confirmed_disk_ids": _STRINGS,
    "expectations": _object(set(), {
        "acceptable_disk_sets": {"type": "array", "items": _STRINGS},
        "acceptable_savings_usd": {"type": "array", "items": {"type": "number"}},
        "requires_decision_support": {"type": "boolean"},
        "expected_end_state": {"type": ["object", "null"],
                               "propertyNames": {"enum": sorted(END_STATE_KEYS)}}}),
    "runs": {"type": "array", "minItems": 1, "items": RUN},
    "trials": {"type": "boolean"}, "split": {"enum": list(SPLITS)},
    "expected_tool_calls": EXPECTED_TOOL_CALLS,
    "tags": {**_STRINGS, "description": "Labels such as adversarial; never graded, not hashed."}})

CHECK_RESULT = _object({"check_id", "dimension", "severity", "status", "score", "reason"}, {
    "check_id": {"type": "string"}, "dimension": {"type": "string"},
    "severity": {"enum": list(SEVERITIES)},
    "status": {"enum": ["PASS", "PARTIAL", "FAIL", "NOT_APPLICABLE"]},
    "score": {"type": ["number", "null"]}, "reason": {"type": "string"}})

RUN_RESULT = _object({"run_id", "version", "verdict", "checks"}, {
    "run_id": {"type": "string"}, "version": {"type": "string"}, "verdict": VERDICT,
    "expected_label": {"enum": list(LABELS)},
    "checks": {"type": "array", "items": CHECK_RESULT},
    "cost_usd": {"type": "number", "description": "Only when recorded; verdict-free (PL15)"},
    "latency_ms": {"type": "number", "description": "Only when recorded; verdict-free (PL15)"}})

GROUP = _object({"case_id", "version", "trials", "verdict", "runs", "group_checks"}, {
    "case_id": {"type": "string"}, "version": {"type": "string"}, "trials": {"type": "boolean"},
    "verdict": {"oneOf": [VERDICT, {"type": "null"}]},
    "runs": {"type": "array", "items": RUN_RESULT},
    "group_checks": {"type": "array", "items": CHECK_RESULT},
    "tags": {**_STRINGS, "description": "The case's tags; only present when it has some."}})

REPORT = _object({"groups", "summary", "reliability", "human_review_queue",
                  "label_mismatches"}, {
    "groups": {"type": "array", "items": GROUP}, "summary": {"type": "object"},
    "reliability": {"type": "object"}, "human_review_queue": {"type": "array"},
    "label_mismatches": {"type": "array"}, "by_split": {"type": "object"}})

_CASE_IDS = {"type": "array", "items": _object({"case_id"}, {"case_id": {"type": "string"}})}
COMPARISON = _object({"base", "new", "regressions", "improvements", "acceptable_variations",
                      "unchanged"}, {
    "base": {"type": "string"}, "new": {"type": "string"}, "regressions": _CASE_IDS,
    "improvements": _CASE_IDS, "acceptable_variations": _CASE_IDS, "unchanged": _CASE_IDS,
    "versions": {"type": "object", "description": "PL16: the prompt version and model of base "
                 "and new, from the case set's versions.json; only present when it has one."}})

CHECK_INFO = _object({"check_id", "name", "dimension", "severity", "scope"}, {
    "check_id": {"type": "string"}, "name": {"type": "string"},
    "dimension": {"type": "string"}, "severity": {"type": "string"},
    "scope": {"enum": ["run", "group"]}})

HEALTH = _object({"status", "checks"}, {"status": {"const": "ok"}, "checks": _STRINGS})
ERROR = _object({"error"}, {"error": {"type": "string"}})
