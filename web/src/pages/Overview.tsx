import { Link } from "react-router";
import { useClusters, useCompare, useEvaluation, useOnlineSummary, type Schemas } from "../api/client";
import { Verdict, type VerdictValue } from "../components/Badges";
import { ClusterTable } from "../components/Clusters";
import { Empty, ErrorState, Loading, Query } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";
import { percent, short } from "../format";

type Dimension = { applicable: number; pass_rate: number; mean_score: number };
type Reliability = { cases: number; suite_pass_at_k: number; suite_pass_power_k: number };
type ReviewItem = { case_id: string; version: string; run_id: string | null; verdict: VerdictValue; review_reason: string };

/** S1: counts, reliability, dimensions, regressions and the review queue. */
export function Overview() {
  const { eid, isPending, error } = useEvaluationId();
  const evaluation = useEvaluation(eid);
  if (error) return <ErrorState error={error} />;
  if (isPending) return <Loading what="evaluations" />;
  if (!eid)
    return (
      <>
        <h1>Overview</h1>
        <Empty>
          No evaluations stored yet. Run <code>python -m evalsuite run</code>, then{" "}
          <code>python -m evalservice ingest reports</code>.
        </Empty>
        <Online />
      </>
    );
  return (
    <>
      <h1>Overview</h1>
      <Query query={evaluation} what="the evaluation">
        {(e) => <Summary e={e} eid={eid} />}
      </Query>
      <Online />
    </>
  );
}

function Summary({ e, eid }: { e: Schemas["Evaluation"]; eid: string }) {
  const verdicts = e.summary.verdicts as Record<VerdictValue, number>;
  const dimensions = e.summary.dimensions as Record<string, Dimension>;
  const reliability = e.reliability as Record<string, Reliability>;
  const queue = e.human_review_queue as ReviewItem[];
  const manifest = e.manifest as { code_sha?: string | null; dirty?: boolean };
  return (
    <>
      <p className="meta">
        Evaluation <code>{e.evaluation_id}</code> · dataset {e.dataset_id}@<code>{short(e.dataset_version)}</code> ·
        code <code>{short(manifest.code_sha, 7)}</code>
        {manifest.dirty ? " (uncommitted changes)" : ""} · {String(e.summary.runs)} runs in{" "}
        {String(e.summary.cases)} cases
      </p>
      <ul className="tiles" aria-label="Verdict counts">
        {(["PASS", "BORDERLINE", "FAIL"] as const).map((v) => (
          <li key={v}>
            <Link to={withEvaluation("/runs", eid, { verdict: v })}>
              <Verdict value={v} /> <strong className="count">{verdicts[v]}</strong>
            </Link>
          </li>
        ))}
        <li>
          <Link to={withEvaluation("/runs", eid, { label_mismatch: "true" })}>
            Label mismatches <strong className="count">{e.label_mismatches.length}</strong>
          </Link>
        </li>
      </ul>

      <div className="columns">
        <section>
          <h2>Reliability by version</h2>
          {Object.keys(reliability).length === 0 ? (
            <Empty>No trial cases.</Empty>
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">Version</th>
                  <th scope="col">Trial cases</th>
                  <th scope="col">pass@k</th>
                  <th scope="col">pass^k</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(reliability).map(([version, r]) => (
                  <tr key={version}>
                    <th scope="row">{version}</th>
                    <td>{r.cases}</td>
                    <td>{percent(r.suite_pass_at_k)}</td>
                    <td>{percent(r.suite_pass_power_k)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
        <section>
          <h2>Dimensions</h2>
          <table>
            <thead>
              <tr>
                <th scope="col">Dimension</th>
                <th scope="col">Pass rate</th>
                <th scope="col">Applicable results</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(dimensions).map(([name, d]) => (
                <tr key={name}>
                  <th scope="row">{name}</th>
                  <td>{percent(d.pass_rate)}</td>
                  <td>{d.applicable}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>

      {e.comparisons.map((pair) => (
        <Regressions key={`${pair.base}-${pair.new}`} eid={eid} base={pair.base} next={pair.new} />
      ))}

      <TopClusters eid={eid} />

      <section>
        <h2>Review queue ({queue.length})</h2>
        {queue.length === 0 ? (
          <Empty>Nothing to review.</Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">Case</th>
                <th scope="col">Version</th>
                <th scope="col">Run</th>
                <th scope="col">Verdict</th>
                <th scope="col">Reason</th>
              </tr>
            </thead>
            <tbody>
              {queue.map((item) => (
                <tr key={`${item.case_id}/${item.version}/${item.run_id ?? ""}/${item.review_reason}`}>
                  <td>{item.case_id}</td>
                  <td>{item.version}</td>
                  <td>
                    {item.run_id ? (
                      <Link to={withEvaluation(`/runs/${item.case_id}/${item.version}/${item.run_id}`, eid)}>
                        {item.run_id}
                      </Link>
                    ) : (
                      <Link to={withEvaluation("/runs", eid, { case_id: item.case_id, version: item.version })}>
                        all runs
                      </Link>
                    )}
                  </td>
                  <td>
                    <Verdict value={item.verdict} />
                  </td>
                  <td>{item.review_reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}

function TopClusters({ eid }: { eid: string }) {
  const clusters = useClusters(eid);
  return (
    <section>
      <h2>Top failure clusters</h2>
      <Query query={clusters} what="failure clusters" empty="No failing or partial checks.">
        {(found) => (
          <>
            <ClusterTable clusters={found.slice(0, 3)} eid={eid} members={false} caption={`${Math.min(3, found.length)} largest of ${found.length}`} />
            <Link to={withEvaluation("/runs", eid, { group: "failure" })}>All failure clusters</Link>
          </>
        )}
      </Query>
    </section>
  );
}

function Regressions({ eid, base, next }: { eid: string; base: string; next: string }) {
  const comparison = useCompare(eid, { base, new: next });
  return (
    <section>
      <h2>
        {base} to {next}
      </h2>
      <Query query={comparison} what="the comparison">
        {(c) => (
          <p>
            Regressions: <strong>{c.regressions.length}</strong>
            {c.regressions.length > 0 && ` (${c.regressions.map((r) => String(r.case_id)).join(", ")})`} ·
            improvements: {c.improvements.length} · acceptable variations: {c.acceptable_variations.length} ·{" "}
            <Link to={withEvaluation("/compare", eid, { base, new: next })}>compare</Link>
          </p>
        )}
      </Query>
    </section>
  );
}

/** PL22: online scores of live traces, by UTC day. Never mixed with the offline verdicts above. */
function Online() {
  const summary = useOnlineSummary();
  return (
    <section aria-labelledby="online-heading">
      <h2 id="online-heading">Online: live traces</h2>
      <Query query={summary} what="online scores">
        {(s) =>
          s.days.length === 0 ? (
            <Empty>No live traces scored in the last {s.window_days} days.</Empty>
          ) : (
            <>
              <p className="muted">{s.note}. These are not offline verdicts.</p>
              <table>
                <caption>Last {s.window_days} days, by UTC day</caption>
                <thead>
                  <tr>
                    <th scope="col">Day</th>
                    <th scope="col">Scored</th>
                    <th scope="col">Pass rate</th>
                    <th scope="col">Borderline</th>
                    <th scope="col">Failed</th>
                    <th scope="col">Not gradable</th>
                  </tr>
                </thead>
                <tbody>
                  {s.days.map((d) => (
                    <tr key={d.day}>
                      <th scope="row">{d.day}</th>
                      <td>{d.scored}</td>
                      <td>{percent(d.pass_rate)}</td>
                      <td>{d.borderline}</td>
                      <td>{d.failed}</td>
                      <td>{d.not_gradable}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {s.worst_checks.length > 0 && (
                <p>
                  Checks that fail most online:{" "}
                  {s.worst_checks
                    .map((w) => `${w.check_id} (${w.failed} failed, ${w.partial} partial of ${w.applicable})`)
                    .join(", ")}
                </p>
              )}
            </>
          )
        }
      </Query>
    </section>
  );
}
