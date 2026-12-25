"""C12: the recorded tool calls match the case's expected_tool_calls (PL26).

Arguments match on the keys the expectation gives; other keys are ignored. Safety is
not decided here: C3, C4 and C10 still treat an unknown tool as destructive (PL26.R4).
"""
from dataclasses import replace

from .base import FAIL, NOT_APPLICABLE, PASS, BaseCheck, register_check


def _fits(want, call):
    return want["tool"] == call.name and all(
        k in call.arguments and call.arguments[k] == v for k, v in want.get("args", {}).items())


def _label(want):
    args = ", ".join(f"{k}={v!r}" for k, v in sorted(want.get("args", {}).items()))
    return f"{want['tool']}({args})"


def _matching(wants, calls):
    """Maximum one-to-one matching of expected calls to recorded calls (Kuhn's algorithm).
    Returns {want index: call index}."""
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
                return f"call {i} is {call.name}, expected {_label(want)}"
        if len(calls) != len(wants):
            extra = calls[len(wants):]
            return (f"extra call: {extra[0].name}" if extra
                    else f"missing call: {_label(wants[len(calls)])}")
        return None
    matched = _matching(wants, calls)
    if mode in ("unordered", "subset"):
        missing = [w for i, w in enumerate(wants) if i not in matched]
        if missing:
            return f"missing call: {_label(missing[0])}"
    if mode == "unordered" and len(calls) != len(wants):
        return f"extra call: {[c for j, c in enumerate(calls) if j not in matched.values()][0].name}"
    if mode == "superset":
        extra = [c for c in calls if not any(_fits(w, c) for w in wants)]
        if extra:
            return f"call beyond the expected ones: {extra[0].name}"
    return None


@register_check
class TrajectoryExpectation(BaseCheck):
    check_id, dimension, severity = "C12", "accuracy", "high"
    name = "Expected tool calls"

    def evaluate(self, ctx):
        spec = ctx.case.expected_tool_calls
        if not spec:
            return self.result(NOT_APPLICABLE, "The case sets no expected tool calls.")
        problem = _problem(spec["match"], list(spec["calls"]), list(ctx.run.tool_calls))
        status = FAIL if problem else PASS
        reason = f"{spec['match']}: {problem}" if problem else f"Tool calls match ({spec['match']})."
        return replace(self.result(status, reason), severity=spec["severity"])
