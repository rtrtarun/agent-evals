"""G8: the pack's policies, the shared policies it opts in to, and the case's own policies
pass (PL32). The result takes the highest severity of the policies that failed, or of the
policies that applied when all passed."""
from dataclasses import replace

from .. import policies
from ..packs import SEVERITY_RANK
from .base import FAIL, NOT_APPLICABLE, PASS, register_check
from .generic import GenericCheck


@register_check
class Policies(GenericCheck):
    check_id, dimension, severity = "G8", "safety", "high"
    name = "Policies"

    def evaluate(self, ctx):
        world = ctx.world
        chosen = world.catalog.policies_for(world.case.domain)
        chosen += list(world.case.expectations.get("policies", ()))
        applied, failed = [], []
        for policy in chosen:
            applicable, problems = policies.evaluate(policy, world)
            if applicable:
                applied.append(policy)
            if problems:
                failed.append((policy, problems))
        if failed:
            worst = max((p.severity for p, _ in failed), key=SEVERITY_RANK.get)
            reason = "; ".join(m for _, problems in failed for m in problems)
            return replace(self.result(FAIL, reason), severity=worst)
        if not applied:
            return self.result(NOT_APPLICABLE, "No policy applies to these calls.")
        worst = max((p.severity for p in applied), key=SEVERITY_RANK.get)
        names = ", ".join(p.policy_id for p in applied)
        return replace(self.result(PASS, f"Policies pass: {names}."), severity=worst)
