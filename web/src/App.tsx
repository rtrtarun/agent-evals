import { NavLink, Outlet, createBrowserRouter, useSearchParams, type RouteObject } from "react-router";
import { useEvaluations } from "./api/client";
import { useEvaluationId, withEvaluation } from "./evaluation";
import { short, when } from "./format";
import { Checks } from "./pages/Checks";
import { Compare } from "./pages/Compare";
import { Datasets } from "./pages/Datasets";
import { Overview } from "./pages/Overview";
import { RunDetail } from "./pages/RunDetail";
import { Runs } from "./pages/Runs";
import { Status } from "./pages/Status";

const NAV = [
  ["/", "Overview"],
  ["/runs", "Runs"],
  ["/compare", "Compare"],
  ["/checks", "Checks"],
  ["/datasets", "Datasets"],
  ["/status", "Status"],
] as const;

function EvaluationPicker() {
  const list = useEvaluations();
  const { eid } = useEvaluationId();
  const [params, setParams] = useSearchParams();
  if (!list.data || list.data.length === 0) return null;
  return (
    <label className="picker">
      Evaluation{" "}
      <select
        value={eid}
        onChange={(event) => {
          const next = new URLSearchParams(params);
          next.set("e", event.target.value);
          setParams(next);
        }}
      >
        {list.data.map((e) => (
          <option key={e.evaluation_id} value={e.evaluation_id}>
            {e.dataset_id} · {e.evaluation_id} · code {short(e.code_sha, 7)}
            {e.dirty ? " (dirty)" : ""} · {when(e.ingested_at)}
          </option>
        ))}
      </select>
    </label>
  );
}

export function Layout() {
  const { eid } = useEvaluationId();
  return (
    <>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="top">
        <span className="brand">Agent evals</span>
        <EvaluationPicker />
        <span className="muted">read-only · tenant local</span>
      </header>
      <div className="frame">
        <nav aria-label="Screens">
          <ul>
            {NAV.map(([path, name]) => (
              <li key={path}>
                <NavLink to={withEvaluation(path, eid)} end={path === "/"}>
                  {name}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <main id="main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </>
  );
}

function NotFound() {
  return (
    <>
      <h1>Not found</h1>
      <p>There is no screen at this address.</p>
    </>
  );
}

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { path: "/", element: <Overview /> },
      { path: "/runs", element: <Runs /> },
      { path: "/runs/:caseId/:version/:runId", element: <RunDetail /> },
      { path: "/compare", element: <Compare /> },
      { path: "/checks", element: <Checks /> },
      { path: "/datasets", element: <Datasets /> },
      { path: "/status", element: <Status /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

export const createRouter = () => createBrowserRouter(routes);
