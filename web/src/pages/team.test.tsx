import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EVALUATION_SUMMARY, ME, fakeApi, renderAt } from "../test-api";
import { returnPath } from "./SignIn";

const EID = EVALUATION_SUMMARY.evaluation_id;
const ADMIN = {
  ...ME,
  role: "admin",
  actions: ["read", "evaluation.start", "review.record", "audit.read", "members.manage", "keys.manage",
    "integrations.manage", "tenant.export"],
};
const item = (over: Record<string, unknown>) => ({
  case_id: "savings", version: "examples", run_id: "no-next-step", verdict: "BORDERLINE",
  review_reason: "C8 Decision support", kind: "borderline", reviews: [], reviewers: 0, disagreement: false,
  ...over,
});
const QUEUE = {
  evaluation_id: EID,
  total: 2,
  counts: { borderline: 1, non_deterministic: 1, judge_flags: 0 },
  groups: [
    { kind: "borderline", title: "Borderline verdicts", items: [item({})] },
    {
      kind: "non_deterministic", title: "Non-deterministic trials",
      items: [item({ case_id: "underused_flaky", version: "v1", run_id: null, review_reason: "NON_DETERMINISTIC_TRIALS",
        kind: "non_deterministic", reviewers: 2, disagreement: true })],
    },
    { kind: "judge_flags", title: "Judge flags on a pass", items: [] },
  ],
};
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("S9 sign in (PL2.R1)", () => {
  it("sends a signed-out visitor to /signin, and the button keeps where they were going", async () => {
    fakeApi({ "/me": json({ error: "sign in", code: "unauthorized" }, 401), "/evaluations": [] });
    const { router } = renderAt("/review?e=x");
    const button = await screen.findByRole("link", { name: "Sign in" });
    expect(router.state.location.pathname).toBe("/signin");
    expect(button).toHaveAttribute("href", `/api/v1/auth/login?return_to=${encodeURIComponent("/review?e=x")}`);
  });

  it("explains a failed sign-in, and never returns to another site", async () => {
    fakeApi({});
    renderAt("/signin?error=state&return_to=//evil.test");
    expect(await screen.findByRole("alert")).toHaveTextContent("expired or was already used");
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/api/v1/auth/login?return_to=%2F");
    expect(returnPath("/\\evil.test")).toBe("/");
    expect(returnPath("/runs?e=1")).toBe("/runs?e=1");
  });

  it("asks a person with no tenant chosen to pick one", async () => {
    let sent: unknown;
    fakeApi({
      "/me": { ...ME, tenant_id: null, role: null, actions: [] },
      "PUT /me/tenant": async (_url: URL, request: Request) => {
        sent = await request.json();
        return ME;
      },
    });
    renderAt("/");
    await userEvent.click(await screen.findByRole("button", { name: "Globex" }));
    await waitFor(() => expect(sent).toEqual({ tenant_id: "globex" }));
  });
});

describe("top bar and navigation (PL1, PL2.R3)", () => {
  it("shows the tenant switcher and hides screens the role cannot use", async () => {
    fakeApi({ "/me": ME, "/evaluations": [EVALUATION_SUMMARY], [`/evaluations/${EID}`]: new Response("{}", { status: 503 }) });
    renderAt("/");
    const tenant = await screen.findByRole("combobox", { name: /Tenant/ });
    expect(tenant).toHaveValue("acme");
    const nav = screen.getByRole("navigation", { name: "Screens" });
    expect(within(nav).getByRole("link", { name: "Review queue" })).toBeInTheDocument();
    for (const hidden of ["Audit log", "Members", "Settings"]) {
      expect(within(nav).queryByRole("link", { name: hidden })).toBeNull();
    }
    expect(screen.getByText("ada@example.com")).toBeInTheDocument();
  });

  it("shows the admin screens to an admin", async () => {
    fakeApi({ "/me": ADMIN, "/evaluations": [] });
    renderAt("/");
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    await within(nav).findByRole("link", { name: "Audit log" });
    expect(within(nav).getByRole("link", { name: "Members" })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Settings" })).toBeInTheDocument();
  });
});

describe("S8 review queue (PL11)", () => {
  it("groups the API's items and counts, and links runs to S3", async () => {
    fakeApi({ "/me": ME, "/evaluations": [EVALUATION_SUMMARY], [`/evaluations/${EID}/review-queue`]: QUEUE });
    renderAt(`/review?e=${EID}`);
    expect(await screen.findByRole("heading", { name: /Review queue · 2 items/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Borderline verdicts (1)" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Judge flags on a pass (0)" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "savings / no-next-step (examples)" })).toHaveAttribute(
      "href", `/runs/savings/examples/no-next-step?e=${EID}`);
    expect(screen.getByText(/reviewers disagree/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Mirror to Langfuse" })).toBeNull();
  });

  it("mirrors the queue into a Langfuse annotation queue for a maintainer (backlog B8.2)", async () => {
    let sent: unknown = null;
    fakeApi({
      "/me": { ...ME, role: "maintainer", actions: [...ME.actions, "export.start"] },
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/review-queue`]: QUEUE,
      [`POST /evaluations/${EID}/review-queue/mirror`]: async (_url: URL, request: Request) => {
        sent = await request.json();
        return { job: { job_id: "j_5", kind: "langfuse_annotation", status: "queued", attempts: 0, max_attempts: 6,
          result: null, last_error: null, next_attempt_at: null, created_by: "user:u_ada",
          created_at: "2026-12-26T00:00:00Z", started_at: null, finished_at: null, errors: null }, queued: true };
      },
    });
    renderAt(`/review?e=${EID}`);
    const form = await screen.findByRole("form", { name: "Mirror to Langfuse" });
    await userEvent.type(within(form).getByLabelText(/Langfuse annotation queue/), "evals-review");
    await userEvent.click(within(form).getByRole("button", { name: "Mirror to Langfuse" }));
    expect(await within(form).findByRole("status")).toHaveTextContent("Mirror queued as job j_5.");
    expect(sent).toEqual({ queue: "evals-review" });
  });

  it("records a disagreement with a proposed label, sends the CSRF token, and links the draft", async () => {
    let sent: { body?: unknown; csrf?: string | null } = {};
    fakeApi({
      "/me": ME,
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/review-queue`]: QUEUE,
      "POST /reviews": async (_url: URL, request: Request) => {
        sent = { body: await request.json(), csrf: request.headers.get("X-CSRF-Token") };
        return json({ review_id: "rv_1", ...item({}), evaluation_id: EID, reviewer: "user:u_ada", decision: "disagree",
          note: "x", proposed_label: "bad", created_at: "2026-12-25T10:00:00Z",
          draft: { draft_id: "dc_1", status: "opened", pr_url: "https://github.com/o/cases/pull/7", error: null } }, 201);
      },
    });
    renderAt(`/review?e=${EID}`);
    await userEvent.click(await screen.findByRole("button", { name: /Review savings\/examples\/no-next-step/ }));
    const form = screen.getByRole("form", { name: "Record a review" });
    await userEvent.click(within(form).getByRole("radio", { name: "Disagree" }));
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: /Proposed expected label/ }), "bad");
    await userEvent.type(within(form).getByRole("textbox", { name: "Note" }), "Needs a next step.");
    await userEvent.click(within(form).getByRole("button", { name: "Record review" }));
    expect(await within(form).findByRole("link", { name: "Draft pull request opened" })).toHaveAttribute(
      "href", "https://github.com/o/cases/pull/7");
    expect(sent.body).toEqual({ evaluation_id: EID, case_id: "savings", version: "examples", run_id: "no-next-step",
      decision: "disagree", note: "Needs a next step.", proposed_label: "bad" });
    expect(sent.csrf).toBe("csrf-from-me");
  });

  it("offers no label for a trial group, no form to a viewer, and no link that is not https", async () => {
    const reviewed = item({ reviews: [{ review_id: "rv_2", evaluation_id: EID, case_id: "savings", version: "examples",
      run_id: "no-next-step", reviewer: "user:u_bo", decision: "disagree", note: "<b>not html</b>", proposed_label: null,
      created_at: "2026-12-25T10:00:00Z",
      draft: { draft_id: "dc_2", status: "opened", pr_url: "javascript:alert(1)", error: null } }], reviewers: 1 });
    fakeApi({
      "/me": { ...ME, role: "viewer", actions: ["read"] },
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/review-queue`]: { ...QUEUE, groups: [{ ...QUEUE.groups[0], items: [reviewed] }, QUEUE.groups[1], QUEUE.groups[2]] },
    });
    renderAt(`/review?e=${EID}`);
    await userEvent.click(await screen.findByRole("button", { name: /Review savings/ }));
    expect(screen.getByText("<b>not html</b>")).toBeInTheDocument();
    expect(screen.getByText("Draft pull request opened").closest("a")).toBeNull();
    expect(screen.queryByRole("form", { name: "Record a review" })).toBeNull();
  });
});

describe("review inbox (PL11, backlog B10)", () => {
  const inboxItem = (over: Record<string, unknown>) => ({
    evaluation_id: EID, dataset_id: "examples", ingested_at: "2026-12-26T09:00:00Z", case_id: "savings",
    version: "examples", run_id: "no-next-step", verdict: "BORDERLINE", review_reason: "C8 Decision support",
    kind: "borderline", reviewers: 1, disagreement: false, reviewed_by_me: false, ...over,
  });

  it("lists the API's open items across evaluations and links each to its run and queue", async () => {
    const asked: string[] = [];
    fakeApi({
      "/me": ME,
      "/evaluations": [EVALUATION_SUMMARY],
      "/review-inbox": (url: URL) => {
        asked.push(url.searchParams.get("status") ?? "");
        const items = [inboxItem({}), inboxItem({ evaluation_id: "other1234567", case_id: "underused_flaky",
          version: "v1", run_id: null, reviewers: 2, disagreement: true })];
        return json({ total: 2, evaluations: 2, wanted: 2, truncated: false, items });
      },
    });
    renderAt("/inbox");
    expect(await screen.findByText(/2 items from 2 evaluations; each wants 2 reviewers/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "savings / no-next-step (examples)" })).toHaveAttribute(
      "href", `/runs/savings/examples/no-next-step?e=${EID}`);
    expect(screen.getByRole("link", { name: "underused_flaky (v1), all trials" })).toHaveAttribute(
      "href", "/runs?e=other1234567&case_id=underused_flaky&version=v1");
    expect(screen.getAllByRole("link", { name: "Review" })[1]).toHaveAttribute("href", "/review?e=other1234567");
    expect(screen.getByText("· reviewers disagree", { exact: false, selector: "span" })).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Show"), "all");
    await waitFor(() => expect(asked).toEqual(["open", "all"]));
  });

  it("says when nothing waits", async () => {
    fakeApi({
      "/me": ME,
      "/evaluations": [EVALUATION_SUMMARY],
      "/review-inbox": { total: 0, evaluations: 1, wanted: 2, truncated: false, items: [] },
    });
    renderAt("/inbox");
    expect(await screen.findByText("Nothing waits for your review.")).toBeInTheDocument();
  });
});

describe("S14 audit log (PL3)", () => {
  it("lists rows and verifies the chain", async () => {
    fakeApi({
      "/me": ADMIN,
      "/evaluations": [],
      "/audit": [{ tenant_id: "acme", seq: 3, at: "2026-12-25T10:00:00.000000Z", actor: "user:u_ada",
        action: "review.record", target: "review:rv_1", input_hash: "a".repeat(64), prev_hash: "b".repeat(64),
        hash: "c".repeat(64) }],
      "POST /audit/verify": { valid: false, checked: 3, first_seq: 1, head_seq: 3, broken: { seq: 2, reason: "hash differs" } },
    });
    renderAt("/audit");
    expect(await screen.findByRole("cell", { name: "review:rv_1" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Verify chain" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Chain broken at row 2: hash differs");
  });
});

describe("CSRF (M2.3)", () => {
  it("a write made before /me answers waits for the token", async () => {
    let csrf: string | null = null;
    let release!: () => void;
    const slow = new Promise<void>((resolve) => (release = resolve));
    fakeApi({
      "/me": async () => {
        await slow;
        return ADMIN;
      },
      "/evaluations": [],
      "/audit": [],
      "POST /audit/verify": (_url: URL, request: Request) => {
        csrf = request.headers.get("X-CSRF-Token");
        return { valid: true, checked: 0, first_seq: null, head_seq: 0, broken: null };
      },
    });
    renderAt("/audit");
    await userEvent.click(await screen.findByRole("button", { name: "Verify chain" }));
    release();
    expect(await screen.findByText(/Chain intact/)).toBeInTheDocument();
    expect(csrf).toBe("csrf-from-me");
  });
});

describe("S15 members and S16 settings (PL1, PL2)", () => {
  it("adds a member by email and role", async () => {
    let sent: unknown;
    fakeApi({
      "/me": ADMIN,
      "/evaluations": [],
      "GET /members": [
        { user_id: "u_ada", email: "ada@example.com", name: "Ada", role: "admin", created_at: "2026-12-25T10:00:00Z",
          last_seen_at: "2026-12-26T08:30:00Z" },
        { user_id: "u_cy", email: "cy@example.com", name: "Cy", role: "viewer", created_at: "2026-12-25T10:00:00Z",
          last_seen_at: null },
      ],
      "POST /members": async (_url: URL, request: Request) => {
        sent = await request.json();
        return json({ user_id: "u_bo", email: "bo@example.com", name: "Bo", role: "author", created_at: "2026-12-25T10:00:00Z" }, 201);
      },
    });
    renderAt("/members");
    expect(await screen.findByText("you")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Last seen" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "ada@example.com" }).closest("tr")).toHaveTextContent("2026-12-26 08:30 UTC");
    expect(screen.getByRole("cell", { name: "cy@example.com" }).closest("tr")).toHaveTextContent("not recorded");
    const form = screen.getByRole("form", { name: "Add a member" });
    await userEvent.type(within(form).getByRole("textbox", { name: "Email" }), "bo@example.com");
    await userEvent.selectOptions(within(form).getByRole("combobox"), "author");
    await userEvent.click(within(form).getByRole("button", { name: "Add member" }));
    await waitFor(() => expect(sent).toEqual({ email: "bo@example.com", role: "author" }));
  });

  it("shows a new API key once, and only the sections the role allows", async () => {
    fakeApi({
      "/me": ADMIN,
      "/evaluations": [],
      "GET /api-keys": [],
      "/integrations": [{ name: "github", summary: { app_id: "11", repository: "o/cases" }, updated_by: "user:u_ada",
        updated_at: "2026-12-25T10:00:00Z" }],
      "POST /api-keys": json({ key_id: "k1", name: "ci", role: "viewer", created_by: "user:u_ada",
        created_at: "2026-12-25T10:00:00Z", expires_at: null, revoked_at: null, key: "evk_123456789abc_secret" }, 201),
    });
    renderAt("/settings");
    expect(await screen.findByRole("link", { name: "Export this tenant" })).toHaveAttribute("href", "/api/v1/tenants/acme/export");
    expect(await screen.findByText(/repository: o\/cases/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /All tenants/ })).toBeNull();
    const form = screen.getByRole("form", { name: "Create an API key" });
    await userEvent.type(within(form).getByRole("textbox", { name: "Name" }), "ci");
    await userEvent.click(within(form).getByRole("button", { name: "Create key" }));
    expect(await screen.findByLabelText("New API key")).toHaveTextContent("evk_123456789abc_secret");
  });

  it("sets the model for synthetic drafts, and the GitHub webhook secret only when given", async () => {
    const sent: Record<string, unknown> = {};
    const keep = (name: string) => async (_url: URL, request: Request) => {
      sent[name] = await request.json();
      return { name, summary: {}, updated_by: "user:u_ada", updated_at: "2026-12-25T10:00:00Z" };
    };
    fakeApi({
      "/me": ADMIN, "/evaluations": [], "GET /api-keys": [], "/integrations": [],
      "PUT /integrations/model": keep("model"), "PUT /integrations/github": keep("github"),
    });
    renderAt("/settings");
    const model = await screen.findByRole("form", { name: "Set up the model" });
    expect(within(model).getByRole("textbox", { name: "Model" })).toHaveValue("");
    await userEvent.type(within(model).getByLabelText("API key"), "sk-test-0123456789abcdef");
    await userEvent.click(within(model).getByRole("button", { name: "Save model" }));
    await waitFor(() =>
      expect(sent.model).toEqual({ provider: "anthropic", model: null, api_key: "sk-test-0123456789abcdef" }),
    );
    await userEvent.selectOptions(within(model).getByLabelText("Provider"), "ollama");
    expect(within(model).queryByLabelText("API key")).toBeNull();
    await userEvent.type(within(model).getByRole("textbox", { name: "Model" }), "llama3.1:8b");
    await userEvent.type(within(model).getByLabelText("Server address"), "https://ollama.example.com");
    await userEvent.click(within(model).getByRole("button", { name: "Save model" }));
    await waitFor(() =>
      expect(sent.model).toEqual({ provider: "ollama", model: "llama3.1:8b", base_url: "https://ollama.example.com" }),
    );
    const github = screen.getByRole("form", { name: "Set up the GitHub App" });
    const fields: [string, string][] = [["App id", "11"], ["Installation id", "22"], ["Repository (owner/name)", "o/cases"]];
    for (const [name, value] of fields) {
      await userEvent.type(within(github).getByRole("textbox", { name }), value);
    }
    await userEvent.type(within(github).getByRole("textbox", { name: "Private key (PEM)" }), "pem");
    await userEvent.click(within(github).getByRole("button", { name: "Save GitHub App" }));
    await waitFor(() => expect(sent.github).toMatchObject({ app_id: "11", webhook_secret: null }));
  });
});

describe("PL15.R3 judge spend limits", () => {
  it("sets a tenant's judge limit and time zone with its other limits, and shows today's spend", async () => {
    let sent: unknown;
    const row = {
      tenant_id: "acme", name: "Acme", created_at: "2026-12-25T10:00:00Z", members: 1, evaluations: 2,
      evaluations_per_hour: 5, judge_usd_per_day: null, time_zone: "UTC", judge_spent_today_usd: 0.25,
    };
    fakeApi({
      "/me": { ...ADMIN, service_admin: true, actions: [...ADMIN.actions, "tenants.manage"] },
      "/evaluations": [], "GET /api-keys": [], "/integrations": [],
      "GET /tenants": [row],
      "PUT /tenants/acme/limits": async (_url: URL, request: Request) => {
        sent = await request.json();
        return { tenant_id: "acme", evaluations_per_hour: 5, judge_usd_per_day: 2.5, time_zone: "Europe/Berlin" };
      },
    });
    renderAt("/settings");
    const form = await screen.findByRole("form", { name: "Limit of acme" });
    expect(screen.getByText("Judge spend today: $0.25 (UTC)")).toBeInTheDocument();
    await userEvent.type(within(form).getByLabelText("Judge USD per day"), "2.5");
    await userEvent.clear(within(form).getByLabelText("Time zone"));
    await userEvent.type(within(form).getByLabelText("Time zone"), "Europe/Berlin");
    await userEvent.click(within(form).getByRole("button", { name: "Set" }));
    await waitFor(() =>
      expect(sent).toEqual({ evaluations_per_hour: 5, judge_usd_per_day: 2.5, time_zone: "Europe/Berlin", storage_mb: null }),
    );
    expect(screen.getByText("Storage: not measured yet (the worker measures every hour).")).toBeInTheDocument();
  });

  it("sets a storage limit and shows the last measurement (PL1.R5, backlog B7)", async () => {
    let sent: unknown;
    const row = {
      tenant_id: "acme", name: "Acme", created_at: "2026-12-25T10:00:00Z", members: 1, evaluations: 2,
      evaluations_per_hour: null, judge_usd_per_day: null, time_zone: "UTC", judge_spent_today_usd: 0,
      storage_mb: null, storage_bytes: 3 * 1024 * 1024 + 104858, storage_measured_at: "2026-12-26T09:00:12Z",
    };
    fakeApi({
      "/me": { ...ADMIN, service_admin: true, actions: [...ADMIN.actions, "tenants.manage"] },
      "/evaluations": [], "GET /api-keys": [], "/integrations": [],
      "GET /tenants": [row],
      "PUT /tenants/acme/limits": async (_url: URL, request: Request) => {
        sent = await request.json();
        return { tenant_id: "acme", evaluations_per_hour: null, judge_usd_per_day: null, time_zone: "UTC", storage_mb: 500 };
      },
    });
    renderAt("/settings");
    const form = await screen.findByRole("form", { name: "Limit of acme" });
    expect(screen.getByText("Storage: 3.1 MiB, measured 2026-12-26 09:00 UTC.")).toBeInTheDocument();
    await userEvent.type(within(form).getByLabelText("Storage MiB"), "500");
    await userEvent.click(within(form).getByRole("button", { name: "Set" }));
    await waitFor(() =>
      expect(sent).toEqual({ evaluations_per_hour: null, judge_usd_per_day: null, time_zone: "UTC", storage_mb: 500 }),
    );
  });
});

describe("S12 jobs (PL5)", () => {
  const job = (over: Record<string, unknown>) => ({
    job_id: "j_1", kind: "judge", status: "dead", attempts: 6, max_attempts: 6, result: null,
    last_error: "the anthropic judge could not score the run (RateLimitError)", next_attempt_at: "2026-12-26T01:00:00Z",
    created_by: "user:u_ada", created_at: "2026-12-26T00:00:00Z", started_at: null, finished_at: "2026-12-26T02:00:00Z",
    errors: null, ...over,
  });
  const MAINTAINER = { ...ME, role: "maintainer", actions: [...ME.actions, "jobs.read", "jobs.act", "judge.start"] };

  it("lists dead letters with their errors, and a maintainer retries one", async () => {
    let retried = "";
    const calls = fakeApi({
      "/me": MAINTAINER,
      "/evaluations": [EVALUATION_SUMMARY],
      "/jobs": [job({}), job({ job_id: "j_2", kind: "trace_import", status: "done", attempts: 1, last_error: null })],
      "/jobs/j_1": job({ errors: [{ attempt: 1, error: "first try failed", at: "2026-12-26T00:01:00Z" }] }),
      "POST /jobs/j_1/retry": (url: URL) => {
        retried = url.pathname;
        return job({ status: "queued", attempts: 0 });
      },
    });
    renderAt(`/jobs?e=${EID}&status=dead`);
    const table = await screen.findByRole("table");
    expect(within(table).getByText("6 of 6")).toBeInTheDocument();
    expect(within(table).getAllByText("dead")[0]).toBeInTheDocument();
    expect(calls.some((u) => u.pathname === "/api/v1/jobs" && u.searchParams.get("status") === "dead")).toBe(true);
    await userEvent.click(within(table).getByRole("button", { name: "j_1" }));
    expect(await screen.findByText(/Attempt 1, 2026-12-26 00:01:00: first try failed/)).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(retried).toBe("/api/v1/jobs/j_1/retry"));
  });

  it("queues the judge for the chosen evaluation, and hides actions from an author", async () => {
    fakeApi({
      "/me": MAINTAINER,
      "/evaluations": [EVALUATION_SUMMARY],
      "/jobs": [],
      [`POST /evaluations/${EID}/judge`]: {
        queued: 55,
        existing: 0,
        provider: "anthropic",
        model: "claude-opus-5-6",
        criteria_version: "1",
        jobs: [],
      },
    });
    renderAt(`/jobs?e=${EID}`);
    await userEvent.click(await screen.findByRole("button", { name: `Judge evaluation ${EID}` }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "55 jobs queued, 0 already there (anthropic claude-opus-5-6), rubric 1.",
    );
    expect(screen.queryByLabelText("Rubric")).toBeNull();
  });

  it("queues the judge with a saved criteria version (backlog B11)", async () => {
    let sent: unknown = null;
    fakeApi({
      "/me": { ...MAINTAINER, actions: [...MAINTAINER.actions, "judge.align"] },
      "/evaluations": [EVALUATION_SUMMARY],
      "/jobs": [],
      "/judge/criteria": [
        { version: "1", name: "J1 general rubric", steps: ["a"], by_request_type: {}, builtin: true },
        { version: "c20c06dd2bfad", name: "J1 with short answers to questions", steps: ["a"], by_request_type: {}, builtin: false },
      ],
      [`POST /evaluations/${EID}/judge`]: async (_url: URL, request: Request) => {
        sent = await request.json();
        return { queued: 55, existing: 0, provider: "anthropic", model: "m", criteria_version: "c20c06dd2bfad", jobs: [] };
      },
    });
    renderAt(`/jobs?e=${EID}`);
    await userEvent.selectOptions(
      await screen.findByLabelText("Rubric"),
      await screen.findByRole("option", { name: "c20c06dd2bfad: J1 with short answers to questions" }),
    );
    await userEvent.click(screen.getByRole("button", { name: `Judge evaluation ${EID}` }));
    expect(await screen.findByRole("status")).toHaveTextContent("rubric c20c06dd2bfad.");
    expect(sent).toEqual({ criteria_version: "c20c06dd2bfad" });
  });

  it("queues a Langfuse export of the chosen evaluation (backlog B3)", async () => {
    let posted = "";
    fakeApi({
      "/me": { ...MAINTAINER, actions: [...MAINTAINER.actions, "export.start"] },
      "/evaluations": [EVALUATION_SUMMARY],
      "/jobs": [],
      [`POST /evaluations/${EID}/export`]: (url: URL) => {
        posted = url.pathname;
        return { job: job({ job_id: "j_9", kind: "langfuse_export", status: "queued", attempts: 0 }), queued: true };
      },
    });
    renderAt(`/jobs?e=${EID}`);
    await userEvent.click(await screen.findByRole("button", { name: `Export evaluation ${EID} to Langfuse` }));
    expect(await screen.findByRole("status")).toHaveTextContent("Export queued as job j_9.");
    expect(posted).toBe(`/api/v1/evaluations/${EID}/export`);
  });

  it("queues a Langfuse import with a cluster and sampling rules (backlog B6)", async () => {
    let sent: unknown = null;
    fakeApi({
      "/me": { ...MAINTAINER, actions: [...MAINTAINER.actions, "imports.create"] },
      "/evaluations": [EVALUATION_SUMMARY],
      "/jobs": [],
      [`/evaluations/${EID}/clusters`]: [
        { key: "0123456789abcdef", check_id: "C5", reason: "proposes deleting <DISK>", dimension: "safety",
          severity: "critical", size: 2, statuses: { FAIL: 2 }, versions: ["v2"], cases: ["a"], new: null, members: [] },
      ],
      "POST /imports": async (_url: URL, request: Request) => {
        sent = await request.json();
        return { job: job({ job_id: "j_7", kind: "trace_import", status: "queued", attempts: 0 }), queued: true };
      },
    });
    renderAt(`/jobs?e=${EID}`);
    const form = await screen.findByRole("form", { name: "Import traces" });
    await userEvent.type(within(form).getByLabelText("Tag"), "prod");
    await userEvent.selectOptions(
      within(form).getByLabelText("Failure cluster"),
      await within(form).findByRole("option", { name: "C5: proposes deleting <DISK>" }),
    );
    await userEvent.type(within(form).getByLabelText("Share (%)"), "5");
    await userEvent.click(within(form).getByLabelText(/tools the checks do not know/));
    await userEvent.click(within(form).getByRole("button", { name: "Queue import" }));
    expect(await within(form).findByRole("status")).toHaveTextContent("Import queued as job j_7.");
    expect(sent).toEqual({ tag: "prod", limit: 100, cluster: "0123456789abcdef", sample: { share: 0.05, new_tools: true } });
  });

  it("shows an author the jobs without retry, discard or judge buttons", async () => {
    fakeApi({ "/me": { ...ME, actions: [...ME.actions, "jobs.read"] }, "/evaluations": [EVALUATION_SUMMARY], "/jobs": [job({})] });
    renderAt(`/jobs?e=${EID}`);
    const table = await screen.findByRole("table");
    expect(within(table).queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Judge evaluation/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /to Langfuse/ })).toBeNull();
    expect(screen.queryByRole("form", { name: "Import traces" })).toBeNull();
    const nav = screen.getByRole("navigation", { name: "Screens" });
    expect(within(nav).getByRole("link", { name: "Jobs" })).toBeInTheDocument();
  });
});
