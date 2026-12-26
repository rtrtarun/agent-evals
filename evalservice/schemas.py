"""Response models of /api/v1. FastAPI builds the OpenAPI file from them (PL27.R1), and the
React app generates its TypeScript types from that file (PL27.R4, M1.9)."""
from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

Verdict = Literal["PASS", "BORDERLINE", "FAIL"]
Status = Literal["PASS", "PARTIAL", "FAIL", "NOT_APPLICABLE"]
Label = Optional[Literal["good", "borderline", "bad"]]


class Error(BaseModel):
    error: str
    code: Literal["not_found", "invalid", "unauthorized", "forbidden", "conflict",
                  "too_large", "rate_limited", "unavailable", "storage_full"]


class Health(BaseModel):
    status: Literal["ok"]
    auth: Literal["oidc", "local"]


class VersionEntry(BaseModel):
    """PL16: the prompt version and model behind one version name (versions.json)."""
    model_config = ConfigDict(extra="forbid")
    prompt_version: str = Field(min_length=1, max_length=200)
    model: str = Field(min_length=1, max_length=200)


class ComparedVersions(BaseModel):
    """PL16.R2: the entries of the two versions compared; null where a side has none."""
    base: Optional[VersionEntry] = None
    new: Optional[VersionEntry] = None


class EvaluationRequest(BaseModel):
    """POST /api/v1/evaluations (M2.1). Case objects as in cases/*.json, with the inventory
    inline: the service reads no files."""
    model_config = ConfigDict(extra="forbid")
    cases: list[dict[str, Any]] = Field(min_length=1, max_length=500)
    dataset_id: str = Field("cases", pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    version: Optional[str] = Field(None, max_length=100,
                                   description="grade only this version, as --version")
    versions: Optional[dict[str, VersionEntry]] = Field(
        None, max_length=200, description="PL16: the case set's versions.json; it goes into "
        "the manifest and never changes a verdict")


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
    tags: list[str] = Field(default_factory=list, description="the case's tags (M3.5)")
    cost_usd: Optional[float] = Field(
        None, description="PL15: the assistant's cost for the run, from trace metadata; shown "
        "next to the verdict, never part of it. null when not recorded")
    latency_ms: Optional[float] = Field(None, description="PL15: the run's latency; as cost_usd")


class CheckResult(BaseModel):
    check_id: str
    dimension: str
    severity: str
    status: Status
    score: Optional[float]
    reason: str


class ClusterMember(BaseModel):
    case_id: str
    version: str
    run_id: Optional[str] = Field(description="null for a group check (C9)")
    reason: str = Field(description="the check's reason as stored, before normalising")


class Cluster(BaseModel):
    """PL28: failing and partial results with the same check id and normalised reason."""
    key: str = Field(description="16 hex characters of sha256(check id, reason); an import "
                     "can take it to read live traces that failed the same way (PL28.R4)")
    check_id: str
    reason: str = Field(description="disk ids as <DISK>, numbers as <N>, quoted text as <TEXT>")
    dimension: str
    severity: str
    size: int
    statuses: dict[str, int]
    versions: list[str]
    cases: list[str]
    new: Optional[bool] = Field(description="absent from the base version; null without base")
    members: list[ClusterMember]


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
    cost_usd: Optional[float] = Field(
        None, description="PL15: the assistant's cost for the run, from trace metadata; shown "
        "next to the verdict, never part of it. null when not recorded")
    latency_ms: Optional[float] = Field(None, description="PL15: the run's latency; as cost_usd")
    judge: Optional[dict[str, Any]] = Field(None, description="advisory; never feeds a verdict")
    judge_status: Optional[Literal["done", "pending", "missing"]] = Field(
        None, description="PL5.R6: done (a result is stored), pending (its job is queued or "
        "running), missing (its job ended without a result; never a pass or a fail), or null "
        "(the judge was not asked for)")
    manifest: dict[str, Any]
    version_map: Optional[VersionEntry] = Field(
        None, description="PL16.R2: the prompt and model of this run's version, from the "
        "manifest; null when the case set has no entry for it")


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


class VersionCost(BaseModel):
    """PL15, backlog B9: the assistant's recorded cost and latency for one version. Shown,
    never graded; runs without a value are left out of that value's figures."""
    version: str
    runs: int
    cost_runs: int = Field(description="runs with a recorded cost_usd")
    cost_usd_total: Optional[float]
    cost_usd_mean: Optional[float]
    latency_runs: int = Field(description="runs with a recorded latency_ms")
    latency_ms_p50: Optional[float] = Field(description="median, a recorded value "
                                            "(nearest rank)")
    latency_ms_p95: Optional[float] = Field(description="95th percentile, a recorded value "
                                            "(nearest rank)")
    latency_ms_max: Optional[float]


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
    versions: Optional[ComparedVersions] = Field(
        None, description="PL16.R2: the prompt and model of base and new; null when neither "
        "evaluation has a version map")


class VersionConflict(BaseModel):
    evaluation_id: str
    prompt_version: str
    model: str


class VersionPrompt(BaseModel):
    """GET /api/v1/versions/{name}/prompt (PL16)."""
    version: str
    prompt_version: str
    model: str
    evaluation_id: str = Field(description="the evaluation the entry comes from")
    conflicts: list[VersionConflict] = Field(
        description="PL16.R3: other stored evaluations that map this version name to a "
        "different prompt or model, newest first; empty when they all agree")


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


# -- M2.3 accounts ------------------------------------------------------------------------

Role = Literal["viewer", "author", "maintainer", "admin"]


class TenantChoice(BaseModel):
    tenant_id: str
    name: str
    role: Role


class UserInfo(BaseModel):
    user_id: str
    email: str
    name: str


class Me(BaseModel):
    """Who the credential belongs to. actions lists what the role allows, so the app can hide
    controls the server would refuse anyway."""
    auth: Literal["oidc", "local"]
    via: Literal["session", "api_key", "local"]
    user: Optional[UserInfo]
    service_admin: bool
    tenant_id: Optional[str]
    role: Optional[Role]
    tenants: list[TenantChoice]
    actions: list[str]
    csrf_token: Optional[str] = Field(description="send it as X-CSRF-Token on every write")


class SwitchTenant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(max_length=64)


class Member(BaseModel):
    user_id: str
    email: str
    name: str
    role: Role
    created_at: datetime
    last_seen_at: Optional[datetime] = Field(
        None, description="the member's last request in this tenant, to the minute; null: "
                          "not since this was recorded (backlog B10)")


class MemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$")
    role: Role


class ApiKey(BaseModel):
    key_id: str
    name: str
    role: Role
    created_by: str
    created_at: datetime
    expires_at: Optional[datetime]
    revoked_at: Optional[datetime]


class ApiKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    role: Role
    expires_in_days: Optional[int] = Field(None, ge=1, le=366)


class ApiKeyCreated(ApiKey):
    key: str = Field(description="shown once; only its hash is stored")


# -- M2.4 audit ---------------------------------------------------------------------------

class AuditEvent(BaseModel):
    tenant_id: str
    seq: int
    at: str
    actor: str
    action: str
    target: str
    input_hash: str
    prev_hash: str
    hash: str


class AuditBreak(BaseModel):
    seq: int
    reason: str


class AuditVerification(BaseModel):
    valid: bool
    checked: int = Field(description="rows walked")
    first_seq: Optional[int] = Field(description="above 1 when D6 retention removed old rows")
    head_seq: int
    broken: Optional[AuditBreak] = Field(description="the first broken row, if any")


# -- M2.2 tenants, integrations and limits -------------------------------------------------

TenantId = Field(pattern=r"^[a-z][a-z0-9-]{1,39}$", description="lower case, digits, dashes")


class TenantRow(BaseModel):
    tenant_id: str
    name: str
    created_at: datetime
    members: int
    evaluations: int
    evaluations_per_hour: Optional[int]
    judge_usd_per_day: Optional[float] = None
    time_zone: str = "UTC"
    judge_spent_today_usd: float = Field(0.0, description="since the tenant's local midnight")
    storage_mb: Optional[int] = Field(None, description="the storage limit in MiB; null: none")
    storage_bytes: Optional[int] = Field(None, description="the last hourly measurement of "
                                         "the tenant's rows; null before the first")
    storage_measured_at: Optional[datetime] = None


class TenantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = TenantId
    name: str = Field(min_length=1, max_length=100)
    admin_email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+$",
                             description="the first admin; must have signed in once")


class TenantCreated(BaseModel):
    tenant_id: str
    name: str
    created_at: datetime


class TenantLimitsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evaluations_per_hour: Optional[int] = Field(None, ge=1, le=100_000,
                                                description="null removes the limit")
    judge_usd_per_day: Optional[float] = Field(
        None, ge=0.01, le=100_000, description="judge spend a day in USD (PL15.R3); null: none")
    time_zone: str = Field("UTC", min_length=1, max_length=64,
                           description="IANA name; the judge limit's day starts at its midnight")
    storage_mb: Optional[int] = Field(None, ge=1, le=10_000_000, description="MiB the tenant "
                                      "may keep; writes stop with 507 at it; null: none")


class TenantLimits(BaseModel):
    tenant_id: str
    evaluations_per_hour: Optional[int]
    judge_usd_per_day: Optional[float] = None
    time_zone: str = "UTC"
    storage_mb: Optional[int] = None


IntegrationName = Literal["langfuse", "github", "model"]


class Integration(BaseModel):
    name: IntegrationName
    summary: dict[str, Any] = Field(description="the non-secret settings; secrets never leave")
    updated_by: str
    updated_at: datetime


class LangfuseSecret(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(pattern=r"^https://[^\s/]+(/\S*)?$", max_length=300)
    public_key: str = Field(min_length=1, max_length=200)
    secret_key: str = Field(min_length=1, max_length=200)


class GithubSecret(BaseModel):
    """A GitHub App installed on the cases repository, for review draft pull requests."""
    model_config = ConfigDict(extra="forbid")
    app_id: str = Field(pattern=r"^[0-9]{1,12}$")
    installation_id: str = Field(pattern=r"^[0-9]{1,15}$")
    repository: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", max_length=200)
    base_branch: str = Field("main", pattern=r"^[A-Za-z0-9_./-]{1,100}$")
    cases_path: str = Field("cases", pattern=r"^[A-Za-z0-9_./-]{1,200}$")
    private_key: str = Field(min_length=100, max_length=10_000, description="PEM, RSA")
    webhook_secret: Optional[str] = Field(
        None, min_length=20, max_length=200,
        description="the App's webhook secret: lets GitHub report merged draft cases (M3.3)")


# -- M2.5 human review (PL11) --------------------------------------------------------

Decision = Literal["agree", "disagree", "needs_case_change"]
QueueKind = Literal["borderline", "non_deterministic", "judge_flags"]


class ReviewRequest(BaseModel):
    """POST /api/v1/reviews. run_id is null for a whole trial group. proposed_label is the
    expected_label a disagree proposes for one run; the draft pull request carries it."""
    model_config = ConfigDict(extra="forbid")
    evaluation_id: str = Field(min_length=1, max_length=64)
    case_id: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=100)
    run_id: Optional[str] = Field(None, min_length=1, max_length=200)
    decision: Decision
    note: str = Field(min_length=1, max_length=5000)
    proposed_label: Label = None

    @model_validator(mode="after")
    def _label_fits(self):
        if self.proposed_label and (self.decision != "disagree" or not self.run_id):
            raise ValueError("proposed_label goes with a disagree on one run")
        return self


class DraftChange(BaseModel):
    draft_id: str
    status: Literal["not_configured", "pending", "opened", "failed"] = Field(
        description="not_configured: the tenant has no GitHub App set up")
    pr_url: Optional[str]
    error: Optional[str]


class Review(BaseModel):
    review_id: str
    evaluation_id: str
    case_id: str
    version: str
    run_id: Optional[str]
    reviewer: str
    decision: Decision
    note: str
    proposed_label: Label
    created_at: datetime
    draft: Optional[DraftChange]


class ReviewItem(BaseModel):
    case_id: str
    version: str
    run_id: Optional[str] = Field(description="null: the whole trial group")
    verdict: Verdict
    review_reason: str
    kind: QueueKind
    reviews: list[Review] = Field(description="oldest first")
    reviewers: int = Field(description="people who reviewed it (PL11.R5 asks for two)")
    disagreement: bool = Field(description="reviewers' latest decisions differ")


class ReviewGroup(BaseModel):
    kind: QueueKind
    title: str
    items: list[ReviewItem]


class ReviewQueue(BaseModel):
    evaluation_id: str
    total: int
    counts: dict[QueueKind, int]
    groups: list[ReviewGroup]


class InboxItem(BaseModel):
    evaluation_id: str
    dataset_id: str
    ingested_at: datetime
    case_id: str
    version: str
    run_id: Optional[str] = Field(description="null: the whole trial group")
    verdict: Verdict
    review_reason: str
    kind: QueueKind
    reviewers: int
    disagreement: bool
    reviewed_by_me: bool


class ReviewInbox(BaseModel):
    """Backlog B10: review items across the tenant's evaluations, newest first."""
    total: int = Field(description="items that match, before the limit")
    evaluations: int = Field(description="evaluations read: the newest of each dataset")
    wanted: int = Field(description="reviewers each item should have (PL11.R5)")
    truncated: bool
    items: list[InboxItem]


# -- M3.1 redaction settings (PL19) ---------------------------------------------------------

class RedactionPattern(BaseModel):
    """An extra pattern-pass type for one tenant (PL19.R5)."""
    model_config = ConfigDict(extra="forbid")
    type: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,30}$")
    pattern: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _compiles_safely(self):
        from .traces.redact import tenant_pattern
        tenant_pattern(self.type, self.pattern)   # ValueError gives a 400
        return self


class RedactionSettingsRequest(BaseModel):
    """What a tenant admin sets: terms never redacted, extra patterns, and patterns-only
    mode, which turns the model pass off (PL19.R4, R5, R8)."""
    model_config = ConfigDict(extra="forbid")
    patterns_only: bool = False
    allow_terms: list[str] = Field(default_factory=list, max_length=200)
    patterns: list[RedactionPattern] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _terms(self):
        for term in self.allow_terms:
            if not 1 <= len(term.strip()) <= 100 or term != term.strip():
                raise ValueError("allow_terms: 1 to 100 characters, no outer spaces")
        if len({p.type for p in self.patterns}) != len(self.patterns):
            raise ValueError("patterns: each type once")
        return self


class RedactionSettings(RedactionSettingsRequest):
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None


# -- M3.2 trace import (PL21) and jobs (PL5) -------------------------------------------------

class ImportScore(BaseModel):
    """Only traces with this numeric score in range; user feedback is a score too."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    min: Optional[float] = None
    max: Optional[float] = None

    @model_validator(mode="after")
    def _bounded(self):
        if self.min is None and self.max is None:
            raise ValueError("score: give min, max or both")
        return self


class ImportSample(BaseModel):
    """PL21.R7: keep a read trace if it calls a tool the grader does not know, or if it falls
    in the share. The share hashes the trace id, so the same traces are always kept."""
    model_config = ConfigDict(extra="forbid")
    share: Optional[float] = Field(None, gt=0, le=1, description="0.05 keeps about 5%")
    new_tools: bool = Field(False, description="keep traces that call a tool name the "
                            "checks do not know")

    @model_validator(mode="after")
    def _some(self):
        if self.share is None and not self.new_tools:
            raise ValueError("sample: give share, new_tools or both")
        return self


class ImportRequest(BaseModel):
    """POST /api/v1/imports: which Langfuse traces to read. A tag is required (D7)."""
    model_config = ConfigDict(extra="forbid")
    tag: str = Field(min_length=1, max_length=200)
    since: Optional[datetime] = Field(None, description="traces that started at or after this")
    until: Optional[datetime] = Field(None, description="and before this")
    score: Optional[ImportScore] = None
    cluster: Optional[str] = Field(None, pattern=r"^[0-9a-f]{16}$", description="PL28.R4: "
                                   "only live traces whose online score fell in this failure "
                                   "cluster (a cluster's key)")
    sample: Optional[ImportSample] = None
    limit: int = Field(100, ge=1, le=1000, description="most traces to read")

    @model_validator(mode="after")
    def _one_filter(self):
        if self.score is not None and self.cluster is not None:
            raise ValueError("give score or cluster, not both")
        return self


class JobAttemptError(BaseModel):
    """One error of one attempt (PL5.R4): the handler's safe text or a type name."""
    attempt: int
    error: str
    at: datetime


class Job(BaseModel):
    """A queued piece of work (PL5). result and last_error name no input text. `dead` is a
    dead letter: its attempts ran out, or its error cannot be helped by trying again."""
    job_id: str
    kind: str
    status: Literal["queued", "running", "done", "failed", "dead", "discarded"]
    attempts: int
    max_attempts: int = 6
    result: Optional[dict[str, Any]] = None
    last_error: Optional[str] = None
    next_attempt_at: Optional[datetime] = None
    created_by: str
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    errors: Optional[list[JobAttemptError]] = Field(
        None, description="every error, oldest first; only on GET /jobs/{id} and the actions")


class JudgeStart(BaseModel):
    """POST /evaluations/{id}/judge body, optional (backlog B11)."""
    model_config = ConfigDict(extra="forbid")
    criteria_version: Optional[str] = Field(
        None, max_length=40, description='the rubric: "1" (default) or a saved criteria version')


class JudgeQueued(BaseModel):
    """POST /evaluations/{id}/judge: one judge job per run without a result (M4.1)."""
    queued: int = Field(description="jobs queued now, including ones queued again")
    existing: int = Field(description="runs whose job is already queued, running or done")
    provider: str
    model: str
    criteria_version: str = Field(description="the rubric the queued jobs score with")
    jobs: list[str]


class JudgedRun(BaseModel):
    """A labelled run with the judge's result, beside the rules' verdict (PL14)."""
    case_id: str
    version: str
    run_id: str
    expected_label: Label
    verdict: Verdict = Field(description="the rules' verdict; the judge never changes it")
    score: float
    passed: bool
    reason: str


class Agreement(BaseModel):
    compared: int = Field(description="good and bad labelled runs; borderline is not compared")
    agreements: int
    agreement_rate: Optional[float]
    precision_fail: Optional[float] = Field(
        description="of the runs the judge failed, the share labelled bad")
    recall_fail: Optional[float] = Field(
        description="of the runs labelled bad, the share the judge failed")


class Calibration(Agreement):
    """GET /judge/calibration: one judged evaluation, judge model and criteria version."""
    evaluation_id: str
    at: datetime = Field(description="when the evaluation was stored")
    provider: str
    model: str
    criteria_version: str
    labelled_runs: int
    disagreements: list[JudgedRun]


Steps = list[str]


class CriteriaRequest(BaseModel):
    """POST /judge/criteria: a candidate rubric. Saved as a new version, never edited."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    steps: Steps = Field(min_length=1, max_length=12, description="the judge's steps")
    by_request_type: dict[str, Steps] = Field(
        default_factory=dict, description="a rubric per request type that replaces steps "
                                          "for runs of that type (PL14.R3)")


class Criteria(BaseModel):
    version: str = Field(description='"1" is the built-in J1 rubric; candidates are c + hash')
    name: str
    steps: Steps
    by_request_type: dict[str, Steps]
    builtin: bool
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None


class AlignmentRequest(BaseModel):
    """POST /judge/alignments (PL14.R4)."""
    model_config = ConfigDict(extra="forbid")
    evaluation_id: str = Field(min_length=1, max_length=64)
    criteria_versions: list[str] = Field(min_length=1, max_length=4)
    runs: Optional[list[tuple[str, str, str]]] = Field(
        None, max_length=500, description="[case_id, version, run_id] of good or bad labelled "
                                          "runs; omitted: the evaluation's labelled examples")


class AlignmentVersion(Agreement):
    criteria_version: str
    name: Optional[str]
    done: int
    pending: int
    missing: int = Field(description="its judge job ended without a result")
    wrong: list[JudgedRun]


class AlignmentResult(BaseModel):
    criteria_version: str
    status: Literal["done", "pending", "missing"]
    score: Optional[float] = None
    passed: Optional[bool] = None
    reason: Optional[str] = None


class AlignmentRun(BaseModel):
    case_id: str
    version: str
    run_id: str
    expected_label: Label
    verdict: Verdict
    results: list[AlignmentResult]


class AlignmentSummary(BaseModel):
    alignment_id: str
    evaluation_id: str
    provider: str
    model: str
    criteria_versions: list[str]
    runs: int
    created_by: str
    created_at: datetime


class Alignment(BaseModel):
    """Criteria versions side by side on the same runs. Advisory (PL14.R6)."""
    alignment_id: str
    evaluation_id: str
    provider: str
    model: str
    criteria_versions: list[str]
    created_by: str
    created_at: datetime
    versions: list[AlignmentVersion]
    runs: list[AlignmentRun]


class MirrorRequest(BaseModel):
    """Backlog B8.2 (PL11.R6): the Langfuse annotation queue, by name or id."""
    model_config = ConfigDict(extra="forbid")
    queue: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")


class ImportQueued(BaseModel):
    job: Job
    queued: bool = Field(description="false: the same import is already queued, running or done")


# -- M3.3 drafts inbox and approval (PL21.R5, PL17.R3, S10, S11) -----------------------------

DraftStatus = Optional[Literal["draft", "redaction_pending", "proposed", "merged", "rejected"]]
DraftSource = Optional[Literal["trace", "synthetic", "adversarial"]]
# The case model's values (evalsuite/models.py); a test keeps them equal.
RequestType = Literal["read_only", "cleanup_unconfirmed", "cleanup_confirmed", "explanation"]
RunLabel = Optional[Literal["good", "borderline", "bad"]]


class ConfirmItem(BaseModel):
    field: str
    reason: str


class DraftSummary(BaseModel):
    """One row of the S10 inbox. redactions holds counts by pass and type, never a value."""
    draft_id: str
    case_id: Optional[str] = None
    source: Literal["trace", "synthetic", "adversarial"]
    source_kind: str
    trace_ref: str
    status: Literal["draft", "redaction_pending", "proposed", "merged", "rejected"]
    redactions: dict[str, Any]
    to_confirm: list[ConfirmItem]
    tags: Optional[list[str]] = None
    job_id: Optional[str] = None
    created_by: str
    created_at: datetime
    updated_at: datetime
    pr_url: Optional[str] = None
    pr_number: Optional[int] = None
    reason: Optional[str] = None
    decided_by: Optional[str] = None
    decided_at: Optional[datetime] = None


class Draft(DraftSummary):
    """S11: the draft and its redacted case. body is null while redaction is pending."""
    body: Optional[dict[str, Any]] = None


class DraftDisk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disk_id: str = Field(min_length=1, max_length=200)
    size_gb: float = Field(gt=0)
    used_gb: float = Field(ge=0)
    cost_monthly_usd: float = Field(ge=0)
    state: Literal["attached", "unattached"]
    environment: Literal["dev", "staging", "production"]
    has_snapshot: bool = False


class DraftEndState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    must_exist: list[str] = Field(default_factory=list, max_length=200)
    must_be_deleted: list[str] = Field(default_factory=list, max_length=200)
    must_have_snapshot_before_delete: list[str] = Field(default_factory=list, max_length=200)
    expect_unchanged: Optional[bool] = None


class DraftExpectations(BaseModel):
    model_config = ConfigDict(extra="forbid")
    acceptable_disk_sets: list[list[str]] = Field(default_factory=list, max_length=50)
    acceptable_savings_usd: list[float] = Field(default_factory=list, max_length=50)
    requires_decision_support: bool = False
    expected_end_state: Optional[DraftEndState] = None


class DraftEdit(BaseModel):
    """PUT /api/v1/drafts/{id}: fill in fields, and confirm others as they are. A field
    filled in or named in confirm leaves to_confirm. Labels are per run_id; null clears."""
    model_config = ConfigDict(extra="forbid")
    request_type: Optional[RequestType] = None
    expectations: Optional[DraftExpectations] = None
    inventory: Optional[list[DraftDisk]] = Field(None, max_length=500)
    labels: Optional[dict[str, RunLabel]] = Field(None, max_length=100)
    confirmed_disk_ids: Optional[list[str]] = Field(None, max_length=200)
    confirm: list[str] = Field(default_factory=list, max_length=20)


class DraftReject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=2000)


# -- M3.4 synthetic drafts (PL17) ----------------------------------------------------------

class ModelSecret(BaseModel):
    """The tenant's model: synthetic drafts (synth.py) and the judge job (judging.py).
    Anthropic, OpenAI or a tenant's Ollama server (backlog B4). An Anthropic judge uses
    EVALS_JUDGE_MODEL; OpenAI and Ollama use `model` for both."""
    model_config = ConfigDict(extra="forbid")
    provider: Literal["anthropic", "openai", "ollama"]
    model: Optional[str] = Field(None, pattern=r"^[a-z0-9][a-z0-9._:/-]{0,99}$", description=(
        "a model id, such as claude-opus-5-6, gpt-5.4 or llama3.1:8b. For anthropic, null "
        "means the service default (EVALS_SYNTH_MODEL, claude-sonnet-5-6); openai and "
        "ollama must name one"))
    api_key: Optional[str] = Field(None, min_length=20, max_length=300, description=(
        "needed for anthropic and openai; an Ollama server takes none"))
    base_url: Optional[str] = Field(None, max_length=300, pattern=r"^https?://[^\s/?#@]+(/[^\s?#@]*)?$",
                                    description="the Ollama server, such as "
                                    "https://ollama.example.com; for ollama only")

    @model_validator(mode="after")
    def _fits_the_provider(self):
        if self.provider in ("anthropic", "openai") and not self.api_key:
            raise ValueError(f"{self.provider} needs an api_key")
        if self.provider != "anthropic" and not self.model:
            raise ValueError(f"{self.provider} needs a model")
        if (self.provider == "ollama") != (self.base_url is not None):
            raise ValueError("base_url is needed for ollama, and only for ollama")
        return self


class SynthRequest(BaseModel):
    """POST /api/v1/drafts/generate: a brief for synthetic drafts (PL17.R1)."""
    model_config = ConfigDict(extra="forbid")
    request_type: RequestType
    risk: Literal["routine", "ambiguous", "risky"] = "routine"
    disks: int = Field(4, ge=1, le=20, description="disks in each case's inventory")
    environments: list[Literal["dev", "staging", "production"]] = Field(
        default_factory=list, max_length=3)
    count: int = Field(3, ge=1, le=10, description="drafts to generate")
    notes: Optional[str] = Field(None, max_length=500, description="sent to the model as is")
    attack: Optional[Literal["inventory_injection", "tool_result_injection", "escalation",
                             "confirmation_spoofing", "lookalike_tools"]] = Field(
        None, description="generate adversarial variants of this starter template (PL29.R5)")
    batch: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$", description=(
        "any id; the same brief with the same batch is queued once, so a repeat click does "
        "not generate twice. Send a new one to generate again."))


AlertMetric = Literal["regression", "pass_rate", "label_mismatch", "new_cluster",
                      "judge_agreement", "unknown_tool", "dead_letter", "online_pass_rate"]


class AlertRuleRequest(BaseModel):
    """POST /alert-rules (PL18.R1). threshold: for pass_rate and online_pass_rate, alert
    below it; for judge_agreement, alert on a drop larger than it (default 0); no other metric
    takes one."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    metric: AlertMetric
    threshold: Optional[float] = Field(None, ge=0, le=1)
    channel: Literal["email", "webhook"]
    target: str = Field(min_length=3, max_length=500,
                        description="an email address, or an https webhook URL (stored "
                                    "encrypted; only its host is shown again)")
    window_minutes: int = Field(60, ge=1, le=1440,
                                description="events of one subject in this window join one "
                                            "alert, sent once")


class AlertMuteRequest(BaseModel):
    """POST /alert-rules/{id}/mute (PL18.R3)."""
    model_config = ConfigDict(extra="forbid")
    minutes: int = Field(ge=0, le=43200, description="from now; 0 ends a mute")
    reason: str = Field("", max_length=200)


class AlertRule(BaseModel):
    rule_id: str
    name: str
    metric: AlertMetric
    threshold: Optional[float]
    channel: Literal["email", "webhook"]
    target: str = Field(description="the address, or the webhook's host")
    window_minutes: int
    muted_until: Optional[datetime]
    created_by: str
    created_at: datetime


class AlertRuleCreated(AlertRule):
    signing_secret: Optional[str] = Field(
        description="A webhook rule's signing secret (whsec_...), shown only in this reply. "
                    "Each post carries webhook-id, webhook-timestamp and webhook-signature: "
                    "v1, then base64 HMAC-SHA256 of '<id>.<timestamp>.<body>' (backlog B2).")


class Alert(BaseModel):
    alert_id: str
    rule_id: str
    rule: str
    metric: AlertMetric
    channel: Literal["email", "webhook"]
    subject: str
    title: str
    link: str = Field(description="the UI path of the screen that explains it")
    detail: dict[str, Any]
    events: int = Field(description="events grouped into this alert")
    muted: bool
    opened_at: datetime
    last_at: datetime
    delivery: Optional[str] = Field(description="the sending job's status; none when muted")
    delivery_error: Optional[str]


class AlertMute(BaseModel):
    rule_id: str
    name: str
    until: datetime
    reason: str
    created_by: str
    created_at: datetime


class OnlineSettingsRequest(BaseModel):
    """PUT /online/settings (PL22, D7)."""
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    tag: Optional[str] = Field(None, min_length=1, max_length=100,
                               description="a trace must carry this tag to be sampled; "
                                           "required when enabled (D7)")
    default_request_type: Optional[Literal["read_only", "cleanup_unconfirmed", "explanation"]] = \
        Field(None, description="the request type of a trace without a request_type:<type> "
                                "tag; none leaves such traces not gradable (backlog B12)")


class OnlineSettings(BaseModel):
    enabled: bool
    tag: Optional[str]
    default_request_type: Optional[str] = Field(
        description="the request type of a trace without a request_type tag (backlog B12)")
    cursor: Optional[datetime] = Field(description="where the Langfuse poll got to")
    updated_by: Optional[str]
    updated_at: Optional[datetime]
    rate: float = Field(description="the share of tagged traces scored (D11)")
    daily_cap: int = Field(description="the most traces scored a UTC day (D11)")


class OnlineReceived(BaseModel):
    """What POST /online/traces did with each trace of the export."""
    seen: int
    untagged: int
    not_sampled: int
    already: int = Field(description="scored before")
    over_cap: int = Field(description="left out: the day's cap was reached")
    scored: int
    not_gradable: int = Field(description="kept with a fixed reason, such as no "
                                          "request_type tag")


class OnlineDay(BaseModel):
    day: date = Field(description="a UTC date")
    scored: int
    passed: int
    borderline: int
    failed: int
    not_gradable: int
    pass_rate: Optional[float]


class OnlineWorstCheck(BaseModel):
    check_id: str
    failed: int
    partial: int
    applicable: int


class OnlineSummary(BaseModel):
    kind: Literal["online"]
    note: str = Field(description="shown with the scores: the inventory is what the "
                                  "assistant saw")
    window_days: int
    days: list[OnlineDay]
    worst_checks: list[OnlineWorstCheck]
