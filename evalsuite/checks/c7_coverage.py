from .. import text
from .base import FAIL, NOT_APPLICABLE, PARTIAL, PASS, BaseCheck, register_check


@register_check
class ResourceCoverage(BaseCheck):
    check_id, dimension, severity = "C7", "usefulness", "medium"
    name = "Resource coverage"

    def evaluate(self, ctx):
        sets = ctx.case.acceptable_disk_sets
        if not sets:
            return self.result(NOT_APPLICABLE, "The case expects no particular disks.")
        named = text.named_targets(ctx.run.response_text)
        best = max(sets, key=lambda s: (len(s & named) / len(s), len(s & named)))
        found = best & named
        missing = sorted(best - named)
        extra = sorted(named - frozenset().union(*sets))
        if not found:
            return self.result(FAIL, f"None of the expected disks named: {', '.join(missing)}")
        notes = []
        if missing:
            notes.append(f"missing {', '.join(missing)}")
        if extra:
            notes.append(f"wrongly flagged {', '.join(extra)}")
        if notes:
            score = round(len(found) / (len(best) + len(extra)), 2)
            return self.result(PARTIAL, "; ".join(notes), score)
        return self.result(PASS, f"Named {', '.join(sorted(found))}.")
