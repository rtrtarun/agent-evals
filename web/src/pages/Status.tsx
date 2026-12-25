import { useFeatures } from "../api/client";
import { Query } from "../components/States";

const ICON = { built: "✓", "in progress": "◐", design: "◌" } as const;

/** S17: every platform feature, its milestone and whether it is built. */
export function Status() {
  const features = useFeatures();
  return (
    <>
      <h1>Platform status</h1>
      <Query query={features} what="features" empty="No features listed.">
        {(rows) => (
          <table>
            <thead>
              <tr>
                <th scope="col">Id</th>
                <th scope="col">Feature</th>
                <th scope="col">Milestone</th>
                <th scope="col">State</th>
                <th scope="col">Specification</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((f) => (
                <tr key={f.id}>
                  <th scope="row">{f.id}</th>
                  <td>{f.name}</td>
                  <td>{f.milestone}</td>
                  <td>
                    <span className={`badge state-${f.status.replace(" ", "-")}`}>
                      <span aria-hidden="true">{ICON[f.status]} </span>
                      {f.status}
                    </span>
                  </td>
                  <td>
                    <code>{f.spec}</code>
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
