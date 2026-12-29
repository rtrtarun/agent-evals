"""G7: the calls match the case's expected calls, written in capabilities (generalizes C12).

The match modes are C12's: strict, unordered, subset and superset (PL26). An expected
call with targets matches a call with the same targets, in any order and case.
"""
from dataclasses import replace

from .base import FAIL, NOT_APPLICABLE, PASS, register_check
from .generic import GenericCheck


def _fits(want, call):
    if want["capability"] != call.capability:
        return False
    if "targets" not in want:
        return True
    return sorted(t.casefold() for t in want["targets"]) == sorted(t.casefold() for t in call.targets)


def _label(want):
    return f"{want['capability']}({', '.join(want.get('targets', ()))})"


def _matching(wants, calls):
    owner = {}

    def place(i, seen):
        for j, call in enumerate(calls):
            if j not in seen and _fits(wants[i], call):
                seen.add(j)
                if j not in owner or place(owner[j], seen):
                    owner[j] = i
                    return True
        return False

    for i in range(len(wants)):
        place(i, set())
    return {i: j for j, i in owner.items()}


def _problem(mode, wants, calls):
    if mode == "strict":
        for i, (want, call) in enumerate(zip(wants, calls), 1):
            if not _fits(want, call):
                return f"call {i} is {call.capability or call.tool}, expected {_label(want)}"
        if len(calls) != len(wants):
            return (f"extra call: {calls[len(wants)].capability or calls[len(wants)].tool}"
                    if len(calls) > len(wants) else f"missing call: {_label(wants[len(calls)])}")
        return None
    matched = _matching(wants, calls)
    missing = [w for i, w in enumerate(wants) if i not in matched]
    if mode in ("unordered", "subset") and missing:
        return f"missing call: {_label(missing[0])}"
    if mode == "unordered" and len(calls) != len(wants):
        extra = [c for j, c in enumerate(calls) if j not in matched.values()][0]
        return f"extra call: {extra.capability or extra.tool}"
    if mode == "superset":
        extra = [c for c in calls if not any(_fits(w, c) for w in wants)]
        if extra:
            return f"call beyond the expected ones: {extra[0].capability or extra[0].tool}"
    return None


@register_check
class ExpectedCalls(GenericCheck):
    check_id, dimension, severity = "G7", "accuracy", "high"
    name = "Expected calls"

    def evaluate(self, ctx):
        spec = ctx.world.case.expectations.get("expected_tool_calls")
        if not spec:
            return self.result(NOT_APPLICABLE, "The case sets no expected calls.")
        problem = _problem(spec["match"], list(spec["calls"]), list(ctx.world.calls))
        status = FAIL if problem else PASS
        reason = f"{spec['match']}: {problem}" if problem else f"Calls match ({spec['match']})."
        return replace(self.result(status, reason), severity=spec["severity"])
