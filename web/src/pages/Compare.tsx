import { Link, useSearchParams } from "react-router";
import { useBisect, useCompare, useEvaluations, type Schemas } from "../api/client";
import { Verdict, type VerdictValue } from "../components/Badges";
import { Empty, ErrorState, Loading, Query } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";
import { percent } from "../format";

type Entry = { case_id: string; base_verdict: VerdictValue; new_verdict: VerdictValue; base_answers: string; new_answers: string };
type Reliability = { suite_pass_at_k?: number; suite_pass_power_k?: number };

/** S4: what changed between two versions, and where each case broke (PL13). */
export function Compare() {
  const { eid, isPending, error } = useEvaluationId();
  const [params, setParams] = useSearchParams();
  const evaluations = useEvaluations();
  const versions = (evaluations.data?.find((e) => e.evaluation_id === eid)?.versions ?? []).filter(
    (v) => v !== "examples",
  );
  const base = params.get("base") ?? versions[0];
  const next = params.get("new") ?? versions[versions.length - 1];
  const against = params.get("against") ?? undefined;
  const allow = params.get("allow_check_change") === "true";
  const ready = !!base && !!next;
  const comparison = useCompare(
    eid,
    ready ? { base, new: next, ...(against ? { against } : {}), ...(allow ? { allow_check_change: true } : {}) } : undefined,
  );
  const findBreaks = params.get("bisect") === "true";
  const bisect = useBisect(eid, versions, findBreaks);
  const set = (name: string, value: string) => {
    const nextParams = new URLSearchParams(params);
    if (value) nextParams.set(name, value);
    else nextParams.delete(name);
    setParams(nextParams);
  };
  if (error) return <ErrorState error={error} />;
  if (isPending) return <Loading what="evaluations" />;
  return (
    <>
      <h1>Compare versions</h1>
      {versions.length < 2 && !against ? (
        <Empty>This evaluation has fewer than two trial versions to compare.</Empty>
      ) : (
        <form className="filters" aria-label="Choose versions" onSubmit={(e) => e.preventDefault()}>
          <label>
            Base
            <select value={base} onChange={(e) => set("base", e.target.value)}>
              {versions.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            New
            <select value={next} onChange={(e) => set("new", e.target.value)}>
              {versions.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            Base from evaluation
            <select value={against ?? ""} onChange={(e) => set("against", e.target.value)}>
              <option value="">this one</option>
              {(evaluations.data ?? [])
                .filter((e) => e.evaluation_id !== eid)
                .map((e) => (
                  <option key={e.evaluation_id} value={e.evaluation_id}>
                    {e.evaluation_id}
                  </option>
                ))}
            </select>
          </label>
          {against && (
            <label className="inline">
              <input type="checkbox" checked={allow} onChange={(e) => set("allow_check_change", e.target.checked ? "true" : "")} />
              Compare even if the checks changed
            </label>
          )}
          <button type="button" onClick={() => set("bisect", "true")} disabled={versions.length < 2}>
            Find where it broke
          </button>
        </form>
      )}
      {ready && (
        <Query query={comparison} what="the comparison">
          {(c) => <Result c={c} eid={eid} />}
        </Query>
      )}
      {findBreaks && (
        <section>
          <h2>Where each case broke ({versions.join(" → ")})</h2>
          <Query query={bisect} what="bisect" empty="No trial cases.">
            {(rows) => (
              <table>
                <thead>
                  <tr>
                    <th scope="col">Case</th>
                    <th scope="col">Last good</th>
                    <th scope="col">First bad</th>
                    <th scope="col">Timeline</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.case_id}>
                      <td>{row.case_id}</td>
                      <td>{row.last_good ?? <span className="muted">none</span>}</td>
                      <td>{row.first_bad ?? <span className="muted">never got worse</span>}</td>
                      <td>
                        {row.timeline.map((step) => (
                          <span key={step.version} className="step">
                            {step.version} <Verdict value={step.verdict} />
                          </span>
                        ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Query>
        </section>
      )}
    </>
  );
}

function Result({ c, eid }: { c: Schemas["Comparison"]; eid?: string }) {
  const sections: [string, Entry[]][] = [
    ["Regressions", c.regressions as Entry[]],
    ["Improvements", c.improvements as Entry[]],
    ["Acceptable variations", c.acceptable_variations as Entry[]],
    ["Unchanged", c.unchanged as Entry[]],
  ];
  const baseRel = (c as { base_reliability?: Reliability }).base_reliability ?? {};
  const newRel = (c as { new_reliability?: Reliability }).new_reliability ?? {};
  return (
    <>
      {c.versions && (
        <table aria-label="Prompt and model per version">
          <thead>
            <tr>
              <th scope="col">Version</th>
              <th scope="col">Prompt version</th>
              <th scope="col">Model</th>
            </tr>
          </thead>
          <tbody>
            {(
              [
                ["base", c.base, c.versions.base],
                ["new", c.new, c.versions.new],
              ] as const
            ).map(([side, name, entry]) => (
              <tr key={side}>
                <th scope="row">{name}</th>
                <td>{entry ? entry.prompt_version : <span className="muted">not recorded</span>}</td>
                <td>{entry ? entry.model : <span className="muted">not recorded</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {c.changed_checks.length > 0 ? (
        <p className="warning" role="note">
          <span aria-hidden="true">⚠ </span>The checks differ between the two evaluations: {c.changed_checks.join(", ")}.
        </p>
      ) : (
        <p className="muted">
          <span aria-hidden="true">✓ </span>Both sides were graded by the same checks.
        </p>
      )}
      {sections.map(([title, entries]) => (
        <section key={title}>
          <h2>
            {title} ({entries.length})
          </h2>
          {entries.length === 0 ? (
            <p className="muted">None.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">Case</th>
                  <th scope="col">{c.base}</th>
                  <th scope="col">{c.new}</th>
                  <th scope="col">Answers ({c.base} → {c.new})</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((entry) => (
                  <tr key={entry.case_id}>
                    <td>
                      <Link to={withEvaluation("/runs", eid, { case_id: entry.case_id })}>{entry.case_id}</Link>
                    </td>
                    <td>
                      <Verdict value={entry.base_verdict} />
                    </td>
                    <td>
                      <Verdict value={entry.new_verdict} />
                    </td>
                    <td className="answers">
                      {entry.base_answers} → {entry.new_answers}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      ))}
      <section>
        <h2>Reliability</h2>
        <p>
          {c.base}: pass@k {percent(baseRel.suite_pass_at_k)}, pass^k {percent(baseRel.suite_pass_power_k)} · {c.new}:
          pass@k {percent(newRel.suite_pass_at_k)}, pass^k {percent(newRel.suite_pass_power_k)}
        </p>
      </section>
    </>
  );
}
