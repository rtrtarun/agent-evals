import { useSearchParams } from "react-router";
import { useDatasetDiff, useDatasetVersions, useDatasets } from "../api/client";
import { Query } from "../components/States";
import { short, when } from "../format";

/** S7: datasets, their versions (case-set hashes) and what changed between two. */
export function Datasets() {
  const [params, setParams] = useSearchParams();
  const datasets = useDatasets();
  const chosen = params.get("d") ?? datasets.data?.[0]?.dataset_id;
  const versions = useDatasetVersions(chosen);
  const from = params.get("from") ?? undefined;
  const to = params.get("to") ?? undefined;
  const diff = useDatasetDiff(chosen, from, to);
  const set = (name: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next);
  };
  return (
    <>
      <h1>Datasets</h1>
      <Query query={datasets} what="datasets" empty="No datasets stored yet.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Dataset</th>
                <th scope="col">Versions</th>
                <th scope="col">Latest version</th>
                <th scope="col">First seen</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.dataset_id} aria-current={d.dataset_id === chosen ? "true" : undefined}>
                  <th scope="row">
                    <button type="button" className="link" onClick={() => set("d", d.dataset_id)}>
                      {d.dataset_id}
                    </button>
                  </th>
                  <td>{d.versions}</td>
                  <td>
                    <code>{short(d.latest_version, 12)}</code>
                  </td>
                  <td>{when(d.latest_seen)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Query>
      {chosen && (
        <section>
          <h2>Versions of {chosen}</h2>
          <Query query={versions} what="versions" empty="No versions.">
            {(rows) => (
              <>
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Version (case-set hash)</th>
                      <th scope="col">Cases</th>
                      <th scope="col">By split</th>
                      <th scope="col">First seen</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((v) => (
                      <tr key={v.version_id}>
                        <td>
                          <code>{short(v.version_id, 12)}</code>
                        </td>
                        <td>{v.case_count}</td>
                        <td>
                          {Object.entries(v.splits)
                            .map(([split, n]) => `${split} ${n}`)
                            .join(", ")}
                        </td>
                        <td>{when(v.first_seen)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <form className="filters" aria-label="Compare dataset versions" onSubmit={(e) => e.preventDefault()}>
                  {(["from", "to"] as const).map((name) => (
                    <label key={name}>
                      {name === "from" ? "From" : "To"}
                      <select value={params.get(name) ?? ""} onChange={(e) => set(name, e.target.value)}>
                        <option value="">choose</option>
                        {rows.map((v) => (
                          <option key={v.version_id} value={v.version_id}>
                            {short(v.version_id, 12)}
                          </option>
                        ))}
                      </select>
                    </label>
                  ))}
                </form>
              </>
            )}
          </Query>
          {from && to && (
            <Query query={diff} what="the difference">
              {(d) => (
                <dl className="diff">
                  {(["added", "removed", "changed"] as const).map((kind) => (
                    <div key={kind}>
                      <dt>
                        {kind} ({d[kind].length})
                      </dt>
                      <dd>{d[kind].join(", ") || <span className="muted">none</span>}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </Query>
          )}
        </section>
      )}
    </>
  );
}
