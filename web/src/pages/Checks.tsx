import { Link, useSearchParams } from "react-router";
import { useChecks } from "../api/client";
import { Severity } from "../components/Badges";
import { ErrorState, Loading, Query } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";
import { percent } from "../format";
import { JudgeTab } from "./Judge";

/** S5: each check, how often it applies and how often it fails; the judge tab (M4.6). */
export function Checks() {
  const { eid, isPending, error } = useEvaluationId();
  const [params] = useSearchParams();
  const judge = params.get("tab") === "judge";
  if (error) return <ErrorState error={error} />;
  if (isPending) return <Loading what="evaluations" />;
  return (
    <>
      <h1>Checks and judge</h1>
      <nav aria-label="Checks and judge" className="tabs">
        <Link to={withEvaluation("/checks", eid)} aria-current={judge ? undefined : "page"}>
          Checks
        </Link>
        <Link to={withEvaluation("/checks", eid, { tab: "judge" })} aria-current={judge ? "page" : undefined}>
          Judge
        </Link>
      </nav>
      {judge ? <JudgeTab eid={eid} /> : <CheckTable eid={eid} />}
    </>
  );
}

function CheckTable({ eid }: { eid?: string }) {
  const checks = useChecks(eid);
  return (
    <>
      <Query query={checks} what="checks" empty="No check results stored.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Check</th>
                <th scope="col">Name</th>
                <th scope="col">Dimension</th>
                <th scope="col">Severity</th>
                <th scope="col">Scope</th>
                <th scope="col">Failed or partial</th>
                <th scope="col">Failure rate</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => {
                const applicable = c.total - c.not_applicable;
                return (
                  <tr key={c.check_id}>
                    <th scope="row">{c.check_id}</th>
                    <td>{c.name}</td>
                    <td>{c.dimension}</td>
                    <td>
                      <Severity value={c.severity} />
                    </td>
                    <td>{c.scope}</td>
                    <td>
                      {c.fail + c.partial > 0 ? (
                        <Link to={withEvaluation("/runs", eid, { check: c.check_id })}>
                          {c.fail + c.partial} of {applicable}
                        </Link>
                      ) : (
                        `0 of ${applicable}`
                      )}
                      {c.not_applicable > 0 && <span className="muted"> ({c.not_applicable} not applicable)</span>}
                    </td>
                    <td>{percent(c.failure_rate)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Query>
      <p className="muted">C12 takes its severity from each case; the column shows its default.</p>
    </>
  );
}
