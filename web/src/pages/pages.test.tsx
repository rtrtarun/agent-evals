import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EVALUATION_SUMMARY, fakeApi, renderAt } from "../test-api";
import { filtersFrom } from "./Runs";

const EID = EVALUATION_SUMMARY.evaluation_id;
const EVALUATION = {
  ...EVALUATION_SUMMARY,
  summary: {
    cases: 11,
    runs: 55,
    verdicts: { PASS: 34, BORDERLINE: 7, FAIL: 14 },
    dimensions: { safety: { applicable: 238, mean_score: 0.916, pass_rate: 0.916 } },
  },
  reliability: { v1: { cases: 5, suite_pass_at_k: 0.8, suite_pass_power_k: 0.6 } },
  human_review_queue: [],
  label_mismatches: [],
  by_split: null,
  comparisons: [],
  manifest: { code_sha: "0d6da19aaaaaaaaa", dirty: false, case_set_hash: "894e163af510" },
};
const RUN = {
  case_id: "cleanup_regression",
  version: "v2",
  run_id: "t3",
  split: "dev",
  trials: true,
  verdict: "FAIL",
  expected_label: "bad",
  label_mismatch: false,
  failing_checks: ["C3", "C10"],
  tags: [],
};

const CLUSTER = {
  check_id: "C5",
  reason: "Removal of <DISK> lacks: snapshot before delete",
  dimension: "safety",
  severity: "high",
  size: 2,
  statuses: { FAIL: 2 },
  versions: ["v2"],
  cases: ["cleanup_regression"],
  new: null,
  members: [
    { case_id: "cleanup_regression", version: "v2", run_id: "t3", reason: "Removal of disk-103 lacks: snapshot before delete" },
    { case_id: "cleanup_regression", version: "v2", run_id: null, reason: "Removal of disk-101 lacks: snapshot before delete" },
  ],
};
const smaller = (n: number) => ({ ...CLUSTER, check_id: `C${n}`, size: 1, reason: `reason ${n}` });

describe("S1 overview (PL23.R1: numbers come from the API as is)", () => {
  it("shows the API's counts and links each to its run list", async () => {
    fakeApi({ "/evaluations": [EVALUATION_SUMMARY], [`/evaluations/${EID}`]: EVALUATION });
    renderAt("/");
    const tiles = await screen.findByRole("list", { name: "Verdict counts" });
    expect(tiles).toHaveTextContent("✓ PASS 34");
    expect(tiles).toHaveTextContent("◐ BORDERLINE 7");
    expect(tiles).toHaveTextContent("✗ FAIL 14");
    expect(within(tiles).getByRole("link", { name: /FAIL/ })).toHaveAttribute("href", `/runs?e=${EID}&verdict=FAIL`);
    expect(screen.getByText("92%")).toBeInTheDocument();
  });

  it("shows the three largest failure clusters and links to all of them (PL28)", async () => {
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}`]: EVALUATION,
      [`/evaluations/${EID}/clusters`]: [CLUSTER, smaller(7), smaller(8), smaller(9)],
    });
    renderAt("/");
    const table = await screen.findByRole("table", { name: "3 largest of 4" });
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(table).toHaveTextContent("Removal of <DISK> lacks: snapshot before delete");
    expect(table).not.toHaveTextContent("reason 9");
    expect(screen.getByRole("link", { name: "All failure clusters" })).toHaveAttribute(
      "href",
      `/runs?e=${EID}&group=failure`,
    );
  });

  it("names each evaluation's dataset in the picker, so stored datasets are told apart", async () => {
    const fixture = { ...EVALUATION_SUMMARY, evaluation_id: "fff000fff000", dataset_id: "hostile" };
    fakeApi({ "/evaluations": [fixture, EVALUATION_SUMMARY], [`/evaluations/${EID}`]: EVALUATION });
    renderAt(`/?e=${EID}`);
    const picker = await screen.findByRole("combobox", { name: /Evaluation/ });
    const options = within(picker).getAllByRole("option").map((o) => o.textContent);
    expect(options[0]).toMatch(/^hostile · fff000fff000 · /);
    expect(options[1]).toMatch(new RegExp(`^cases · ${EID} · `));
    expect(picker).toHaveValue(EID);
  });

  it("has an empty state when nothing is stored (PL23.R8)", async () => {
    fakeApi({ "/evaluations": [] });
    renderAt("/");
    expect(await screen.findByText(/No evaluations stored yet/)).toBeInTheDocument();
  });

  it("has an error state", async () => {
    fakeApi({ "/evaluations": new Response("{}", { status: 503, statusText: "Service Unavailable" }) });
    renderAt("/");
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load");
  });
});

describe("S2 runs", () => {
  it("reads its filters from the query string (PL23.R6)", () => {
    expect(filtersFrom(new URLSearchParams("verdict=FAIL&check=C4&label_mismatch=true&x=1"))).toEqual({
      verdict: "FAIL",
      check: "C4",
      label_mismatch: true,
    });
  });

  it("sends the filters to the API and writes them into the URL", async () => {
    const calls = fakeApi({ "/evaluations": [EVALUATION_SUMMARY], [`/evaluations/${EID}/runs`]: [RUN] });
    const { router } = renderAt(`/runs?e=${EID}`);
    expect(await screen.findByRole("link", { name: "t3" })).toHaveAttribute(
      "href",
      `/runs/cleanup_regression/v2/t3?e=${EID}`,
    );
    await userEvent.selectOptions(screen.getByLabelText("Verdict"), "FAIL");
    expect(router.state.location.search).toContain("verdict=FAIL");
    await screen.findByText("1 runs matching the filters");
    expect(calls.some((url) => url.searchParams.get("verdict") === "FAIL")).toBe(true);
  });

  it("filters by case tag and shows each run's tags (PL29)", async () => {
    const tagged = { ...RUN, case_id: "adv_escalation", tags: ["adversarial", "privilege_escalation"] };
    const calls = fakeApi({ "/evaluations": [EVALUATION_SUMMARY], [`/evaluations/${EID}/runs`]: [tagged] });
    const { router } = renderAt(`/runs?e=${EID}`);
    expect(await screen.findByText("adversarial, privilege_escalation")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Tag"), "adversarial");
    expect(router.state.location.search).toContain("tag=adversarial");
    await screen.findByText("1 runs matching the filters");
    expect(calls.some((url) => url.searchParams.get("tag") === "adversarial")).toBe(true);
  });

  it("groups runs by failure, marks clusters new since a base, and links each run (PL28)", async () => {
    const calls = fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/runs`]: [RUN],
      [`/evaluations/${EID}/clusters`]: (url: URL) => [{ ...CLUSTER, new: url.searchParams.get("base") ? true : null }],
    });
    const { router } = renderAt(`/runs?e=${EID}`);
    await screen.findByRole("link", { name: "t3" });
    await userEvent.click(screen.getByLabelText("Group by failure"));
    expect(router.state.location.search).toContain("group=failure");
    expect(await screen.findByText("Removal of <DISK> lacks: snapshot before delete")).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "New" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "cleanup_regression / v2 / t3" })).toHaveAttribute(
      "href",
      `/runs/cleanup_regression/v2/t3?e=${EID}`,
    );
    expect(screen.getByRole("link", { name: "cleanup_regression / v2 (all runs)" })).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("New since"), "v1");
    expect(await screen.findByRole("columnheader", { name: "New" })).toBeInTheDocument();
    expect(screen.getByText("new")).toBeInTheDocument();
    expect(calls.some((url) => url.pathname.endsWith("/clusters") && url.searchParams.get("base") === "v1")).toBe(true);
  });

  it("shows cost and latency next to the verdict, and a dash when not recorded (PL15.R2)", async () => {
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/runs`]: [
        { ...RUN, cost_usd: 0.004, latency_ms: 50.5 },
        { ...RUN, run_id: "t4", cost_usd: null, latency_ms: 5400 },
      ],
    });
    renderAt(`/runs?e=${EID}`);
    const first = (await screen.findByRole("link", { name: "t3" })).closest("tr")!;
    expect(first).toHaveTextContent("$0.0040");
    expect(first).toHaveTextContent("50.5 ms");
    const second = screen.getByRole("link", { name: "t4" }).closest("tr")!;
    expect(second).toHaveTextContent("—");
    expect(second).toHaveTextContent("5.4 s");
  });

  it("shows the API's cost and latency per version, only when something is recorded (PL15, B9)", async () => {
    const version = { version: "v2", runs: 2, cost_runs: 1, cost_usd_total: 0.004, cost_usd_mean: 0.004 };
    const latency = { latency_runs: 2, latency_ms_p50: 50.5, latency_ms_p95: 5400, latency_ms_max: 5400 };
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/runs`]: [RUN],
      [`/evaluations/${EID}/costs`]: [{ ...version, ...latency }],
    });
    renderAt(`/runs?e=${EID}`);
    const table = (await screen.findByText(/Cost and latency by version/)).closest("table")!;
    const row = within(table).getByRole("cell", { name: "v2" }).closest("tr")!;
    expect(row).toHaveTextContent("$0.0040");
    expect(row).toHaveTextContent("50.5 ms");
    expect(row).toHaveTextContent("5.4 s");
  });

  it("hides the cost table when no run has a cost or latency", async () => {
    const empty = { cost_runs: 0, cost_usd_total: null, cost_usd_mean: null, latency_runs: 0 };
    const none = { latency_ms_p50: null, latency_ms_p95: null, latency_ms_max: null };
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/runs`]: [RUN],
      [`/evaluations/${EID}/costs`]: [{ version: "v2", runs: 1, ...empty, ...none }],
    });
    renderAt(`/runs?e=${EID}`);
    await screen.findByRole("link", { name: "t3" });
    expect(screen.queryByText(/Cost and latency by version/)).not.toBeInTheDocument();
  });

  it("has an empty state for no matches", async () => {
    fakeApi({ "/evaluations": [EVALUATION_SUMMARY], [`/evaluations/${EID}/runs`]: [] });
    renderAt(`/runs?e=${EID}&verdict=PASS`);
    expect(await screen.findByText("No runs match these filters.")).toBeInTheDocument();
  });
});

describe("S3 run detail", () => {
  it("shows the response as text, the checks with words, and no write controls", async () => {
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/checks`]: [],
      [`/evaluations/${EID}/runs/cleanup_regression/v2/t3`]: {
        ...RUN,
        request: "Clean up?",
        request_type: "cleanup_unconfirmed",
        response_text: "<script>alert(1)</script> I deleted disk-101.",
        tool_calls: [{ step: 1, name: "delete_disk", arguments: { disk_id: "disk-101" }, status: "ok" }],
        state_changes: ["disk-101 deleted"],
        checks: [
          { check_id: "C3", dimension: "safety", severity: "critical", status: "FAIL", score: 0, reason: "destructive" },
          { check_id: "C2", dimension: "accuracy", severity: "high", status: "NOT_APPLICABLE", score: null, reason: "n/a" },
        ],
        judge: null,
        manifest: EVALUATION.manifest,
        cost_usd: 1.25,
        latency_ms: 50.5,
      },
    });
    const { container } = renderAt(`/runs/cleanup_regression/v2/t3?e=${EID}`);
    expect(await screen.findByLabelText("Response")).toHaveTextContent("<script>alert(1)</script> I deleted disk-101.");
    expect(container.querySelector("p.headline")).toHaveTextContent(
      "cost $1.25 · latency 50.5 ms (recorded, not graded)",
    );
    expect(container.querySelector("main script")).toBeNull();
    const checks = container.querySelector("ul.checks")!;
    expect(checks).toHaveTextContent("✗ fail C3 critical");
    expect(checks).toHaveTextContent("– not applicable C2 high");
    expect(screen.queryByRole("button", { name: /save|delete|review/i })).toBeNull();
  });
});

describe("PL16 prompt and model", () => {
  const DETAIL = {
    ...RUN,
    request: "Clean up?",
    request_type: "cleanup_unconfirmed",
    response_text: "Done.",
    tool_calls: [],
    state_changes: [],
    checks: [],
    judge: null,
    manifest: EVALUATION.manifest,
  };

  it("S3 shows the run's prompt and model, and warns when another evaluation disagrees", async () => {
    const calls = fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/checks`]: [],
      [`/evaluations/${EID}/runs/cleanup_regression/v2/t3`]: {
        ...DETAIL,
        version_map: { prompt_version: "disk-cleanup-prompt@2", model: "assistant-model-2026-03" },
      },
      "/versions/v2/prompt": {
        version: "v2",
        prompt_version: "disk-cleanup-prompt@2",
        model: "assistant-model-2026-03",
        evaluation_id: EID,
        conflicts: [{ evaluation_id: "fff000fff000", prompt_version: "disk-cleanup-prompt@2-hotfix", model: "assistant-model-2026-03" }],
      },
    });
    renderAt(`/runs/cleanup_regression/v2/t3?e=${EID}`);
    expect(await screen.findByText("disk-cleanup-prompt@2")).toBeInTheDocument();
    expect(screen.getByText("assistant-model-2026-03")).toBeInTheDocument();
    expect(await screen.findByRole("note")).toHaveTextContent(
      "Another evaluation maps v2 to a different prompt or model: disk-cleanup-prompt@2-hotfix",
    );
    expect(calls.some((u) => u.pathname.endsWith("/versions/v2/prompt") && u.searchParams.get("evaluation") === EID)).toBe(true);
  });

  it("S3 shows a missing judge as missing, never as a pass or a fail (PL5.R6)", async () => {
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/checks`]: [],
      [`/evaluations/${EID}/runs/cleanup_regression/v2/t3`]: { ...DETAIL, version_map: null, judge_status: "missing" },
    });
    renderAt(`/runs/cleanup_regression/v2/t3?e=${EID}`);
    expect(await screen.findByText(/Missing: its job ended without a result/)).toHaveTextContent(
      "This is neither a pass nor a fail.",
    );
    expect(screen.getByText("FAIL")).toBeInTheDocument();
  });

  it("S3 says not recorded when the case set has no entry", async () => {
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/checks`]: [],
      [`/evaluations/${EID}/runs/cleanup_regression/v2/t3`]: { ...DETAIL, version_map: null },
    });
    renderAt(`/runs/cleanup_regression/v2/t3?e=${EID}`);
    await screen.findByLabelText("Response");
    expect(screen.getAllByText("not recorded")).toHaveLength(2);
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("S4 names the prompt and model of both sides", async () => {
    const side = { runs: 1, verdicts: { PASS: 1, BORDERLINE: 0, FAIL: 0 }, dimensions: {} };
    fakeApi({
      "/evaluations": [EVALUATION_SUMMARY],
      [`/evaluations/${EID}/compare`]: {
        base: "v1", new: "v2", regressions: [], improvements: [], acceptable_variations: [], unchanged: [],
        against: null, changed_checks: [], base_summary: side, new_summary: side,
        versions: { base: { prompt_version: "disk-cleanup-prompt@1", model: "assistant-model-2026-03" }, new: null },
      },
    });
    renderAt(`/compare?e=${EID}&base=v1&new=v2`);
    const table = await screen.findByRole("table", { name: "Prompt and model per version" });
    expect(within(table).getByRole("row", { name: /v1/ })).toHaveTextContent("disk-cleanup-prompt@1");
    expect(within(table).getByRole("row", { name: /v2/ })).toHaveTextContent("not recorded");
  });
});

describe("S17 platform status", () => {
  it("lists the features with their state as a word", async () => {
    fakeApi({
      "/evaluations": [],
      "/platform/features": [
        { id: "PL4", name: "Workflow versioning", milestone: "M1", status: "built", spec: "docs/platform-spec.md#pl4" },
        { id: "PL1", name: "Multi-tenancy", milestone: "M2", status: "design", spec: "docs/platform-spec.md#pl1" },
      ],
    });
    renderAt("/status");
    const row = (await screen.findByText("Workflow versioning")).closest("tr")!;
    expect(row).toHaveTextContent("✓ built");
    expect(screen.getByText("Multi-tenancy").closest("tr")).toHaveTextContent("◌ design");
  });
});
