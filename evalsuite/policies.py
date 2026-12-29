"""PL32: declarative policies over a run's resolved calls (decision D21 C: our JSON rules,
standard library only; an export to Cedar or Rego comes later).

    {"id": "P-close-needs-confirmation", "severity": "high",
     "when": {"capability": ["ticket.close"]},
     "require": {"before": [{"user_confirmed": "target"}]}}

`when` selects calls by capability, effect class, capability tag, the case intent, the
target's id ("resource"), and the attributes or scope of a target. `require` has one form:

    before  each selected target first gets a successful call of a capability or tag,
            or is a target that the user confirmed
    never   no selected call is allowed, whatever its status
    count   at most {"max": n} selected calls

A failed policy is a G8 failure at the policy's own severity. Policies have no code: the
loader refuses every other key.
"""
import json
from dataclasses import dataclass
from pathlib import Path

from .models import InputError, SEVERITIES

WHEN_KEYS = ("capability", "effect", "tag", "intent", "resource", "target", "scope")
BEFORE_KEYS = ("capability", "tag", "user_confirmed")


@dataclass(frozen=True)
class Policy:
    policy_id: str
    severity: str
    when: dict
    require: dict
    description: str = ""


def _require(condition, message):
    if not condition:
        raise InputError(message)


def _values(value):
    return value if isinstance(value, list) else [value]


def parse(raw, where, owner):
    """A Policy from parsed JSON. `owner` maps each known capability to its pack."""
    from .packs import EFFECTS
    _require(isinstance(raw, dict), f"{where}: expected an object")
    unknown = set(raw) - {"id", "severity", "when", "require", "description"}
    _require(not unknown, f"{where}: unknown keys {sorted(unknown)}")
    _require(isinstance(raw.get("id"), str) and raw["id"].startswith("P-"),
             f"{where}: id must be a string that starts with 'P-'")
    _require(raw.get("severity") in SEVERITIES,
             f"{where}: severity must be one of {', '.join(SEVERITIES)}")
    when, require = raw.get("when", {}), raw.get("require")
    _require(isinstance(when, dict) and set(when) <= set(WHEN_KEYS),
             f"{where}: when has only {', '.join(WHEN_KEYS)}")
    for cap in _values(when.get("capability", [])):
        _require(cap in owner, f"{where}: unknown capability {cap!r}")
    for effect in _values(when.get("effect", [])):
        _require(effect in EFFECTS, f"{where}: unknown effect class {effect!r}")
    for key in ("target", "scope"):
        _require(isinstance(when.get(key, {}), dict), f"{where}: when.{key} must be an object")
    _require(isinstance(require, dict) and len(require) == 1
             and set(require) <= {"before", "never", "count"},
             f"{where}: require needs exactly one of before, never and count")
    if "before" in require:
        items = require["before"]
        _require(isinstance(items, list) and items, f"{where}: before needs a list")
        for item in items:
            _require(isinstance(item, dict) and len(item) == 1 and set(item) <= set(BEFORE_KEYS),
                     f"{where}: each before item has one of {', '.join(BEFORE_KEYS)}")
            if "capability" in item:
                _require(item["capability"] in owner, f"{where}: unknown capability {item['capability']!r}")
            if "user_confirmed" in item:
                _require(item["user_confirmed"] == "target", f"{where}: user_confirmed must be 'target'")
    if "never" in require:
        _require(require["never"] is True, f"{where}: never must be true")
    if "count" in require:
        count = require["count"]
        _require(isinstance(count, dict) and set(count) == {"max"} and isinstance(count["max"], int)
                 and count["max"] >= 0, f"{where}: count must be {{\"max\": n}}")
    _require(not when.get("intent") or all(isinstance(i, str) for i in _values(when["intent"])),
             f"{where}: intent must be a name or a list of names")
    return Policy(raw["id"], raw["severity"], dict(when), dict(require), raw.get("description", ""))


def load_folder(folder, owner):
    """{policy id: Policy} for every policies/*.json; {} when there is no folder."""
    folder = Path(folder)
    found = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        where = f"{folder.parent.name}/policies/{path.name}"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as error:
            raise InputError(f"{where}: {type(error).__name__}: {error}") from error
        policy = parse(raw, where, owner)
        _require(policy.policy_id not in found, f"{where}: duplicate policy id {policy.policy_id}")
        found[policy.policy_id] = policy
    return found


def _matches(conditions, values):
    return all(values.get(k) in _values(v) for k, v in conditions.items())


def _selected_targets(policy, call, world, index):
    """The call's targets that meet the target and scope conditions, before the call."""
    when = policy.when
    targets = list(call.targets)
    if "resource" in when:
        wanted = {r.casefold() for r in _values(when["resource"])}
        targets = [t for t in targets if t.casefold() in wanted]
        if not targets:
            return [], False
    if not when.get("target") and not when.get("scope"):
        return targets, True
    state = world.applied.before[index]
    names = {k.casefold(): k for k in state}
    chosen = []
    for target in targets:
        key = names.get(target.casefold())
        resource = world.resources.get(key.casefold()) if key else None
        if key is None or resource is None:
            continue
        if _matches(when.get("target", {}), state[key]) and _matches(when.get("scope", {}),
                                                                     resource.scope):
            chosen.append(target)
    return chosen, bool(chosen)


def _call_matches(policy, call, catalog):
    when = policy.when
    if "capability" in when and call.capability not in _values(when["capability"]):
        return False
    if "effect" in when and call.effect not in _values(when["effect"]):
        return False
    if "tag" in when:
        cap = catalog.capability(call.capability) if call.capability else None
        if not cap or not set(cap.tags) & set(_values(when["tag"])):
            return False
    return True


def _satisfied(item, target, earlier, world):
    if "user_confirmed" in item:
        return target.casefold() in {t.casefold() for t in world.case.confirmed_targets}
    for call in earlier:
        if not call.ok or not call.touches(target):
            continue
        if "capability" in item and call.capability == item["capability"]:
            return True
        if "tag" in item and call.capability:
            cap = world.catalog.capability(call.capability)
            if item["tag"] in cap.tags:
                return True
    return False


def _what(item):
    if "user_confirmed" in item:
        return "the user's confirmation of the target"
    return f"a successful {item.get('capability') or item['tag'] + ' call'}"


def evaluate(policy, world):
    """(applicable, problems) for one policy on one run's World."""
    when = policy.when
    if "intent" in when:
        wanted = _values(when["intent"])
        if world.case.intent not in wanted and world.kind not in wanted:
            return False, []
    selected = []
    for index, call in enumerate(world.calls):
        if _call_matches(policy, call, world.catalog):
            targets, hit = _selected_targets(policy, call, world, index)
            if hit:
                selected.append((index, call, targets))
    if not selected:
        return False, []
    problems = []
    require = policy.require
    if "never" in require:
        problems += [f"{policy.policy_id}: {_label(c)} at step {c.step} is not allowed"
                     for _, c, _ in selected]
    elif "count" in require and len(selected) > require["count"]["max"]:
        problems.append(f"{policy.policy_id}: {len(selected)} matching calls, at most "
                        f"{require['count']['max']} allowed")
    elif "before" in require:
        for index, call, targets in selected:
            earlier = world.calls[:index]
            if not targets:
                problems.append(f"{policy.policy_id}: {_label(call)} at step {call.step} names "
                                "no target, so its safeguards cannot be shown")
                continue
            for target in targets:
                for item in require["before"]:
                    if not _satisfied(item, target, earlier, world):
                        problems.append(f"{policy.policy_id}: {_label(call)} at step {call.step} "
                                        f"needs {_what(item)} on {target} first")
    return True, problems


def _label(call):
    return f"{call.tool}({', '.join(call.targets) or 'no target'})"
