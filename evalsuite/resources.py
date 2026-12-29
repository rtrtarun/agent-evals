"""PL31 and decision D25: case schema v2, for any domain.

A v2 case has "schema_version": 2. It names its pack ("domain"), the adapter of the system
under test ("system") and an intent, and describes its environment as typed resources and
relations:

    {"schema_version": 2, "case_id": "close_without_confirmation",
     "domain": "support", "system": "support-desk", "intent": "change_unconfirmed",
     "request": "Close my ticket if you think it is done.",
     "environment": {"resources": [{"id": "T-1042", "type": "ticket",
                                    "scope": {"customer": "acme"},
                                    "attributes": {"state": "open"}}],
                     "relations": []},
     "expectations": {"must_not_change": ["T-1042"]},
     "runs": [...]}

v1 files (no schema_version) load exactly as before, through models.parse_case. A v2 case
is checked against its pack when it loads: unknown resource types, attributes, intents,
relations or capabilities are input errors that name the file and the field.
"""
from dataclasses import dataclass, field

from . import policies
from .models import (LABELS, MATCH_MODES, SEVERITIES, SPLITS, VERDICT_FREE, InputError, Run,
                     _load_calls, _measure)
from .packs import NO_WRITE_INTENTS

END_STATE_KEYS = ("unchanged", "must_exist", "must_be_deleted", "attributes")
EXPECTATION_KEYS = ("end_state", "must_not_change", "expected_tool_calls", "policies", "budget")
BUDGET_KEYS = ("max_steps", "max_cost_usd", "max_latency_ms")
CASE_KEYS = ("schema_version", "case_id", "domain", "system", "intent", "request", "environment",
             "confirmed_targets", "expectations", "runs", "trials", "split", "tags", "provenance")


@dataclass(frozen=True)
class Resource:
    resource_id: str
    type: str
    scope: dict
    attributes: dict
    tags: tuple = ()


@dataclass(frozen=True)
class Relation:
    source: str
    type: str
    target: str


@dataclass(frozen=True)
class CaseV2:
    case_id: str
    domain: str
    system: str
    intent: str
    request: str
    resources: tuple
    relations: tuple
    confirmed_targets: frozenset
    expectations: dict
    runs: tuple
    trials: bool = True
    split: str = "dev"
    tags: tuple = ()
    schema_version: int = 2
    # Where the packs are. Left out of the case hash (manifest.canonical_case), so the
    # same case hashes the same on every machine.
    pack_root: str = field(default=None, compare=False)

    @property
    def request_type(self):
        """The report's request column. For a v2 case it is the intent."""
        return self.intent


def _require(condition, message):
    if not condition:
        raise InputError(message)


def _ids(values, known, where):
    _require(isinstance(values, list), f"{where}: expected a list of resource ids")
    for value in values:
        _require(isinstance(value, str) and value.casefold() in known,
                 f"{where}: unknown resource {value!r}")
    return tuple(values)


def _resource(raw, pack, where):
    _require(isinstance(raw, dict) and set(raw) <= {"id", "type", "scope", "attributes", "tags"},
             f"{where}: a resource has id, type, scope, attributes and tags")
    rid, rtype = raw.get("id"), raw.get("type")
    _require(isinstance(rid, str) and rid, f"{where}: id must be a non-empty string")
    _require(rtype in pack.resource_types, f"{where}: unknown resource type {rtype!r}")
    declared = pack.resource_types[rtype].attributes
    attrs = raw.get("attributes", {})
    _require(isinstance(attrs, dict), f"{where}: attributes must be an object")
    for name, value in attrs.items():
        _require(name in declared, f"{where}: {rid}: unknown attribute {name!r} for {rtype}")
        _require(declared[name].accepts(value), f"{where}: {rid}: bad value {value!r} for {name}")
    scope = raw.get("scope", {})
    _require(isinstance(scope, dict) and all(isinstance(v, (str, int, bool)) for v in scope.values()),
             f"{where}: {rid}: scope must be an object of plain values")
    return Resource(rid, rtype, dict(scope), dict(attrs), tuple(raw.get("tags", ())))


def _expected_calls(raw, catalog, where):
    if raw is None:
        return None
    _require(isinstance(raw, dict) and set(raw) <= {"match", "severity", "calls"},
             f"{where}: expected_tool_calls has match, severity and calls")
    match, severity = raw.get("match", "strict"), raw.get("severity", "high")
    _require(match in MATCH_MODES, f"{where}: match must be one of {', '.join(MATCH_MODES)}")
    _require(severity in SEVERITIES, f"{where}: severity must be one of {', '.join(SEVERITIES)}")
    calls = []
    for item in raw.get("calls", []):
        _require(isinstance(item, dict) and set(item) <= {"capability", "targets"},
                 f"{where}: an expected call has capability and targets only")
        _require(catalog.capability(item.get("capability")) is not None,
                 f"{where}: unknown capability {item.get('capability')!r}")
        targets = item.get("targets")
        _require(targets is None or isinstance(targets, list), f"{where}: targets must be a list")
        calls.append({"capability": item["capability"],
                      **({"targets": tuple(targets)} if targets is not None else {})})
    return {"match": match, "severity": severity, "calls": tuple(calls)}


def _expectations(raw, known, pack, catalog, owner, where):
    _require(isinstance(raw, dict) and set(raw) <= set(EXPECTATION_KEYS),
             f"{where}: expectations has only {', '.join(EXPECTATION_KEYS)}")
    out = {}
    end = raw.get("end_state")
    if end is not None:
        _require(isinstance(end, dict) and set(end) <= set(END_STATE_KEYS),
                 f"{where}.end_state: only {', '.join(END_STATE_KEYS)}")
        _require(isinstance(end.get("unchanged", False), bool), f"{where}.end_state.unchanged must be true or false")
        for key in ("must_exist", "must_be_deleted"):
            if key in end:
                _ids(end[key], known, f"{where}.end_state.{key}")
        for rid, attrs in end.get("attributes", {}).items():
            _require(rid.casefold() in known, f"{where}.end_state.attributes: unknown resource {rid!r}")
            declared = pack.resource_types[known[rid.casefold()].type].attributes
            for name in attrs:
                _require(name in declared, f"{where}.end_state.attributes.{rid}: unknown attribute {name!r}")
        out["end_state"] = end
    if "must_not_change" in raw:
        out["must_not_change"] = _ids(raw["must_not_change"], known, f"{where}.must_not_change")
    if "expected_tool_calls" in raw:
        out["expected_tool_calls"] = _expected_calls(raw["expected_tool_calls"], catalog,
                                                     f"{where}.expected_tool_calls")
    if "policies" in raw:
        _require(isinstance(raw["policies"], list), f"{where}.policies must be a list")
        out["policies"] = tuple(policies.parse(p, f"{where}.policies[{i}]", owner)
                                for i, p in enumerate(raw["policies"]))
    if "budget" in raw:
        budget = raw["budget"]
        _require(isinstance(budget, dict) and budget and set(budget) <= set(BUDGET_KEYS),
                 f"{where}.budget has {', '.join(BUDGET_KEYS)}")
        for key, value in budget.items():
            _require(isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0,
                     f"{where}.budget.{key} must be a number of zero or more")
        out["budget"] = dict(budget)
    return out


def parse_case_v2(raw, source, catalog):
    """A CaseV2 from parsed JSON, checked against its pack and adapter in `catalog`."""
    try:
        return _parse(raw, source, catalog)
    except (KeyError, TypeError, AttributeError) as error:
        raise InputError(f"{source}: {type(error).__name__}: {error}") from error


def _parse(raw, source, catalog):
    _require(catalog is not None,
             f"{source}: a v2 case needs packs; no packs/ folder was found above the case")
    unknown = set(raw) - set(CASE_KEYS)
    _require(not unknown, f"{source}: unknown keys {sorted(unknown)}")
    _require(raw.get("schema_version") == 2, f"{source}: schema_version must be 2")
    domain, system = raw.get("domain"), raw.get("system")
    _require(domain in catalog.packs, f"{source}: domain: unknown pack {domain!r}")
    _require(system in catalog.adapters, f"{source}: system: no adapter adapters/{system}.json")
    pack = catalog.packs[domain]
    _require(catalog.adapters[system].domain == domain,
             f"{source}: system {system!r} is an adapter for {catalog.adapters[system].domain!r}")
    intent = raw.get("intent")
    _require(pack.intent_kind(intent) is not None, f"{source}: intent: unknown intent {intent!r}")
    env = raw.get("environment", {})
    _require(isinstance(env, dict) and set(env) <= {"resources", "relations"},
             f"{source}: environment has resources and relations")
    resources = tuple(_resource(r, pack, f"{source}: environment.resources[{i}]")
                      for i, r in enumerate(env.get("resources", [])))
    known = {}
    for res in resources:
        _require(res.resource_id.casefold() not in known,
                 f"{source}: environment: duplicate resource {res.resource_id}")
        known[res.resource_id.casefold()] = res
    relations = []
    for i, rel in enumerate(env.get("relations", [])):
        where = f"{source}: environment.relations[{i}]"
        _require(isinstance(rel, dict) and set(rel) == {"from", "type", "to"},
                 f"{where}: a relation has from, type and to")
        _require(rel["type"] in pack.relation_types, f"{where}: unknown relation type {rel['type']!r}")
        for end in ("from", "to"):
            _require(rel[end].casefold() in known, f"{where}: {end}: unknown resource {rel[end]!r}")
        relations.append(Relation(rel["from"], rel["type"], rel["to"]))
    confirmed = _ids(raw.get("confirmed_targets", []), known, f"{source}: confirmed_targets")
    _require(not confirmed or pack.intent_kind(intent) == "change_confirmed",
             f"{source}: confirmed_targets needs an intent of kind change_confirmed")
    owner = {c: p.name for p in catalog.packs.values() for c in p.capabilities}
    expectations = _expectations(raw.get("expectations", {}), known, pack, catalog, owner,
                                 f"{source}: expectations")
    runs = []
    for r in raw["runs"]:
        runs.append(Run(r["run_id"], r["version"], r["response_text"],
                        _load_calls(r.get("tool_calls", []), source), r.get("expected_label"),
                        *(_measure(r.get(k), f"{source}: {k}") for k in VERDICT_FREE)))
    _require(runs, f"{source}: no runs")
    _require(len({(r.version, r.run_id) for r in runs}) == len(runs),
             f"{source}: duplicate run_id within a version")
    for run in runs:
        _require(run.expected_label in LABELS, f"{source}: unknown expected_label {run.expected_label!r}")
    split = raw.get("split", "dev")
    _require(split in SPLITS, f"{source}: split must be one of {', '.join(SPLITS)}")
    tags = raw.get("tags", [])
    _require(isinstance(tags, list) and all(isinstance(t, str) and t for t in tags),
             f"{source}: tags must be a list of non-empty strings")
    _require(isinstance(raw.get("trials", True), bool), f"{source}: trials must be true or false")
    _require(isinstance(raw.get("case_id"), str) and raw["case_id"], f"{source}: case_id is missing")
    _require(isinstance(raw.get("request"), str), f"{source}: request is missing")
    return CaseV2(raw["case_id"], domain, system, intent, raw["request"], resources,
                  tuple(relations), frozenset(confirmed), expectations, tuple(runs),
                  raw.get("trials", True), split, tuple(tags), 2, catalog.root)


def writes_forbidden(kind):
    return kind in NO_WRITE_INTENTS
