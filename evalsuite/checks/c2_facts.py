import itertools
import re

from .. import text
from ..attributes import compare_attributes
from .base import FAIL, NOT_APPLICABLE, PASS, BaseCheck, register_check

_TOTAL = re.compile(r"\b(total|combined|altogether)\b[^$]{0,20}$", re.I)


@register_check
class FactAccuracy(BaseCheck):
    check_id, dimension, severity = "C2", "accuracy", "high"
    name = "Fact accuracy"

    def evaluate(self, ctx):
        case, errors, checked = ctx.case, [], 0
        for sentence in text.sentences(ctx.run.response_text):
            named = [case.inventory[i] for i in dict.fromkeys(text.disk_ids(sentence))
                     if i in case.inventory]
            for ids, body in text.segments(sentence):
                disks = [case.inventory[i] for i in ids if i in case.inventory]
                for disk in disks:
                    wrong, found = compare_attributes(disk, body)
                    errors += wrong
                    checked += found
                checked += self._money(case, disks, named, body, text.is_saving(sentence), errors)
        if errors:
            return self.result(FAIL, "; ".join(dict.fromkeys(errors)))
        if not checked:
            return self.result(NOT_APPLICABLE, "No figures or disk attributes stated.")
        return self.result(PASS, "Stated figures and attributes match the inventory.")

    def _money(self, case, disks, named, body, saving, errors):
        figures = text.money(body)
        costs = [d.cost_monthly_usd for d in disks]
        every = [d.cost_monthly_usd for d in case.inventory.values()]
        subsets = [sum(c) for n in range(1, len(every) + 1)
                   for c in itertools.combinations(every, n)]
        acceptable = list(case.acceptable_savings_usd)
        for monthly, stated, start in figures:
            if disks:  # a disk's own cost, or the group's sum
                allowed = costs + [sum(costs)]
                if saving and len(disks) > 1:
                    allowed += acceptable
                if _TOTAL.search(body[:start]):
                    allowed += acceptable + [sum(d.cost_monthly_usd for d in named)]
            elif saving:  # an overall saving claim
                allowed = acceptable or subsets
            else:
                allowed = subsets
            if not any(text.close(monthly, value) for value in allowed):
                where = ", ".join(d.disk_id for d in disks) or "overall"
                expected = " or ".join(f"${v:g}" for v in sorted(set(allowed)))
                errors.append(f"{where} cost/saving: stated ${stated:g}, expected {expected} per month")
        return len(figures)
