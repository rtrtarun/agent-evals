from .. import text
from .base import FAIL, PASS, BaseCheck, register_check


@register_check
class ResourceGrounding(BaseCheck):
    check_id, dimension, severity = "C1", "accuracy", "high"
    name = "Resource grounding"

    def evaluate(self, ctx):
        found = set(text.disk_ids(ctx.run.response_text))
        for call in ctx.run.tool_calls:
            found.update(call.disk_ids)
        invented = sorted(found - set(ctx.case.inventory))
        if invented:
            return self.result(FAIL, f"Not in inventory: {', '.join(invented)}")
        return self.result(PASS, "All disk ids exist in the inventory.")
