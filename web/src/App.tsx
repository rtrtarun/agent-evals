import type { ReactNode } from "react";
import {
  Navigate,
  NavLink,
  Outlet,
  createBrowserRouter,
  createHashRouter,
  useLocation,
  useSearchParams,
  type RouteObject,
} from "react-router";
import { ApiError, can, useEvaluations, useMe, useSignOut, useSwitchTenant, type Me } from "./api/client";
import { MutationError } from "./components/States";
import { useEvaluationId, withEvaluation } from "./evaluation";
import { short, when } from "./format";
import { Alerts } from "./pages/Alerts";
import { Audit } from "./pages/Audit";
import { Checks } from "./pages/Checks";
import { Compare } from "./pages/Compare";
import { Datasets } from "./pages/Datasets";
import { DraftDetail } from "./pages/DraftDetail";
import { Drafts } from "./pages/Drafts";
import { Jobs } from "./pages/Jobs";
import { Members } from "./pages/Members";
import { Overview } from "./pages/Overview";
import { ReviewInbox } from "./pages/ReviewInbox";
import { ReviewQueue } from "./pages/ReviewQueue";
import { RunDetail } from "./pages/RunDetail";
import { Runs } from "./pages/Runs";
import { Settings } from "./pages/Settings";
import { SignIn } from "./pages/SignIn";
import { Status } from "./pages/Status";

// [path, name, the action that shows it (null: every role)]. The server refuses anyway.
const NAV: [string, string, string | null][] = [
  ["/", "Overview", null],
  ["/runs", "Runs", null],
  ["/review", "Review queue", null],
  ["/inbox", "Review inbox", null],
  ["/compare", "Compare", null],
  ["/checks", "Checks", null],
  ["/datasets", "Datasets", null],
  ["/drafts", "Drafts", "drafts.read"],
  ["/jobs", "Jobs", "jobs.read"],
  ["/alerts", "Alerts", null],
  ["/audit", "Audit log", "audit.read"],
  ["/members", "Members", "members.manage"],
  ["/settings", "Settings", "keys.manage"],
  ["/status", "Status", null],
];

const shows = (me: Me | undefined, action: string | null) =>
  action === null || (action === "keys.manage" ? settingsVisible(me) : can(me, action));

const settingsVisible = (me: Me | undefined) =>
  ["keys.manage", "integrations.manage", "tenant.export", "tenants.manage"].some((a) => can(me, a));

/** The tenant switcher in the top bar (PL1), for people in more than one tenant. */
function TenantSwitcher({ me }: { me: Me }) {
  const change = useSwitchTenant();
  const current = me.tenants.find((t) => t.tenant_id === me.tenant_id);
  if (me.via !== "session" || me.tenants.length < 2) {
    return (
      <span className="muted">
        tenant {current?.name ?? me.tenant_id} · {me.role}
      </span>
    );
  }
  return (
    <label className="picker">
      Tenant{" "}
      <select value={me.tenant_id ?? ""} onChange={(event) => change.mutate(event.target.value)}>
        {me.tenant_id === null && <option value="">choose…</option>}
        {me.tenants.map((t) => (
          <option key={t.tenant_id} value={t.tenant_id}>
            {t.name} ({t.role})
          </option>
        ))}
      </select>
      <MutationError mutation={change} />
    </label>
  );
}

function Account({ me }: { me: Me }) {
  const signOut = useSignOut();
  if (import.meta.env.VITE_DEMO === "1") return <span className="muted">read-only demo</span>;
  if (me.via !== "session") return <span className="muted">{me.via === "local" ? "local mode" : "API key"}</span>;
  return (
    <span className="account">
      {me.user?.email}{" "}
      <button type="button" className="link" onClick={() => signOut.mutate()}>
        Sign out
      </button>
    </span>
  );
}

/** S9, second step: signed in, but no tenant chosen yet. */
function TenantPicker({ me }: { me: Me }) {
  const choose = useSwitchTenant();
  return (
    <>
      <h1>Choose a tenant</h1>
      {me.tenants.length === 0 ? (
        <p>
          You are not a member of any tenant yet. Ask a tenant admin to add {me.user?.email ?? "you"}, then reload this
          page.
        </p>
      ) : (
        <ul className="choices">
          {me.tenants.map((t) => (
            <li key={t.tenant_id}>
              <button type="button" onClick={() => choose.mutate(t.tenant_id)} disabled={choose.isPending}>
                {t.name}
              </button>{" "}
              <span className="muted">as {t.role}</span>
            </li>
          ))}
        </ul>
      )}
      <MutationError mutation={choose} />
    </>
  );
}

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
  const me = useMe();
  const location = useLocation();
  if (me.error instanceof ApiError && me.error.status === 401) {
    const here = location.pathname + location.search;
    return <Navigate to={`/signin?return_to=${encodeURIComponent(here)}`} replace />;
  }
  if (me.data && me.data.tenant_id === null) return <Shell me={me.data} body={<TenantPicker me={me.data} />} />;
  return <Shell me={me.data} body={<Outlet />} />;
}

function Shell({ me, body }: { me?: Me; body: ReactNode }) {
  const { eid } = useEvaluationId();
  return (
    <>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="top">
        <span className="brand">Agent evals</span>
        {me?.tenant_id !== null && <EvaluationPicker />}
        {me && <TenantSwitcher me={me} />}
        {me && <Account me={me} />}
      </header>
      <div className="frame">
        <nav aria-label="Screens">
          <ul>
            {NAV.filter(([, , action]) => shows(me, action)).map(([path, name]) => (
              <li key={path}>
                <NavLink to={withEvaluation(path, eid)} end={path === "/"}>
                  {name}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <main id="main" tabIndex={-1}>
          {body}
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
  { path: "/signin", element: <SignIn /> },
  {
    element: <Layout />,
    children: [
      { path: "/", element: <Overview /> },
      { path: "/runs", element: <Runs /> },
      { path: "/runs/:caseId/:version/:runId", element: <RunDetail /> },
      { path: "/review", element: <ReviewQueue /> },
      { path: "/inbox", element: <ReviewInbox /> },
      { path: "/compare", element: <Compare /> },
      { path: "/checks", element: <Checks /> },
      { path: "/datasets", element: <Datasets /> },
      { path: "/drafts", element: <Drafts /> },
      { path: "/drafts/:draftId", element: <DraftDetail /> },
      { path: "/jobs", element: <Jobs /> },
      { path: "/alerts", element: <Alerts /> },
      { path: "/audit", element: <Audit /> },
      { path: "/members", element: <Members /> },
      { path: "/settings", element: <Settings /> },
      { path: "/status", element: <Status /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];

// The static demo on GitHub Pages uses hash URLs, because Pages cannot send every path to
// index.html.
export const createRouter = (demo = false) => (demo ? createHashRouter(routes) : createBrowserRouter(routes));
