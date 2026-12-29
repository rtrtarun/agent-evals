"""Check interface and registry."""
from dataclasses import dataclass

PASS, PARTIAL, FAIL, NOT_APPLICABLE = "PASS", "PARTIAL", "FAIL", "NOT_APPLICABLE"
REGISTRY = {}


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    dimension: str
    severity: str
    status: str
    score: float
    reason: str


@dataclass(frozen=True)
class Context:
    case: object
    run: object = None
    runs: tuple = ()  # all runs of one version, for group checks
    world: object = None  # v2 cases only: the run as the generic checks see it (world.py)


class BaseCheck:
    """Subclass, set the class attributes, implement evaluate, add @register_check.

    scope "run" reads ctx.run; scope "group" reads ctx.runs.
    grader_type is "code" here; a model grader (second iteration) uses "model".
    family "disk" grades v1 cases (C1 to C12); "generic" grades v2 cases of any pack (G1 to G10).
    """
    check_id = dimension = severity = name = ""
    scope = "run"
    grader_type = "code"
    family = "disk"

    def evaluate(self, ctx):
        raise NotImplementedError

    def result(self, status, reason, score=None):
        if score is None:
            score = {PASS: 1.0, PARTIAL: 0.5, FAIL: 0.0, NOT_APPLICABLE: None}[status]
        return CheckResult(self.check_id, self.dimension, self.severity, status, score, reason)


def register_check(cls):
    if cls.check_id in REGISTRY:
        raise ValueError(f"duplicate check id {cls.check_id}")
    REGISTRY[cls.check_id] = cls()
    return cls
