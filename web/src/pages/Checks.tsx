import { Link } from "react-router";
import { useChecks } from "../api/client";
import { Severity } from "../components/Badges";
import { ErrorState, Loading, Query } from "../components/States";
import { useEvaluationId, withEvaluation } from "../evaluation";
import { percent } from "../format";

/** S5: each check, how often it applies and how often it fails. The judge tab is M4. */
export function Checks() {
  const { eid, isPending, error } = useEvaluationId();
  const checks = useChecks(eid);
  if (error) return <ErrorState error={error} />;
  if (isPending) return <Loading what="evaluations" />;
  return (
    <>
      <h1>Checks</h1>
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
