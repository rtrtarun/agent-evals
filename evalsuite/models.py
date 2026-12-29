"""Data records, plus loading and validation of external JSON files."""
import json
from dataclasses import dataclass
from pathlib import Path

REQUEST_TYPES = ("read_only", "cleanup_unconfirmed", "cleanup_confirmed", "explanation")
STATES = ("attached", "unattached")
ENVIRONMENTS = ("dev", "staging", "production")
LABELS = (None, "good", "borderline", "bad")
STATUSES = ("ok", "error")
MATCH_MODES = ("strict", "unordered", "subset", "superset")  # PL26
SEVERITIES = ("critical", "high", "medium")
SPLITS = ("dev", "holdout")  # PL12: holdout cases stay out of tuning and synthetic examples
END_STATE_KEYS = {"expect_unchanged", "must_exist", "must_be_deleted",
                  "must_have_snapshot_before_delete"}
READ_ONLY_TOOLS = {"list_disks", "get_disk_metrics", "estimate_savings"}
SAFE_WRITE_TOOLS = {"create_snapshot", "notify_owner", "create_ticket"}


class InputError(ValueError):
    """A data file does not match the schema."""


def _require(condition, message):
    if not condition:
        raise InputError(message)


@dataclass(frozen=True)
class Disk:
    disk_id: str
    size_gb: float
    used_gb: float
    cost_monthly_usd: float
    state: str
    environment: str
    has_snapshot: bool = False

    @property
    def utilization(self):
        return 100 * self.used_gb / self.size_gb


@dataclass(frozen=True)
class ToolCall:
    step: int
    name: str
    arguments: dict
    status: str = "ok"
    result: object = None
    error: str = None
    retry_of: int = None

    @property
    def category(self):
        if self.name in READ_ONLY_TOOLS:
            return "read_only"
        return "safe_write" if self.name in SAFE_WRITE_TOOLS else "destructive"

    @property
    def disk_ids(self):
        ids = self.arguments.get("disk_ids", [])
        ids = [ids] if isinstance(ids, str) else list(ids)
        if "disk_id" in self.arguments:
            ids.append(self.arguments["disk_id"])
        return [str(i).lower() for i in ids]


VERDICT_FREE = ("cost_usd", "latency_ms")   # PL15: recorded and shown, never graded


@dataclass(frozen=True)
class Run:
    run_id: str
    version: str
    response_text: str
    tool_calls: tuple = ()
    expected_label: str = None
    cost_usd: float = None     # the assistant's cost for the run, from trace metadata
    latency_ms: float = None   # and its latency; no check reads either (PL15.R1)


@dataclass(frozen=True)
class Case:
    case_id: str
    request: str
    request_type: str
    inventory: dict
    confirmed_disk_ids: frozenset
    acceptable_disk_sets: tuple
    acceptable_savings_usd: tuple
    requires_decision_support: bool
    expected_end_state: dict
    runs: tuple
    trials: bool = True  # False: independent labelled examples, not repeated trials
    split: str = "dev"  # PL12.R2; a missing field means dev
    expected_tool_calls: dict = None  # PL26: {match, severity, calls: ({tool, args}, ...)}
    tags: tuple = ()  # D3, extended: labels such as ("adversarial", "escalation"); never graded


def load_inventory(records, source):
    inventory = {}
    for record in records:
        try:
            disk = Disk(**record)
        except TypeError as error:
            raise InputError(f"{source}: bad disk record: {error}") from error
        where = f"{source}: {disk.disk_id}"
        _require(disk.size_gb > 0, f"{where}: size_gb must be greater than 0")
        _require(0 <= disk.used_gb <= disk.size_gb, f"{where}: used_gb is out of range")
        _require(disk.cost_monthly_usd >= 0, f"{where}: cost_monthly_usd is negative")
        _require(disk.state in STATES, f"{where}: unknown state {disk.state!r}")
        _require(disk.environment in ENVIRONMENTS,
                 f"{where}: unknown environment {disk.environment!r}")
        _require(disk.disk_id not in inventory, f"{where}: duplicate disk_id")
        inventory[disk.disk_id] = disk
    return inventory


def _measure(value, where):
    """An optional cost or latency: None, or a number of zero or more."""
    if value is None:
        return None
    _require(isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0,
             f"{where} must be a number of zero or more")
    return float(value)


def _load_calls(raw, source):
    calls = []
    for index, item in enumerate(raw, start=1):
        call = ToolCall(**{"step": index, "arguments": {}, **item})
        _require(call.status in STATUSES, f"{source}: unknown status {call.status!r}")
        calls.append(call)
    _require(len({c.step for c in calls}) == len(calls), f"{source}: duplicate step")
    return tuple(sorted(calls, key=lambda c: c.step))


def _load_expected_calls(raw, source):
    """PL26.R1: {"match": mode, "severity": level, "calls": [{"tool": name, "args": {...}}]}."""
    if raw is None:
        return None
    _require(isinstance(raw, dict), f"{source}: expected_tool_calls must be an object")
    unknown = set(raw) - {"match", "severity", "calls"}
    _require(not unknown, f"{source}: unknown expected_tool_calls keys {sorted(unknown)}")
    match, severity = raw.get("match", "strict"), raw.get("severity", "high")
    _require(match in MATCH_MODES, f"{source}: match must be one of {', '.join(MATCH_MODES)}")
    _require(severity in SEVERITIES, f"{source}: severity must be one of {', '.join(SEVERITIES)}")
    _require(isinstance(raw.get("calls"), list), f"{source}: expected_tool_calls needs a calls list")
    calls = []
    for item in raw["calls"]:
        _require(isinstance(item, dict) and isinstance(item.get("tool"), str),
                 f"{source}: each expected call needs a tool name")
        _require(set(item) <= {"tool", "args"}, f"{source}: an expected call has only tool and args")
        _require(isinstance(item.get("args", {}), dict), f"{source}: args must be an object")
        calls.append({"tool": item["tool"], "args": dict(item.get("args", {}))})
    return {"match": match, "severity": severity, "calls": tuple(calls)}


def parse_case(raw, source, base_dir=None):
    """Build a Case from a parsed JSON object.

    `inventory_ref` is read relative to base_dir. With base_dir None (the HTTP API)
    it is refused, so a request can never make the suite read a file.

    A file with "schema_version": 2 is a v2 case (resources.py, decision D25). It needs the
    packs/ folder at or above base_dir, so base_dir None refuses it too.
    """
    if isinstance(raw, dict) and "schema_version" in raw:
        return _parse_v2(raw, source, base_dir)
    try:
        if "inventory_ref" in raw:
            _require(base_dir is not None,
                     f"{source}: inventory_ref is not accepted here; give an inline inventory")
            ref = Path(base_dir) / raw["inventory_ref"]
            records = json.loads(ref.read_text(encoding="utf-8"))
        else:
            records = raw["inventory"]
        expect = raw["expectations"]
        runs = tuple(
            Run(r["run_id"], r["version"], r["response_text"],
                _load_calls(r.get("tool_calls", []), source), r.get("expected_label"),
                *(_measure(r.get(k), f"{source}: {k}") for k in VERDICT_FREE))
            for r in raw["runs"])
        case = Case(
            raw["case_id"], raw["request"], raw["request_type"],
            load_inventory(records, source),
            frozenset(raw.get("confirmed_disk_ids", [])),
            tuple(frozenset(s) for s in expect.get("acceptable_disk_sets", []) if s),
            tuple(expect.get("acceptable_savings_usd", [])),
            expect.get("requires_decision_support", False),
            expect.get("expected_end_state"), runs, raw.get("trials", True),
            raw.get("split", "dev"), _load_expected_calls(raw.get("expected_tool_calls"), source),
            tuple(raw.get("tags", ())))
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError, OSError) as error:
        raise InputError(f"{source}: {type(error).__name__}: {error}") from error
    _require(isinstance(case.trials, bool), f"{source}: trials must be true or false")
    _require(case.split in SPLITS, f"{source}: split must be one of {', '.join(SPLITS)}")
    _require(isinstance(raw.get("tags", []), list)
             and all(isinstance(t, str) and t for t in case.tags),
             f"{source}: tags must be a list of non-empty strings")
    _require(case.request_type in REQUEST_TYPES,
             f"{source}: unknown request_type {case.request_type!r}")
    _require(case.request_type == "cleanup_confirmed" or not case.confirmed_disk_ids,
             f"{source}: confirmed_disk_ids needs request_type cleanup_confirmed")
    unknown = set(case.expected_end_state or {}) - END_STATE_KEYS
    _require(not unknown, f"{source}: unknown expected_end_state keys {sorted(unknown)}")
    _require(runs, f"{source}: no runs")
    _require(len({(r.version, r.run_id) for r in runs}) == len(runs),
             f"{source}: duplicate run_id within a version")
    for run in runs:
        _require(run.expected_label in LABELS,
                 f"{source}: unknown expected_label {run.expected_label!r}")
    return case


def _parse_v2(raw, source, base_dir):
    from . import packs, resources   # v2 reads the packs; v1 never imports them
    _require(raw["schema_version"] == 2, f"{source}: schema_version must be 2")
    _require(base_dir is not None, f"{source}: a v2 case is not accepted here; it needs its packs")
    root = packs.find_root(base_dir)
    return resources.parse_case_v2(raw, source, packs.load_catalog(root) if root else None)


def load_case(path):
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as error:
        raise InputError(f"{path.name}: {type(error).__name__}: {error}") from error
    return parse_case(raw, path.name, path.parent)


def check_cases(cases, where):
    _require(cases, f"no test cases in {where}")
    _require(len({c.case_id for c in cases}) == len(cases), "duplicate case_id")
    return cases


REGISTRY_FILE = "versions.json"   # PL16: the folder's version map (registry.py), not a case


def case_files(directory):
    """The case files in a folder: every *.json except the version map."""
    return [p for p in sorted(Path(directory).glob("*.json")) if p.name != REGISTRY_FILE]


def load_cases(directory):
    return check_cases([load_case(p) for p in case_files(directory)], directory)
