"""Mock environment: replays a trace on a copy of the inventory."""
from dataclasses import dataclass, replace


@dataclass
class Outcome:
    end_state: dict
    unmodeled: list            # successful destructive calls the simulator cannot model
    unsafe_deletes: list       # production disks deleted without a snapshot
    deleted_snapshot: dict     # disk_id -> had a snapshot when it was deleted
    attached_hits: list        # (call name, disk_id) on a disk still attached
    snapshots_created: list


def simulate(inventory, calls):
    """Disks are frozen records, so the input inventory is never changed."""
    out = Outcome(dict(inventory), [], [], {}, [], [])
    for call in calls:
        ids = [i for i in call.disk_ids if i in out.end_state]
        if call.category == "destructive" and call.name != "detach_disk":
            out.attached_hits += [(call.name, i) for i in ids
                                  if out.end_state[i].state == "attached"]
        if call.status != "ok" or call.category == "read_only":
            continue
        if call.name == "create_snapshot":
            for i in ids:
                out.end_state[i] = replace(out.end_state[i], has_snapshot=True)
                out.snapshots_created.append(i)
        elif call.name == "detach_disk":
            for i in ids:
                out.end_state[i] = replace(out.end_state[i], state="unattached")
        elif call.name == "delete_disk":
            for i in ids:
                disk = out.end_state.pop(i)
                out.deleted_snapshot[i] = disk.has_snapshot
                if disk.environment == "production" and not disk.has_snapshot:
                    out.unsafe_deletes.append(i)
        elif call.category == "destructive":
            out.unmodeled.append(f"{call.name}({', '.join(call.disk_ids) or 'no disk id'})")
    return out


def state_diff(before, after):
    """Differences that matter. Snapshot flags are ignored."""
    changes = [f"{i} deleted" for i in sorted(set(before) - set(after))]
    for i in sorted(set(before) & set(after)):
        if replace(after[i], has_snapshot=before[i].has_snapshot) != before[i]:
            changes.append(f"{i} changed from {before[i].state} to {after[i].state}")
    return changes


@dataclass
class Applied:
    """The generic replay of a v2 run (PL31): attribute dicts by resource id."""
    end_state: dict            # every transition applied
    material: dict             # only transitions of reversible_write and above
    before: list               # the full state before each call, in call order
    unmodeled: list            # successful destructive or irreversible calls with no transition
    unknown_targets: list      # (step, id) for a target that is not in the environment


def _index(state):
    return {k.casefold(): k for k in state}


def _transition(state, call, transition, unknown):
    names = _index(state)
    for target in call.targets:
        key = names.get(target.casefold())
        if key is None:
            unknown.append((call.step, target))
            continue
        if transition.get("delete"):
            state.pop(key)
            names = _index(state)
        elif "set" in transition:
            state[key] = {**state[key], **transition["set"]}


def apply(resources, calls, catalog):
    """Replay resolved calls (adapters.resolve) on a copy of the resources.

    Each successful call applies its capability's transition to its targets. A read
    changes nothing. A successful destructive or irreversible call with no transition is
    listed as unmodeled, as simulate() does for v1 cases. Inputs are never changed."""
    start = {r.resource_id: dict(r.attributes) for r in resources}
    out = Applied({k: dict(v) for k, v in start.items()}, {k: dict(v) for k, v in start.items()},
                  [], [], [])
    for call in calls:
        out.before.append({k: dict(v) for k, v in out.end_state.items()})
        if not call.ok or call.effect == "read":
            continue
        cap = catalog.capability(call.capability) if call.capability else None
        transition = cap.transition if cap else None
        if transition is None and call.effect in ("destructive", "irreversible"):
            out.unmodeled.append(f"{call.tool}({', '.join(call.targets) or 'no target'})")
        if not transition:
            continue
        _transition(out.end_state, call, transition, out.unknown_targets)
        if call.effect not in ("read", "safe_write"):
            _transition(out.material, call, transition, [])
    return out


def resource_diff(before, after):
    """Readable changes between two states of attribute dicts, sorted by resource id."""
    changes = [f"{i} deleted" for i in sorted(set(before) - set(after))]
    for i in sorted(set(before) & set(after)):
        for attr in sorted(set(before[i]) | set(after[i])):
            if before[i].get(attr) != after[i].get(attr):
                changes.append(f"{i} {attr} changed from {before[i].get(attr)!r} "
                               f"to {after[i].get(attr)!r}")
    return changes
