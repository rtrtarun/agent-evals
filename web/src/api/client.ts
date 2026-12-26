// Typed client for /api/v1. The types come from the service's OpenAPI file (schema.ts is
// generated: npm run types), so the UI and the API cannot drift apart (PL27.R4).
// The UI shows what these calls return and never computes a verdict or count (PL23.R1).
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import createClient from "openapi-fetch";
import { useEffect } from "react";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Verdict = Schemas["RunRow"]["verdict"];

const client = createClient<paths>({
  baseUrl: globalThis.location?.origin ?? "http://localhost",
  // Resolved on each call, so tests can replace globalThis.fetch.
  fetch: (request: Request) => globalThis.fetch(request),
});

// Writes need the session's CSRF token (M2.3). /me returns it; every unsafe call sends it.
// A write made before /me has answered (a fast click after a page load) waits for it.
let csrfToken: string | null = null;
let loadingToken: Promise<void> | null = null;

async function tokenForWrites() {
  loadingToken ??= client
    .GET("/api/v1/me")
    .then(({ data }) => {
      csrfToken = data?.csrf_token ?? null;
    })
    .finally(() => {
      loadingToken = null;
    });
  await loadingToken;
}

/** Forget the token: on sign-out, and between tests. */
export function forgetCsrfToken() {
  csrfToken = null;
}

client.use({
  async onRequest({ request }) {
    if (["GET", "HEAD", "OPTIONS"].includes(request.method)) return request;
    if (!csrfToken) await tokenForWrites();
    if (csrfToken) request.headers.set("X-CSRF-Token", csrfToken);
    return request;
  },
});

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function unwrap<T>(call: Promise<{ data?: T; error?: unknown; response: Response }>) {
  const { data, error, response } = await call;
  if (data === undefined) {
    const message =
      error && typeof error === "object" && "error" in error ? String(error.error) : response.statusText;
    throw new ApiError(message || `HTTP ${response.status}`, response.status);
  }
  return data;
}

export const useEvaluations = () =>
  useQuery({
    queryKey: ["evaluations"],
    queryFn: () => unwrap(client.GET("/api/v1/evaluations")),
  });

export const useEvaluation = (eid?: string) =>
  useQuery({
    queryKey: ["evaluation", eid],
    enabled: !!eid,
    queryFn: () => unwrap(client.GET("/api/v1/evaluations/{eid}", { params: { path: { eid: eid! } } })),
  });

export interface RunFilters {
  version?: string;
  verdict?: Verdict;
  check?: string;
  split?: string;
  case_id?: string;
  tag?: string;
  label_mismatch?: boolean;
}

export const useRuns = (eid: string | undefined, filters: RunFilters) =>
  useQuery({
    queryKey: ["runs", eid, filters],
    enabled: !!eid,
    placeholderData: keepPreviousData,
    queryFn: () =>
      unwrap(client.GET("/api/v1/evaluations/{eid}/runs", { params: { path: { eid: eid! }, query: filters } })),
  });

export const useRun = (eid: string | undefined, caseId: string, version: string, runId: string) =>
  useQuery({
    queryKey: ["run", eid, caseId, version, runId],
    enabled: !!eid,
    queryFn: () =>
      unwrap(
        client.GET("/api/v1/evaluations/{eid}/runs/{case_id}/{version}/{run_id}", {
          params: { path: { eid: eid!, case_id: caseId, version, run_id: runId } },
        }),
      ),
  });

/** PL16: the prompt and model a version name maps to, and other evaluations that disagree. */
export const useVersionPrompt = (name: string, eid: string | undefined, enabled: boolean) =>
  useQuery({
    queryKey: ["version-prompt", name, eid],
    enabled: enabled && !!name,
    retry: false,
    queryFn: () =>
      unwrap(
        client.GET("/api/v1/versions/{name}/prompt", {
          params: { path: { name }, query: eid ? { evaluation: eid } : {} },
        }),
      ),
  });

export const useChecks = (eid?: string) =>
  useQuery({
    queryKey: ["checks", eid],
    enabled: !!eid,
    queryFn: () => unwrap(client.GET("/api/v1/evaluations/{eid}/checks", { params: { path: { eid: eid! } } })),
  });

export type VersionCost = Schemas["VersionCost"];

/** PL15, backlog B9: recorded cost and latency per version. Shown, never graded. */
export const useCosts = (eid?: string) =>
  useQuery({
    queryKey: ["costs", eid],
    enabled: !!eid,
    queryFn: () => unwrap(client.GET("/api/v1/evaluations/{eid}/costs", { params: { path: { eid: eid! } } })),
  });

export type Cluster = Schemas["Cluster"];
export type ClusterQuery = NonNullable<paths["/api/v1/evaluations/{eid}/clusters"]["get"]["parameters"]["query"]>;

/** PL28: failure clusters, largest first; base marks those absent from it as new. */
export const useClusters = (eid: string | undefined, query: ClusterQuery = {}) =>
  useQuery({
    queryKey: ["clusters", eid, query],
    enabled: !!eid,
    queryFn: () =>
      unwrap(client.GET("/api/v1/evaluations/{eid}/clusters", { params: { path: { eid: eid! }, query } })),
  });

export interface CompareQuery {
  base: string;
  new: string;
  against?: string;
  allow_check_change?: boolean;
}

export const useCompare = (eid: string | undefined, query: CompareQuery | undefined) =>
  useQuery({
    queryKey: ["compare", eid, query],
    enabled: !!eid && !!query,
    queryFn: () =>
      unwrap(client.GET("/api/v1/evaluations/{eid}/compare", { params: { path: { eid: eid! }, query: query! } })),
  });

export const useBisect = (eid: string | undefined, versions: string[], enabled: boolean) =>
  useQuery({
    queryKey: ["bisect", eid, versions],
    enabled: !!eid && enabled && versions.length >= 2,
    queryFn: () =>
      unwrap(
        client.GET("/api/v1/evaluations/{eid}/bisect", {
          params: { path: { eid: eid! }, query: { versions: versions.join(",") } },
        }),
      ),
  });

export const useDatasets = () =>
  useQuery({ queryKey: ["datasets"], queryFn: () => unwrap(client.GET("/api/v1/datasets")) });

export const useDatasetVersions = (datasetId?: string) =>
  useQuery({
    queryKey: ["dataset-versions", datasetId],
    enabled: !!datasetId,
    queryFn: () =>
      unwrap(
        client.GET("/api/v1/datasets/{dataset_id}/versions", { params: { path: { dataset_id: datasetId! } } }),
      ),
  });

export const useDatasetDiff = (datasetId: string | undefined, from?: string, to?: string) =>
  useQuery({
    queryKey: ["dataset-diff", datasetId, from, to],
    enabled: !!datasetId && !!from && !!to,
    queryFn: () =>
      unwrap(
        client.GET("/api/v1/datasets/{dataset_id}/diff", {
          params: { path: { dataset_id: datasetId! }, query: { from: from!, to: to! } },
        }),
      ),
  });

export const useFeatures = () =>
  useQuery({ queryKey: ["features"], queryFn: () => unwrap(client.GET("/api/v1/platform/features")) });

// -- M2: who is signed in, and what their role allows -------------------------------------

export type Me = Schemas["Me"];

/** The caller. A 401 means no one is signed in; the layout then sends them to /signin. */
export const useMe = () =>
  useQuery({
    queryKey: ["me"],
    retry: false,
    queryFn: async () => {
      const me = await unwrap(client.GET("/api/v1/me"));
      csrfToken = me.csrf_token ?? null;
      return me;
    },
  });

/** Whether the server would allow the action. Only hides controls; the server decides. */
export const can = (me: Me | undefined, action: string) => !!me?.actions.includes(action);

/** A write that refreshes the given queries when it succeeds. */
function useWrite<A, T>(call: (args: A) => Promise<T>, refresh: string[]) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: call,
    onSuccess: () => Promise.all(refresh.map((key) => queries.invalidateQueries({ queryKey: [key] }))),
  });
}

/** For 204 replies, which have no body to unwrap. */
async function done(call: Promise<{ error?: unknown; response: Response }>) {
  const { error, response } = await call;
  if (!response.ok) {
    const message = error && typeof error === "object" && "error" in error ? String(error.error) : response.statusText;
    throw new ApiError(message || `HTTP ${response.status}`, response.status);
  }
}

export const useSwitchTenant = () => {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (tenant_id: string) => unwrap(client.PUT("/api/v1/me/tenant", { body: { tenant_id } })),
    onSuccess: () => queries.resetQueries(),   // every cached answer belonged to the old tenant
  });
};

export const useSignOut = () => {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: () => done(client.POST("/api/v1/auth/logout")),
    onSuccess: () => {
      forgetCsrfToken();
      return queries.resetQueries();
    },
  });
};

// S8 review queue and the S3 review panel (PL11)

export const useReviewQueue = (eid?: string) =>
  useQuery({
    queryKey: ["review-queue", eid],
    enabled: !!eid,
    queryFn: () =>
      unwrap(client.GET("/api/v1/evaluations/{eid}/review-queue", { params: { path: { eid: eid! } } })),
  });

export type ReviewRequest = Schemas["ReviewRequest"];

export const useRecordReview = () =>
  useWrite((body: ReviewRequest) => unwrap(client.POST("/api/v1/reviews", { body })), ["review-queue", "review-inbox"]);

export type InboxItem = Schemas["InboxItem"];

/** Backlog B10: review items across evaluations; open ones still want you. */
export const useReviewInbox = (status: "open" | "all") =>
  useQuery({
    queryKey: ["review-inbox", status],
    queryFn: () => unwrap(client.GET("/api/v1/review-inbox", { params: { query: { status } } })),
  });

// S14 audit log (PL3)

export interface AuditFilters {
  actor?: string;
  action?: string;
}

export const useAudit = (filters: AuditFilters, enabled = true) =>
  useQuery({
    queryKey: ["audit", filters],
    enabled,
    queryFn: () => unwrap(client.GET("/api/v1/audit", { params: { query: filters } })),
  });

export const useVerifyAudit = () => useWrite(() => unwrap(client.POST("/api/v1/audit/verify")), []);

// S15 members (PL2)

export const useMembers = (enabled = true) =>
  useQuery({ queryKey: ["members"], enabled, queryFn: () => unwrap(client.GET("/api/v1/members")) });

export const useAddMember = () =>
  useWrite((body: Schemas["MemberRequest"]) => unwrap(client.POST("/api/v1/members", { body })), ["members", "audit"]);

export const useRemoveMember = () =>
  useWrite(
    (user_id: string) => done(client.DELETE("/api/v1/members/{user_id}", { params: { path: { user_id } } })),
    ["members", "audit"],
  );

// S16 settings: API keys, integrations, tenants (PL1, PL2)

export const useApiKeys = (enabled = true) =>
  useQuery({ queryKey: ["api-keys"], enabled, queryFn: () => unwrap(client.GET("/api/v1/api-keys")) });

export const useCreateKey = () =>
  useWrite((body: Schemas["ApiKeyRequest"]) => unwrap(client.POST("/api/v1/api-keys", { body })), ["api-keys", "audit"]);

export const useRevokeKey = () =>
  useWrite(
    (key_id: string) => done(client.DELETE("/api/v1/api-keys/{key_id}", { params: { path: { key_id } } })),
    ["api-keys", "audit"],
  );

export const useIntegrations = (enabled = true) =>
  useQuery({ queryKey: ["integrations"], enabled, queryFn: () => unwrap(client.GET("/api/v1/integrations")) });

export const useSetGithub = () =>
  useWrite(
    (body: Schemas["GithubSecret"]) => unwrap(client.PUT("/api/v1/integrations/github", { body })),
    ["integrations", "audit"],
  );

export const useSetLangfuse = () =>
  useWrite(
    (body: Schemas["LangfuseSecret"]) => unwrap(client.PUT("/api/v1/integrations/langfuse", { body })),
    ["integrations", "audit"],
  );

export const useRemoveIntegration = () =>
  useWrite(
    (name: Schemas["Integration"]["name"]) =>
      done(client.DELETE("/api/v1/integrations/{name}", { params: { path: { name } } })),
    ["integrations", "audit"],
  );

export const useTenants = (enabled = true) =>
  useQuery({ queryKey: ["tenants"], enabled, queryFn: () => unwrap(client.GET("/api/v1/tenants")) });

export const useCreateTenant = () =>
  useWrite((body: Schemas["TenantRequest"]) => unwrap(client.POST("/api/v1/tenants", { body })), ["tenants", "me"]);

export type TenantLimits = Schemas["TenantLimitsRequest"];

/** Sets all of a tenant's limits at once (PL1.R5); a null limit is none. */
export const useSetLimit = () =>
  useWrite(
    ({ tenant_id, ...body }: TenantLimits & { tenant_id: string }) =>
      unwrap(
        client.PUT("/api/v1/tenants/{tenant_id}/limits", {
          params: { path: { tenant_id } },
          body,
        }),
      ),
    ["tenants"],
  );

export const useDeleteTenant = () =>
  useWrite(
    (tenant_id: string) =>
      unwrap(
        client.DELETE("/api/v1/tenants/{tenant_id}", {
          params: { path: { tenant_id }, query: { confirm: tenant_id } },
        }),
      ),
    ["tenants", "me"],
  );

// S10 drafts inbox and S11 draft review (M3.3, PL21.R5)

export type DraftStatus = Schemas["DraftSummary"]["status"];
export type DraftSource = Schemas["DraftSummary"]["source"];

export interface DraftFilters {
  status?: DraftStatus;
  source?: DraftSource;
}

export const useDrafts = (filters: DraftFilters) =>
  useQuery({
    queryKey: ["drafts", filters],
    placeholderData: keepPreviousData,
    queryFn: () => unwrap(client.GET("/api/v1/drafts", { params: { query: filters } })),
  });

export const useDraft = (draft_id?: string) =>
  useQuery({
    queryKey: ["draft", draft_id],
    enabled: !!draft_id,
    queryFn: () => unwrap(client.GET("/api/v1/drafts/{draft_id}", { params: { path: { draft_id: draft_id! } } })),
  });

const DRAFT_QUERIES = ["drafts", "draft", "audit"];

export const useEditDraft = () =>
  useWrite(
    ({ draft_id, body }: { draft_id: string; body: Schemas["DraftEdit"] }) =>
      unwrap(client.PUT("/api/v1/drafts/{draft_id}", { params: { path: { draft_id } }, body })),
    DRAFT_QUERIES,
  );

export const useApproveDraft = () =>
  useWrite(
    (draft_id: string) => unwrap(client.POST("/api/v1/drafts/{draft_id}/approve", { params: { path: { draft_id } } })),
    DRAFT_QUERIES,
  );

export const useRejectDraft = () =>
  useWrite(
    ({ draft_id, reason }: { draft_id: string; reason: string }) =>
      unwrap(client.POST("/api/v1/drafts/{draft_id}/reject", { params: { path: { draft_id } }, body: { reason } })),
    DRAFT_QUERIES,
  );

export const useSyncDraft = () =>
  useWrite(
    (draft_id: string) => unwrap(client.POST("/api/v1/drafts/{draft_id}/sync", { params: { path: { draft_id } } })),
    DRAFT_QUERIES,
  );

// M3.4 synthetic drafts (PL17): queue a generation, then follow its job

export const useGenerateDrafts = () =>
  useWrite((body: Schemas["SynthRequest"]) => unwrap(client.POST("/api/v1/drafts/generate", { body })), ["audit"]);

const FINISHED = ["done", "failed", "dead", "discarded"];

/** A job's status, asked again every few seconds until it has finished. */
export const useJob = (job_id?: string) =>
  useQuery({
    queryKey: ["job", job_id],
    enabled: !!job_id,
    refetchInterval: (query) => (FINISHED.includes(query.state.data?.status ?? "") ? false : 3000),
    queryFn: () => unwrap(client.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: job_id! } } })),
  });

/** Refresh the drafts inbox once a job has finished. */
export const useRefreshDraftsWhenDone = (status?: string) => {
  const queries = useQueryClient();
  useEffect(() => {
    if (status === "done" || status === "failed") void queries.invalidateQueries({ queryKey: ["drafts"] });
  }, [status, queries]);
};

export const useSetModel = () =>
  useWrite(
    (body: Schemas["ModelSecret"]) => unwrap(client.PUT("/api/v1/integrations/model", { body })),
    ["integrations", "audit"],
  );

/** The export is a file: the browser downloads it from this address with the session cookie. */
export const exportUrl = (tenant_id: string) => `/api/v1/tenants/${encodeURIComponent(tenant_id)}/export`;

// M4.1 S12 jobs (PL5): the queue, dead letters, retry and discard; the judge as a job

export type JobFilters = NonNullable<paths["/api/v1/jobs"]["get"]["parameters"]["query"]>;

export const useJobs = (filters: JobFilters, enabled = true) =>
  useQuery({
    queryKey: ["jobs", filters],
    enabled,
    placeholderData: keepPreviousData,
    refetchInterval: 5000,
    queryFn: () => unwrap(client.GET("/api/v1/jobs", { params: { query: filters } })),
  });

const JOB_QUERIES = ["jobs", "job", "run", "audit"];

export const useRetryJob = () =>
  useWrite(
    (job_id: string) => unwrap(client.POST("/api/v1/jobs/{job_id}/retry", { params: { path: { job_id } } })),
    JOB_QUERIES,
  );

export const useDiscardJob = () =>
  useWrite(
    (job_id: string) => unwrap(client.POST("/api/v1/jobs/{job_id}/discard", { params: { path: { job_id } } })),
    JOB_QUERIES,
  );

// Backlog B11: criteria_version picks a saved rubric; left out, the J1 rubric "1"
export const useStartJudge = () =>
  useWrite(
    ({ eid, criteria_version }: { eid: string; criteria_version?: string }) =>
      unwrap(
        client.POST("/api/v1/evaluations/{eid}/judge", {
          params: { path: { eid } },
          ...(criteria_version ? { body: { criteria_version } } : {}),
        }),
      ),
    JOB_QUERIES,
  );

// Backlog B3: the evaluation's datasets, runs and scores to the tenant's Langfuse project
export const useStartExport = () =>
  useWrite(
    (eid: string) => unwrap(client.POST("/api/v1/evaluations/{eid}/export", { params: { path: { eid } } })),
    JOB_QUERIES,
  );

// Backlog B8.2: mirror the review queue into a Langfuse annotation queue (PL11.R6)
export const useMirrorReviews = () =>
  useWrite(
    ({ eid, queue }: { eid: string; queue: string }) =>
      unwrap(client.POST("/api/v1/evaluations/{eid}/review-queue/mirror", { params: { path: { eid } }, body: { queue } })),
    JOB_QUERIES,
  );

// Backlog B6: a Langfuse import with sampling rules (PL21.R7, PL28.R4)
export const useStartImport = () =>
  useWrite((body: Schemas["ImportRequest"]) => unwrap(client.POST("/api/v1/imports", { body })), JOB_QUERIES);

// M4.6 S5 judge tab (PL14): calibration over time, criteria versions and alignments

export type Calibration = Schemas["Calibration"];
export type Criteria = Schemas["Criteria"];
export type Alignment = Schemas["Alignment"];

export const useCalibration = () =>
  useQuery({ queryKey: ["calibration"], queryFn: () => unwrap(client.GET("/api/v1/judge/calibration")) });

export const useCriteria = (enabled = true) =>
  useQuery({ queryKey: ["criteria"], enabled, queryFn: () => unwrap(client.GET("/api/v1/judge/criteria")) });

export const useAddCriteria = () =>
  useWrite((body: Schemas["CriteriaRequest"]) => unwrap(client.POST("/api/v1/judge/criteria", { body })), [
    "criteria",
    "audit",
  ]);

export const useAlignments = (eid: string | undefined, enabled = true) =>
  useQuery({
    queryKey: ["alignments", eid],
    enabled: enabled && !!eid,
    queryFn: () => unwrap(client.GET("/api/v1/judge/alignments", { params: { query: { evaluation_id: eid } } })),
  });

/** Polls while any result is pending: the worker fills them in. */
export const useAlignment = (aid?: string) =>
  useQuery({
    queryKey: ["alignment", aid],
    enabled: !!aid,
    refetchInterval: (query) => (query.state.data?.versions.some((v) => v.pending > 0) ? 5000 : false),
    queryFn: () => unwrap(client.GET("/api/v1/judge/alignments/{aid}", { params: { path: { aid: aid! } } })),
  });

export const useStartAlignment = () =>
  useWrite((body: Schemas["AlignmentRequest"]) => unwrap(client.POST("/api/v1/judge/alignments", { body })), [
    "alignments",
    "alignment",
    "jobs",
    "audit",
  ]);

// M4.4 S13 alerts (PL18): rules, recent alerts and mutes

export type AlertRule = Schemas["AlertRule"];
export type Alert = Schemas["Alert"];

export const useAlertRules = () =>
  useQuery({ queryKey: ["alert-rules"], queryFn: () => unwrap(client.GET("/api/v1/alert-rules")) });

/** Polls: the worker opens alerts and sends them in the background. */
export const useAlerts = () =>
  useQuery({ queryKey: ["alerts"], refetchInterval: 15000, queryFn: () => unwrap(client.GET("/api/v1/alerts")) });

export const useAlertMutes = () =>
  useQuery({ queryKey: ["alert-mutes"], queryFn: () => unwrap(client.GET("/api/v1/alert-mutes")) });

const ALERT_QUERIES = ["alert-rules", "alerts", "alert-mutes", "audit"];

export const useAddAlertRule = () =>
  useWrite((body: Schemas["AlertRuleRequest"]) => unwrap(client.POST("/api/v1/alert-rules", { body })), ALERT_QUERIES);

export const useDeleteAlertRule = () =>
  useWrite(
    (rule_id: string) => done(client.DELETE("/api/v1/alert-rules/{rule_id}", { params: { path: { rule_id } } })),
    ALERT_QUERIES,
  );

/** PL22: online scores of live traces, kept apart from offline evaluations. */
export const useOnlineSummary = (days = 14) =>
  useQuery({
    queryKey: ["online-summary", days],
    refetchInterval: 60000,
    queryFn: () => unwrap(client.GET("/api/v1/online/summary", { params: { query: { days } } })),
  });

export const useOnlineSettings = () =>
  useQuery({ queryKey: ["online-settings"], queryFn: () => unwrap(client.GET("/api/v1/online/settings")) });

export const useSetOnline = () =>
  useWrite(
    (body: Schemas["OnlineSettingsRequest"]) => unwrap(client.PUT("/api/v1/online/settings", { body })),
    ["online-settings", "audit"],
  );

export const useMuteAlertRule = () =>
  useWrite(
    ({ rule_id, ...body }: Schemas["AlertMuteRequest"] & { rule_id: string }) =>
      unwrap(client.POST("/api/v1/alert-rules/{rule_id}/mute", { params: { path: { rule_id } }, body })),
    ALERT_QUERIES,
  );
