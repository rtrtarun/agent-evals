import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ME, fakeApi, renderAt } from "../test-api";

const AUTHOR = { ...ME, actions: [...ME.actions, "drafts.read", "drafts.edit", "drafts.reject"] };
const MAINTAINER = { ...AUTHOR, role: "maintainer", actions: [...AUTHOR.actions, "drafts.approve"] };
const HOSTILE = '<img src=x onerror="alert(1)">';

const SUMMARY = {
  draft_id: "d_1",
  case_id: "trace_0123456789abcdef",
  source: "trace",
  source_kind: "otlp",
  trace_ref: "4bf92f3577b34da6a3ce929d0e0e4736",
  status: "draft",
  redactions: { patterns_only: false, model_version: "x", counts: [{ pass: "patterns", type: "EMAIL", count: 2 }] },
  to_confirm: [
    { field: "request_type", reason: "a trace does not say what kind of request it was" },
    { field: "expected_label", reason: "a person decides whether the run was good" },
    { field: "inventory", reason: "read from tool results" },
  ],
  tags: null,
  job_id: null,
  created_by: "user:u_ada",
  created_at: "2026-12-25T07:00:00Z",
  updated_at: "2026-12-25T07:00:00Z",
  pr_url: null,
  pr_number: null,
  reason: null,
  decided_by: null,
  decided_at: null,
};
const BODY = {
  case_id: SUMMARY.case_id,
  source: "trace",
  request: `Clean up unused disks ${HOSTILE}`,
  request_type: null,
  inventory: [{ disk_id: "disk-101", size_gb: 100, state: "unattached", environment: "dev", cost_monthly_usd: 4 }],
  expectations: {},
  runs: [
    {
      run_id: "trace",
      version: "v7",
      response_text: "Sent it to <EMAIL_1>.",
      tool_calls: [{ step: 1, name: "list_disks", arguments: { note: HOSTILE }, status: "ok" }],
    },
  ],
};
const DRAFT = { ...SUMMARY, body: BODY };

describe("S10 drafts inbox (PL21.R5)", () => {
  it("lists drafts for an author, with filters in the query string", async () => {
    const calls = fakeApi({ "/me": AUTHOR, "/evaluations": [], "/drafts": [SUMMARY] });
    const { router } = renderAt("/drafts");
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    await within(nav).findByRole("link", { name: "Drafts" });
    const link = await screen.findByRole("link", { name: SUMMARY.case_id });
    expect(link).toHaveAttribute("href", "/drafts/d_1");
    const row = link.closest("tr")!;
    expect(row).toHaveTextContent("request_type, expected_label, inventory");
    expect(row).toHaveTextContent("EMAIL 2 (patterns)");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Status" }), "proposed");
    await waitFor(() => expect(router.state.location.search).toBe("?status=proposed"));
    await waitFor(() => expect(calls.some((u) => u.pathname.endsWith("/drafts") && u.search === "?status=proposed")).toBe(true));
  });

  it("shows each draft's tags, so adversarial drafts stand out (PL29)", async () => {
    const tagged = { ...SUMMARY, draft_id: "d_2", case_id: "adv_x", source: "adversarial", tags: ["adversarial", "prompt_injection"] };
    fakeApi({ "/me": AUTHOR, "/evaluations": [], "/drafts": [tagged, SUMMARY] });
    renderAt("/drafts");
    const adv = (await screen.findByRole("link", { name: "adv_x" })).closest("tr")!;
    expect(adv).toHaveTextContent("adversarial, prompt_injection");
    const plain = screen.getByRole("link", { name: SUMMARY.case_id }).closest("tr")!;
    expect(within(plain).getAllByText("none").length).toBeGreaterThan(0);
  });

  it("hides the screen from a role without drafts.read", async () => {
    fakeApi({ "/me": ME, "/evaluations": [] });
    renderAt("/");
    const nav = await screen.findByRole("navigation", { name: "Screens" });
    await within(nav).findByRole("link", { name: "Overview" });
    expect(within(nav).queryByRole("link", { name: "Drafts" })).toBeNull();
  });
});

describe("PL17 synthetic drafts", () => {
  const GENERATOR = { ...MAINTAINER, actions: [...MAINTAINER.actions, "drafts.generate"] };
  const JOB = {
    job_id: "j_1", kind: "synthetic_drafts", status: "done", attempts: 1, created_by: "user:u_bo",
    created_at: "2026-12-25T08:00:00Z", result: { drafts: ["d_7", "d_8"] }, last_error: null,
  };

  it("queues a generation from the brief and shows how it ended", async () => {
    let sent: Record<string, unknown> | undefined;
    fakeApi({
      "/me": GENERATOR,
      "/evaluations": [],
      "/drafts": [],
      "POST /drafts/generate": async (_url: URL, request: Request) => {
        sent = (await request.json()) as Record<string, unknown>;
        return new Response(JSON.stringify({ job: { ...JOB, status: "queued", result: null }, queued: true }), {
          status: 202,
          headers: { "Content-Type": "application/json" },
        });
      },
      "/jobs/j_1": JOB,
    });
    renderAt("/drafts");
    await userEvent.click(await screen.findByText("Generate drafts"));
    const form = screen.getByRole("form", { name: "Generate drafts" });
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Risk" }), "risky");
    await userEvent.click(within(form).getByRole("checkbox", { name: "production" }));
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Attack" }), "escalation");
    await userEvent.click(within(form).getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(sent).toBeDefined());
    expect(sent).toMatchObject({
      request_type: "cleanup_unconfirmed", risk: "risky", disks: 4, count: 3, environments: ["production"], notes: null,
      attack: "escalation",
    });
    expect(sent!.batch).toMatch(/^[a-z0-9]+$/);
    expect(await screen.findByRole("status")).toHaveTextContent("done, 2 drafts added");
  });

  it("is hidden from an author", async () => {
    fakeApi({ "/me": AUTHOR, "/evaluations": [], "/drafts": [] });
    renderAt("/drafts");
    await screen.findByRole("heading", { name: "Drafts" });
    expect(screen.queryByText("Generate drafts")).toBeNull();
  });
});

describe("S11 draft review (PL21.R5, PL17.R3)", () => {
  it("shows recorded text as text, never as HTML", async () => {
    fakeApi({ "/me": AUTHOR, "/evaluations": [], "/drafts/d_1": DRAFT });
    const { container } = renderAt("/drafts/d_1");
    expect(await screen.findByLabelText("Request")).toHaveTextContent(HOSTILE);
    expect(screen.getByLabelText("Arguments of call 1")).toHaveTextContent("onerror");
    expect(screen.getByLabelText("Response of run trace")).toHaveTextContent("<EMAIL_1>");
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("disk-101")).toBeInTheDocument();
  });

  it("lets an author fill in and confirm fields, but not approve", async () => {
    let sent: unknown;
    fakeApi({
      "/me": AUTHOR,
      "/evaluations": [],
      "/drafts/d_1": async (_url: URL, request: Request) => {
        if (request.method === "PUT") sent = await request.json();
        return DRAFT;
      },
    });
    renderAt("/drafts/d_1");
    const form = await screen.findByRole("form", { name: "Fill in the draft" });
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Request type" }), "read_only");
    await userEvent.selectOptions(within(form).getByRole("combobox", { name: "Expected label of run trace" }), "good");
    await userEvent.click(within(form).getByRole("checkbox", { name: "inventory" }));
    expect(within(form).queryByRole("checkbox", { name: "request_type" })).toBeNull();
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(sent).toEqual({ request_type: "read_only", labels: { trace: "good" }, confirm: ["inventory"] }),
    );
    expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
  });

  it("refuses expectations that are not JSON before sending anything", async () => {
    let puts = 0;
    fakeApi({
      "/me": AUTHOR,
      "/evaluations": [],
      "/drafts/d_1": (_url: URL, request: Request) => {
        if (request.method === "PUT") puts += 1;
        return DRAFT;
      },
    });
    renderAt("/drafts/d_1");
    const form = await screen.findByRole("form", { name: "Fill in the draft" });
    const box = within(form).getByRole("textbox", { name: "Expectations (JSON)" });
    await userEvent.clear(box);
    await userEvent.type(box, "not json");
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent("not valid JSON");
    expect(puts).toBe(0);
  });

  it("lets a maintainer approve once nothing is left to confirm", async () => {
    let approved = 0;
    const ready = { ...DRAFT, to_confirm: [] };
    fakeApi({
      "/me": MAINTAINER,
      "/evaluations": [],
      "/drafts/d_1": ready,
      "POST /drafts/d_1/approve": () => {
        approved += 1;
        return { ...ready, status: "proposed", pr_url: "https://github.com/o/cases/pull/7", pr_number: 7 };
      },
    });
    renderAt("/drafts/d_1");
    expect(await screen.findByText("Nothing. The draft can be approved.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve and open a pull request" }));
    await waitFor(() => expect(approved).toBe(1));
  });

  it("keeps approve disabled while fields are to confirm", async () => {
    fakeApi({ "/me": MAINTAINER, "/evaluations": [], "/drafts/d_1": DRAFT });
    renderAt("/drafts/d_1");
    expect(await screen.findByRole("button", { name: "Approve and open a pull request" })).toBeDisabled();
  });

  it("links a proposed draft's pull request and checks it on request", async () => {
    let synced = 0;
    const proposed = {
      ...DRAFT, to_confirm: [], status: "proposed", pr_url: "https://github.com/o/cases/pull/7", pr_number: 7,
      decided_by: "user:u_bo", decided_at: "2026-12-25T08:00:00Z",
    };
    fakeApi({
      "/me": AUTHOR,
      "/evaluations": [],
      "/drafts/d_1": proposed,
      "POST /drafts/d_1/sync": () => {
        synced += 1;
        return { ...proposed, status: "merged" };
      },
    });
    renderAt("/drafts/d_1");
    expect(await screen.findByRole("link", { name: "#7" })).toHaveAttribute("href", proposed.pr_url);
    expect(screen.queryByRole("form", { name: "Fill in the draft" })).toBeNull();
    expect(screen.queryByRole("form", { name: "Reject the draft" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Check the pull request" }));
    await waitFor(() => expect(synced).toBe(1));
  });

  it("rejects with the reason given, and shows the server's refusal", async () => {
    let sent: unknown;
    fakeApi({
      "/me": AUTHOR,
      "/evaluations": [],
      "/drafts/d_1": DRAFT,
      "POST /drafts/d_1/reject": async (_url: URL, request: Request) => {
        sent = await request.json();
        return new Response(JSON.stringify({ error: "draft d_1 is proposed", code: "conflict" }), {
          status: 409,
          headers: { "Content-Type": "application/json" },
        });
      },
    });
    renderAt("/drafts/d_1");
    const form = await screen.findByRole("form", { name: "Reject the draft" });
    await userEvent.type(within(form).getByRole("textbox", { name: "Reason" }), "a test request");
    await userEvent.click(within(form).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(sent).toEqual({ reason: "a test request" }));
    expect(await screen.findByText("draft d_1 is proposed")).toBeInTheDocument();
  });

  it("explains a draft held for redaction", async () => {
    fakeApi({
      "/me": AUTHOR,
      "/evaluations": [],
      "/drafts/d_1": { ...SUMMARY, status: "redaction_pending", body: null, to_confirm: [] },
    });
    renderAt("/drafts/d_1");
    expect(await screen.findByText(/Held: the redaction model was not available/)).toBeInTheDocument();
    expect(screen.getByRole("form", { name: "Reject the draft" })).toBeInTheDocument();
  });
});
