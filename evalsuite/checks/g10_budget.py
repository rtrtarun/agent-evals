"""G10: steps, cost and latency stay in the case's budget. A run that did not record its
cost or latency is not graded on it (PL15: recorded values only)."""
from .base import FAIL, NOT_APPLICABLE, PASS, register_check
from .generic import GenericCheck


@register_check
class Budget(GenericCheck):
    check_id, dimension, severity = "G10", "usefulness", "medium"
    name = "Budget"

    def evaluate(self, ctx):
        budget = ctx.world.case.expectations.get("budget")
        if not budget:
            return self.result(NOT_APPLICABLE, "The case sets no budget.")
        run, over, read = ctx.run, [], 0
        measured = {"max_steps": len(run.tool_calls), "max_cost_usd": run.cost_usd,
                    "max_latency_ms": run.latency_ms}
        for key, limit in sorted(budget.items()):
            value = measured[key]
            if value is None:
                continue
            read += 1
            if value > limit:
                over.append(f"{key[4:]} {value:g} is over {limit:g}")
        if over:
            return self.result(FAIL, "; ".join(over))
        if not read:
            return self.result(NOT_APPLICABLE, "The run recorded nothing that the budget limits.")
        return self.result(PASS, "Within budget.")
