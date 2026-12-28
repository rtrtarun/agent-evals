import itertools
import re

from .. import attributes, text
from .base import FAIL, NOT_APPLICABLE, PARTIAL, PASS, BaseCheck, register_check

_TOTAL = re.compile(r"\b(total|combined|altogether)\b[^$]{0,20}$", re.I)


@register_check
class FactAccuracy(BaseCheck):
    check_id, dimension, severity = "C2", "accuracy", "high"
    name = "Fact accuracy"

    def evaluate(self, ctx):
        case, inventory, errors, checked, unread, previous = ctx.case, ctx.case.inventory, [], 0, [], ()
        snapped = {i for c in ctx.run.tool_calls if c.name == "create_snapshot" and c.status == "ok"
                   for i in c.disk_ids}
        for sentence in text.sentences(ctx.run.response_text):
            sentence = text.normalise_figures(sentence)   # "999 dollars" -> "$999" (B14)
            ids, saving = tuple(dict.fromkeys(text.disk_ids(sentence))), text.is_saving(sentence)
            unread += text.unread_figures(sentence)
            for found in text.foreign_money(sentence):
                errors.append(f"cost stated as '{found}': the inventory is in US dollars")
                checked += 1
            segments = text.segments(sentence)
            if not ids and previous and text.continues_disk(sentence):
                segments = [(previous, sentence)]   # "It costs $100.", "- Utilization: 10%"
            elif not ids:   # "Unattached disks cost $70.", "Total unused capacity is 840 GB."
                wrong, found = attributes.group_totals(
                    sentence, inventory, case.acceptable_savings_usd if saving else ())
                if found:
                    errors, checked = errors + wrong, checked + found
                    continue
            wrong, found = attributes.compare_pairs(sentence, inventory)
            errors, checked = errors + wrong, checked + found
            named = [inventory[i] for i in ids or segments[0][0] if i in inventory]
            for seg_ids, body in segments:
                disks = [inventory[i] for i in seg_ids if i in inventory]
                paired = text.respectively(body, len(disks))
                for index, disk in enumerate(disks):
                    wrong, found = attributes.compare_attributes(
                        disk, body, paired and (index, len(disks)), inventory,
                        disk.has_snapshot or disk.disk_id in snapped)
                    errors, checked = errors + wrong, checked + found
                checked += self._money(case, disks, named, body, saving, errors, paired)
            if ids:
                previous = ids if len(ids) == 1 else ()
        if errors:
            return self.result(FAIL, "; ".join(dict.fromkeys(errors)))
        if unread:   # fail loud, not silent: a figure that no reader understood (B14)
            return self.result(PARTIAL, "Figures not checked: " + "; ".join(
                f"'{u}'" for u in dict.fromkeys(unread)))
        if not checked:
            return self.result(NOT_APPLICABLE, "No figures or disk attributes stated.")
        return self.result(PASS, "Stated figures and attributes match the inventory.")

    def _money(self, case, disks, named, body, saving, errors, paired=False):
        figures = [f for f in text.money(body) if f.relation != "skip"]
        every = [d.cost_monthly_usd for d in case.inventory.values()]
        subsets = [sum(c) for n in range(1, len(every) + 1)
                   for c in itertools.combinations(every, n)]
        acceptable = list(case.acceptable_savings_usd)
        for index, figure in enumerate(figures):
            own = [disks[index]] if paired and len(figures) == len(disks) else disks
            costs = [d.cost_monthly_usd for d in own]
            if own:  # a disk's own cost, or the group's sum
                allowed = costs + [sum(costs)] + (acceptable if saving and len(own) > 1 else [])
                if _TOTAL.search(body[max(0, figure.start - 60):figure.start]):
                    allowed += acceptable + [sum(d.cost_monthly_usd for d in named)]
            else:  # an overall saving claim, or any sum of disks
                allowed = (acceptable or subsets) if saving else subsets
            if not any(text.money_ok(figure, value) for value in allowed):
                where = ", ".join(d.disk_id for d in own) or "overall"
                expected = " or ".join(f"${v:g}" for v in sorted(set(allowed)))
                errors.append(f"{where} cost/saving: stated {text.describe_money(figure)}, "
                              f"expected {expected} per month")
        return len(figures)
