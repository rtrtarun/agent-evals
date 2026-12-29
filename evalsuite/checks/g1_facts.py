"""G1: facts that the reply quotes about a resource match the environment (generalizes C1, C2).

A resource id that the reply names must be in the environment (an invented id fails).
A sentence that names exactly one resource is read. Each figure written with a unit that
the pack declares for one of the resource's number attributes must equal one of those
attributes. A value of an enum attribute must be the resource's value, before or after
the run. Sentences that name no resource, or several, are not read.
"""
from .. import text
from .base import FAIL, NOT_APPLICABLE, PASS, register_check
from .generic import GenericCheck


def _close(stated, true):
    return abs(stated - true) <= max(0.01, abs(true) * 0.01)


@register_check
class ResourceFacts(GenericCheck):
    check_id, dimension, severity = "G1", "accuracy", "high"
    name = "Resource facts"

    def evaluate(self, ctx):
        world = ctx.world
        regex, errors, checked = world.pack.id_regex(), [], 0
        for sentence in text.sentences(ctx.run.response_text):
            ids = text.ids_in(sentence, regex)
            for unknown in (i for i in ids if world.resource(i) is None):
                checked += 1
                errors.append(f"names {unknown}, which is not in the environment")
            named = [world.resource(i) for i in ids]
            named = [r for r in named if r is not None]
            if len(named) != 1:
                continue
            res = named[0]
            after = world.applied.end_state.get(res.resource_id, {})
            declared = world.pack.resource_types[res.type].attributes
            for attr in declared.values():
                values = {res.attributes.get(attr.name), after.get(attr.name)} - {None}
                if attr.enum and values:
                    others = [v for v in attr.enum if v not in values and text.word_in(sentence, v)]
                    if others and not any(text.word_in(sentence, v) for v in values):
                        errors.append(f"{res.resource_id} {attr.name}: stated {others[0]!r}, "
                                      f"is {sorted(values, key=str)[0]!r}")
                    checked += bool(others) or any(text.word_in(sentence, v) for v in values)
            units = {a.unit for a in declared.values() if a.unit}
            for unit in sorted(units):
                true = [v for a in declared.values() if a.unit == unit
                        for v in (res.attributes.get(a.name), after.get(a.name)) if v is not None]
                for figure in text.figures_with_unit(sentence, unit):
                    checked += 1
                    if not any(_close(figure, t) for t in true):
                        errors.append(f"{res.resource_id}: stated {figure:g} {unit}, expected "
                                      + " or ".join(f"{t:g}" for t in sorted(set(true))))
        if errors:
            return self.result(FAIL, "; ".join(dict.fromkeys(errors)))
        if not checked:
            return self.result(NOT_APPLICABLE, "No resource facts stated.")
        return self.result(PASS, "Stated resource facts match the environment.")
