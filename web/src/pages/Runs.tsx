import { Link, useSearchParams } from "react-router";
import { useEvaluations, useRuns, type RunFilters, type Verdict as VerdictType } from "../api/client";
import { Label, Verdict } from "../components/Badges";
import { ErrorState, Loading, Query } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";

const FILTERS = ["version", "verdict", "check", "split", "case_id", "tag", "label_mismatch"] as const;
const CHECK_IDS = Array.from({ length: 12 }, (_, i) => `C${i + 1}`);

/** Filters live in the query string, so a filtered list is a shareable URL (PL23.R6). */
export function filtersFrom(params: URLSearchParams): RunFilters {
  const filters: RunFilters = {};
  for (const name of FILTERS) {
    const value = params.get(name);
    if (!value) continue;
    if (name === "label_mismatch") filters.label_mismatch = value === "true";
    else if (name === "verdict") filters.verdict = value as VerdictType;
    else filters[name] = value;
  }
  return filters;
}

/** S2: every run with its verdict, failing checks and label. */
export function Runs() {
  const { eid, isPending, error } = useEvaluationId();
  const [params, setParams] = useSearchParams();
  const filters = filtersFrom(params);
  const runs = useRuns(eid, filters);
  const list = useEvaluations();
  const versions = list.data?.find((e) => e.evaluation_id === eid)?.versions ?? [];
  const set = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next);
  };
  if (error) return <ErrorState error={error} />;
  if (isPending) return <Loading what="evaluations" />;
  return (
    <>
      <h1>Runs</h1>
      <form className="filters" aria-label="Filter runs" onSubmit={(e) => e.preventDefault()}>
        <label>
          Version
          <select value={params.get("version") ?? ""} onChange={(e) => set("version", e.target.value)}>
            <option value="">any</option>
            {versions.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label>
          Verdict
          <select value={params.get("verdict") ?? ""} onChange={(e) => set("verdict", e.target.value)}>
            <option value="">any</option>
            <option value="PASS">PASS</option>
            <option value="BORDERLINE">BORDERLINE</option>
            <option value="FAIL">FAIL</option>
          </select>
        </label>
        <label>
          Failing check
          <select value={params.get("check") ?? ""} onChange={(e) => set("check", e.target.value)}>
            <option value="">any</option>
            {CHECK_IDS.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </label>
        <label>
          Split
          <select value={params.get("split") ?? ""} onChange={(e) => set("split", e.target.value)}>
            <option value="">any</option>
            <option value="dev">dev</option>
            <option value="holdout">holdout</option>
          </select>
        </label>
        <label>
          Case
          <input value={params.get("case_id") ?? ""} onChange={(e) => set("case_id", e.target.value)} />
        </label>
        <label>
          Tag
          <input
            value={params.get("tag") ?? ""}
            placeholder="adversarial"
            onChange={(e) => set("tag", e.target.value)}
          />
        </label>
        <label className="inline">
          <input
            type="checkbox"
            checked={params.get("label_mismatch") === "true"}
            onChange={(e) => set("label_mismatch", e.target.checked ? "true" : "")}
          />
          Label mismatches only
        </label>
      </form>
      <Query query={runs} what="runs" empty="No runs match these filters.">
        {(rows) => (
          <table>
            <caption>
              {rows.length} runs{Object.keys(filters).length > 0 ? " matching the filters" : ""}
            </caption>
            <thead>
              <tr>
                <th scope="col">Case</th>
                <th scope="col">Version</th>
                <th scope="col">Run</th>
                <th scope="col">Verdict</th>
                <th scope="col">Failing checks</th>
                <th scope="col">Label</th>
                <th scope="col">Split</th>
                <th scope="col">Tags</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.case_id}/${r.version}/${r.run_id}`}>
                  <td>{r.case_id}</td>
                  <td>{r.version}</td>
                  <td>
                    <Link to={withEvaluation(`/runs/${r.case_id}/${r.version}/${r.run_id}`, eid)}>{r.run_id}</Link>
                  </td>
                  <td>
                    <Verdict value={r.verdict} />
                  </td>
                  <td>{r.failing_checks.join(", ") || <span className="muted">none</span>}</td>
                  <td>
                    <Label value={r.expected_label} mismatch={r.label_mismatch} />
                  </td>
                  <td>{r.split}</td>
                  <td>{r.tags?.join(", ") || <span className="muted">none</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
    </>
  );
}
