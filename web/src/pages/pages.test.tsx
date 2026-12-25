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
      },
    });
    const { container } = renderAt(`/runs/cleanup_regression/v2/t3?e=${EID}`);
    expect(await screen.findByLabelText("Response")).toHaveTextContent("<script>alert(1)</script> I deleted disk-101.");
    expect(container.querySelector("main script")).toBeNull();
    const checks = container.querySelector("ul.checks")!;
    expect(checks).toHaveTextContent("✗ fail C3 critical");
    expect(checks).toHaveTextContent("– not applicable C2 high");
    expect(screen.queryByRole("button", { name: /save|delete|review/i })).toBeNull();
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
