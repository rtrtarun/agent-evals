import { Link, useSearchParams } from "react-router";
import {
  useClusters,
  useCosts,
  useEvaluations,
  useRuns,
  type RunFilters,
  type Verdict as VerdictType,
} from "../api/client";
import { Label, Verdict } from "../components/Badges";
import { ClusterTable } from "../components/Clusters";
import { ErrorState, Loading, Query } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";
import { duration, usd } from "../format";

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

/** S2: every run with its verdict, failing checks and label, or grouped by failure (PL28). */
export function Runs() {
  const { eid, isPending, error } = useEvaluationId();
  const [params, setParams] = useSearchParams();
  const grouped = params.get("group") === "failure";
  const filters = filtersFrom(params);
  const runs = useRuns(grouped ? undefined : eid, filters);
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
  const groupToggle = (
    <label className="inline">
      <input type="checkbox" checked={grouped} onChange={(e) => set("group", e.target.checked ? "failure" : "")} />
      Group by failure
    </label>
  );
  if (grouped)
    return (
      <>
        <h1>Runs</h1>
        <form className="filters" aria-label="Group runs by failure" onSubmit={(e) => e.preventDefault()}>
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
            New since
            <select value={params.get("base") ?? ""} onChange={(e) => set("base", e.target.value)}>
              <option value="">no base</option>
              {versions.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          {groupToggle}
        </form>
        <FailureGroups eid={eid} version={params.get("version")} base={params.get("base")} />
      </>
    );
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
        {groupToggle}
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
                <th scope="col">Cost</th>
                <th scope="col">Latency</th>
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
                  <td>{r.cost_usd == null ? <span className="muted">—</span> : usd(r.cost_usd)}</td>
                  <td>{r.latency_ms == null ? <span className="muted">—</span> : duration(r.latency_ms)}</td>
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
      <CostSummary eid={eid} />
    </>
  );
}

/** PL15: the assistant's recorded cost and latency per version, as the API sums them. */
function CostSummary({ eid }: { eid?: string }) {
  const costs = useCosts(eid);
  const recorded = costs.data?.some((v) => v.cost_runs > 0 || v.latency_runs > 0);
  if (!costs.isSuccess || !recorded) return null;
  return (
    <table>
      <caption>Cost and latency by version, as recorded in traces. Never graded.</caption>
      <thead>
        <tr>
          <th scope="col">Version</th>
          <th scope="col">Runs</th>
          <th scope="col">With cost</th>
          <th scope="col">Total cost</th>
          <th scope="col">Mean cost</th>
          <th scope="col">With latency</th>
          <th scope="col">Latency p50</th>
          <th scope="col">Latency p95</th>
          <th scope="col">Latency max</th>
        </tr>
      </thead>
      <tbody>
        {costs.data.map((v) => (
          <tr key={v.version}>
            <td>{v.version}</td>
            <td>{v.runs}</td>
            <td>{v.cost_runs}</td>
            <td>{usd(v.cost_usd_total)}</td>
            <td>{usd(v.cost_usd_mean)}</td>
            <td>{v.latency_runs}</td>
            <td>{duration(v.latency_ms_p50)}</td>
            <td>{duration(v.latency_ms_p95)}</td>
            <td>{duration(v.latency_ms_max)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function FailureGroups({ eid, version, base }: { eid?: string; version: string | null; base: string | null }) {
  const clusters = useClusters(eid, { ...(version ? { version: [version] } : {}), ...(base ? { base } : {}) });
  return (
    <Query query={clusters} what="failure clusters" empty="No failing or partial checks.">
      {(found) => (
        <ClusterTable
          clusters={found}
          eid={eid!}
          caption={`${found.length} failure clusters: failing and partial checks with the same check and reason, disk ids as <DISK> and numbers as <N>`}
        />
      )}
    </Query>
  );
}
