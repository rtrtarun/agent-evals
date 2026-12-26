import { Link } from "react-router";
import type { Cluster } from "../api/client";
import { withEvaluation } from "../evaluation";
import { Severity } from "./Badges";

/** PL28: failing and partial checks with the same check and normalised reason. Text only. */
export function ClusterTable({
  clusters,
  eid,
  caption,
  members = true,
}: {
  clusters: Cluster[];
  eid: string;
  caption: string;
  members?: boolean;
}) {
  const withBase = clusters.some((c) => c.new !== null);
  return (
    <table>
      <caption>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">Check</th>
          <th scope="col">Reason</th>
          <th scope="col">Size</th>
          <th scope="col">Versions</th>
          {withBase && <th scope="col">New</th>}
          <th scope="col">{members ? "Runs" : "Cases"}</th>
        </tr>
      </thead>
      <tbody>
        {clusters.map((c) => (
          <tr key={`${c.check_id}/${c.reason}`}>
            <td>
              <Link to={withEvaluation("/runs", eid, { check: c.check_id })}>{c.check_id}</Link>{" "}
              <Severity value={c.severity} />
            </td>
            <td>{c.reason}</td>
            <td>{c.size}</td>
            <td>{c.versions.join(", ")}</td>
            {withBase && <td>{c.new ? <strong className="badge">new</strong> : <span className="muted">no</span>}</td>}
            <td>{members ? <Members cluster={c} eid={eid} /> : c.cases.join(", ")}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Members({ cluster, eid }: { cluster: Cluster; eid: string }) {
  return (
    <details>
      <summary>
        {cluster.size} in {cluster.cases.length} {cluster.cases.length === 1 ? "case" : "cases"}
      </summary>
      <ul className="plain">
        {cluster.members.map((m) => (
          <li key={`${m.case_id}/${m.version}/${m.run_id ?? ""}`}>
            {m.run_id ? (
              <Link to={withEvaluation(`/runs/${m.case_id}/${m.version}/${m.run_id}`, eid)}>
                {m.case_id} / {m.version} / {m.run_id}
              </Link>
            ) : (
              <Link to={withEvaluation("/runs", eid, { case_id: m.case_id, version: m.version })}>
                {m.case_id} / {m.version} (all runs)
              </Link>
            )}
            : <span className="muted">{m.reason}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
