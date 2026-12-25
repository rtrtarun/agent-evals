import { useSearchParams } from "react-router";
import { useAudit, useVerifyAudit, type AuditFilters, type Schemas } from "../api/client";
import { MutationError, Query } from "../components/States";
import { short } from "../format";

function Verification({ result }: { result: Schemas["AuditVerification"] }) {
  const from = result.first_seq && result.first_seq > 1 ? ` from row ${result.first_seq} (older rows removed by retention)` : "";
  if (result.valid) {
    return (
      <p role="status" className="verdict-pass">
        ✓ Chain intact: {result.checked} rows checked{from}, up to row {result.head_seq}.
      </p>
    );
  }
  return (
    <p role="alert" className="verdict-fail">
      ✗ Chain broken at row {result.broken?.seq}: {result.broken?.reason}
    </p>
  );
}

/** S14: the tenant's audit log, newest first, and the hash-chain check (PL3). */
export function Audit() {
  const [params, setParams] = useSearchParams();
  const filters: AuditFilters = {};
  for (const name of ["actor", "action"] as const) {
    const value = params.get(name);
    if (value) filters[name] = value;
  }
  const events = useAudit(filters);
  const verify = useVerifyAudit();
  const setFilter = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next);
  };
  return (
    <>
      <h1>Audit log</h1>
      <p className="muted">Every change, in one append-only hash chain per tenant. No one can edit or delete a row.</p>
      <div className="filters">
        <label>
          Actor
          <input defaultValue={filters.actor ?? ""} placeholder="user:… or key:…" onBlur={(e) => setFilter("actor", e.target.value.trim())} />
        </label>
        <label>
          Action
          <input defaultValue={filters.action ?? ""} placeholder="e.g. review.record" onBlur={(e) => setFilter("action", e.target.value.trim())} />
        </label>
        <button type="button" onClick={() => verify.mutate()} disabled={verify.isPending}>
          Verify chain
        </button>
      </div>
      <MutationError mutation={verify} />
      {verify.data && <Verification result={verify.data} />}
      <Query query={events} what="the audit log" empty="No audit rows match.">
        {(rows) => (
          <table>
            <caption>Newest first, at most 200 rows</caption>
            <thead>
              <tr>
                <th scope="col">Row</th>
                <th scope="col">Time (UTC)</th>
                <th scope="col">Actor</th>
                <th scope="col">Action</th>
                <th scope="col">Target</th>
                <th scope="col">Hash</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.seq}>
                  <td>{e.seq}</td>
                  <td>{e.at.replace("T", " ").slice(0, 19)}</td>
                  <td>{e.actor}</td>
                  <td>{e.action}</td>
                  <td>{e.target}</td>
                  <td>
                    <code title={e.hash}>{short(e.hash, 12)}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
    </>
  );
}
