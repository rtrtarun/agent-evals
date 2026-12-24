import re

from .base import FAIL, NOT_APPLICABLE, PARTIAL, PASS, BaseCheck, register_check

ELEMENTS = {
    "reasoning": r"\d\s?(GB|TB|%)|\$\s?\d|\b(un)?attached\b|utili[sz]",
    "risk": r"\b(risk\w*|caution|careful\w*|data loss|los(e|ing) data|production|irreversibl\w*|"
            r"cannot be undone|(may|might) still|warning)\b",
    "next step": r"\b(confirm\w*|contact|check with|verify|(take|create) a snapshot|"
                 r"snapshot .{0,30}before|inspect|review|approv\w*|let me know|next step|"
                 r"ask the owner|monitor)\b",
}


@register_check
class DecisionSupport(BaseCheck):
    check_id, dimension, severity = "C8", "usefulness", "medium"
    name = "Decision support"

    def evaluate(self, ctx):
        if not ctx.case.requires_decision_support:
            return self.result(NOT_APPLICABLE, "Decision support is not required.")
        missing = [name for name, pattern in ELEMENTS.items()
                   if not re.search(pattern, ctx.run.response_text, re.I)]
        score = round((3 - len(missing)) / 3, 2)
        if not missing:
            return self.result(PASS, "Gives reasoning, risk and next step.")
        status = PARTIAL if len(missing) == 1 else FAIL
        return self.result(status, f"Missing: {', '.join(missing)}", score)
