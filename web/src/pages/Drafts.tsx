import { Link, useSearchParams } from "react-router";
import { useDrafts, type DraftFilters, type DraftSource, type DraftStatus, type Schemas } from "../api/client";
import { Query } from "../components/States";
import { when } from "../format";

export const STATUSES: DraftStatus[] = ["draft", "redaction_pending", "proposed", "merged", "rejected"];
const SOURCES: DraftSource[] = ["trace", "synthetic", "adversarial"];

/** What the redaction replaced, by type: counts from the API, never a value. */
export function Redactions({ report }: { report: Schemas["DraftSummary"]["redactions"] }) {
  const counts = (report as { counts?: { pass: string; type: string; count: number }[] }).counts ?? [];
  if (counts.length === 0) return <span className="muted">nothing</span>;
  return <>{counts.map((c) => `${c.type} ${c.count} (${c.pass})`).join(", ")}</>;
}

export function StatusBadge({ value }: { value: DraftStatus }) {
  return <span className={`badge draft-${value}`}>{value.replace("_", " ")}</span>;
}

/** S10: drafts from traces (and, later, generators) waiting for a person. Filters live in
 * the query string, like the runs list (PL23.R6). */
export function Drafts() {
  const [params, setParams] = useSearchParams();
  const filters: DraftFilters = {};
  const status = params.get("status");
  const source = params.get("source");
  if (status) filters.status = status as DraftStatus;
  if (source) filters.source = source as DraftSource;
  const drafts = useDrafts(filters);
  const set = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next);
  };
  return (
    <>
      <h1>Drafts</h1>
      <p className="muted">
        Cases drafted from production traces, with personal data already redacted. A draft is never graded: approving
        it opens a pull request, and the case counts once that is merged.
      </p>
      <form className="filters" aria-label="Filter drafts" onSubmit={(e) => e.preventDefault()}>
        <label>
          Status
          <select value={status ?? ""} onChange={(e) => set("status", e.target.value)}>
            <option value="">any</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s.replace("_", " ")}
              </option>
            ))}
          </select>
        </label>
        <label>
          Source
          <select value={source ?? ""} onChange={(e) => set("source", e.target.value)}>
            <option value="">any</option>
            {SOURCES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
      </form>
      <Query query={drafts} what="drafts" empty="No drafts match these filters.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Draft</th>
                <th scope="col">Status</th>
                <th scope="col">Source</th>
                <th scope="col">To confirm</th>
                <th scope="col">Redacted</th>
                <th scope="col">Created</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.draft_id}>
                  <td>
                    <Link to={`/drafts/${d.draft_id}`}>{d.case_id ?? d.draft_id}</Link>
                  </td>
                  <td>
                    <StatusBadge value={d.status} />
                  </td>
                  <td>
                    {d.source} <span className="muted">from {d.source_kind}</span>
                  </td>
                  <td>{d.to_confirm.map((c) => c.field).join(", ") || <span className="muted">nothing</span>}</td>
                  <td>
                    <Redactions report={d.redactions} />
                  </td>
                  <td>{when(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
    </>
  );
}
