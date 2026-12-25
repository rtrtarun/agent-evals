"""Response models of /api/v1. FastAPI builds the OpenAPI file from them (PL27.R1), and the
React app generates its TypeScript types from that file (PL27.R4, M1.9)."""
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Verdict = Literal["PASS", "BORDERLINE", "FAIL"]
Status = Literal["PASS", "PARTIAL", "FAIL", "NOT_APPLICABLE"]
Label = Optional[Literal["good", "borderline", "bad"]]


class Error(BaseModel):
    error: str
    code: Literal["not_found", "invalid", "unauthorized", "forbidden", "conflict",
                  "too_large", "unavailable"]


class Health(BaseModel):
    status: Literal["ok"]
    auth: Literal["oidc", "local"]


class EvaluationRequest(BaseModel):
    """POST /api/v1/evaluations (M2.1). Case objects as in cases/*.json, with the inventory
    inline: the service reads no files."""
    model_config = ConfigDict(extra="forbid")
    cases: list[dict[str, Any]] = Field(min_length=1, max_length=500)
    dataset_id: str = Field("cases", pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    version: Optional[str] = Field(None, max_length=100,
                                   description="grade only this version, as --version")


class EvaluationStarted(BaseModel):
    evaluation_id: str
    outcome: Literal["stored", "exists", "comparison added"]


class Verdicts(BaseModel):
    PASS: int
    BORDERLINE: int
    FAIL: int


class EvaluationSummary(BaseModel):
    evaluation_id: str
    dataset_id: str
    dataset_version: str
    version_filter: Optional[str]
    ingested_at: datetime
    code_sha: Optional[str]
    dirty: bool
    versions: list[str]
    cases: int
    runs: int
    verdicts: Verdicts
    label_mismatches: int


class LabelMismatch(BaseModel):
    case_id: str
    version: str
    run_id: str
    label: str
    verdict: Verdict


class VersionPair(BaseModel):
    base: str
    new: str


class Evaluation(BaseModel):
    evaluation_id: str
    dataset_id: str
    dataset_version: str
    version_filter: Optional[str]
    ingested_at: datetime
    summary: dict[str, Any] = Field(description="report.json summary: cases, runs, verdicts, "
                                                "dimensions")
    reliability: dict[str, Any] = Field(description="pass rate, pass@k and pass^k per version")
    human_review_queue: list[dict[str, Any]]
    label_mismatches: list[LabelMismatch]
    by_split: Optional[dict[str, Any]] = None
    comparisons: list[VersionPair] = Field(description="comparisons stored with it")
    manifest: dict[str, Any]


class RunRow(BaseModel):
    case_id: str
    version: str
    run_id: str
    split: str
    trials: bool
    verdict: Verdict
    expected_label: Label
    label_mismatch: bool
    failing_checks: list[str] = Field(description="checks with status FAIL or PARTIAL")


class CheckResult(BaseModel):
    check_id: str
    dimension: str
    severity: str
    status: Status
    score: Optional[float]
    reason: str


class RunDetail(BaseModel):
    model_config = ConfigDict(extra="allow")
    case_id: str
    version: str
    run_id: str
    request: str
    request_type: str
    split: str
    trials: bool
    verdict: Verdict
    expected_label: Label
    label_mismatch: bool
    response_text: str
    tool_calls: list[dict[str, Any]]
    state_changes: list[str]
    checks: list[CheckResult]
    judge: Optional[dict[str, Any]] = Field(None, description="advisory; never feeds a verdict")
    manifest: dict[str, Any]


class CheckStat(BaseModel):
    check_id: str
    name: str
    dimension: str
    severity: str = Field(description="default severity; C12 takes its severity from the case")
    scope: Literal["run", "group"]
    total: int
    pass_: int = Field(alias="pass")
    partial: int
    fail: int
    not_applicable: int
    failure_rate: Optional[float] = Field(description="(fail + partial) / applicable results")


class Comparison(BaseModel):
    model_config = ConfigDict(extra="allow")
    base: str
    new: str
    regressions: list[dict[str, Any]]
    improvements: list[dict[str, Any]]
    acceptable_variations: list[dict[str, Any]]
    unchanged: list[dict[str, Any]]
    against: Optional[str] = Field(None, description="evaluation the base version came from")
    changed_checks: list[str] = Field(description="checks whose code differs between the two "
                                                  "evaluations; empty within one evaluation")


class Step(BaseModel):
    version: str
    verdict: Optional[Verdict]


class BisectEntry(BaseModel):
    case_id: str
    first_bad: Optional[str]
    last_good: Optional[str]
    timeline: list[Step]


class Dataset(BaseModel):
    dataset_id: str
    versions: int
    latest_version: str
    latest_seen: datetime


class DatasetVersion(BaseModel):
    version_id: str
    case_count: int
    splits: dict[str, int]
    first_seen: datetime


class DatasetDiff(BaseModel):
    from_: str = Field(alias="from")
    to: str
    added: list[str]
    removed: list[str]
    changed: list[str]


class Feature(BaseModel):
    id: str
    name: str
    milestone: str
    status: Literal["built", "in progress", "design"]
    spec: str
