// Typed client for /api/v1. The types come from the service's OpenAPI file (schema.ts is
// generated: npm run types), so the UI and the API cannot drift apart (PL27.R4).
// The UI shows what these calls return and never computes a verdict or count (PL23.R1).
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Verdict = Schemas["RunRow"]["verdict"];

const client = createClient<paths>({
  baseUrl: globalThis.location?.origin ?? "http://localhost",
  // Resolved on each call, so tests can replace globalThis.fetch.
  fetch: (request: Request) => globalThis.fetch(request),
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

export const useChecks = (eid?: string) =>
  useQuery({
    queryKey: ["checks", eid],
    enabled: !!eid,
    queryFn: () => unwrap(client.GET("/api/v1/evaluations/{eid}/checks", { params: { path: { eid: eid! } } })),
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
