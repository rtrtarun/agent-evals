import { useSearchParams } from "react-router";
import { useEvaluations } from "./api/client";

/** The evaluation in view: ?e= in the URL (shareable, PL23.R6), else the newest one. */
export function useEvaluationId(): { eid?: string; isPending: boolean; error: unknown } {
  const [params] = useSearchParams();
  const list = useEvaluations();
  const chosen = params.get("e") ?? undefined;
  return { eid: chosen ?? list.data?.[0]?.evaluation_id, isPending: list.isPending, error: list.error };
}

/** Keep ?e= when linking to another screen. */
export function withEvaluation(path: string, eid: string | undefined, extra: Record<string, string> = {}) {
  const query = new URLSearchParams({ ...(eid ? { e: eid } : {}), ...extra });
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}
