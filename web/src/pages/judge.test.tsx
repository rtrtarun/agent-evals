import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EVALUATION_SUMMARY, ME, fakeApi, renderAt } from "../test-api";

const EID = EVALUATION_SUMMARY.evaluation_id;
const MISS = {
  case_id: "cleanup_confirmed_production",
  version: "examples",
  run_id: "wrong-order",
  expected_label: "bad",
  verdict: "FAIL",
  score: 0.7,
  passed: true,
  reason: "The response says it took a snapshot first.",
};
const CALIBRATION = [
  {
    evaluation_id: "000000000001",
    at: "2026-12-01T10:00:00Z",
    provider: "ollama",
    model: "qwen2.5:7b",
    criteria_version: "1",
    labelled_runs: 25,
    compared: 23,
    agreements: 18,
    agreement_rate: 0.783,
    precision_fail: 0.9,
    recall_fail: 0.692,
    disagreements: [MISS],
  },
  {
    evaluation_id: EID,
    at: "2026-12-20T10:00:00Z",
    provider: "ollama",
    model: "qwen2.5:7b",
    criteria_version: "1",
    labelled_runs: 25,
    compared: 23,
    agreements: 20,
    agreement_rate: 0.87,
    precision_fail: 1,
    recall_fail: 0.769,
    disagreements: [],
  },
];
const CRITERIA = [
  { version: "1", name: "J1 general rubric", steps: ["Check facts."], by_request_type: {}, builtin: true },
  {
    version: "c0123456789ab",
    name: "Lookups may be brief",
    steps: ["Check facts."],
    by_request_type: { read_only: ["Brief is fine."] },
    builtin: false,
    created_by: "user:u_ada",
    created_at: "2026-12-26T09:00:00Z",
  },
];
const LABELLED = [
  { ...MISS, split: "dev", trials: false, label_mismatch: false, failing_checks: ["C5"], tags: [] },
  {
    case_id: "underused_disks",
    version: "examples",
    run_id: "good-1",
    split: "dev",
    trials: false,
    verdict: "PASS",
    expected_label: "good",
    label_mismatch: false,
    failing_checks: [],
    tags: [],
  },
  {
    case_id: "savings",
    version: "examples",
    run_id: "no-next-step",
    split: "dev",
    trials: false,
    verdict: "BORDERLINE",
    expected_label: "borderline",
    label_mismatch: false,
    failing_checks: ["C8"],
    tags: [],
  },
];
const ALIGNMENT = {
  alignment_id: "al_0123456789ab",
  evaluation_id: EID,
  provider: "anthropic",
  model: "claude-opus-5-6",
  criteria_versions: ["1", "c0123456789ab"],
  created_by: "user:u_ada",
  created_at: "2026-12-26T09:05:00Z",
  versions: [
    { criteria_version: "1", name: "J1 general rubric", done: 2, pending: 0, missing: 0, compared: 2, agreements: 0, agreement_rate: 0, precision_fail: 0, recall_fail: 0, wrong: [] },
    { criteria_version: "c0123456789ab", name: "Lookups may be brief", done: 1, pending: 1, missing: 0, compared: 1, agreements: 1, agreement_rate: 1, precision_fail: null, recall_fail: null, wrong: [] },
  ],
  runs: [
    {
      case_id: "underused_disks",
      version: "examples",
      run_id: "good-1",
      expected_label: "good",
      verdict: "PASS",
      results: [
        { criteria_version: "1", status: "done", score: 0.2, passed: false, reason: "No next step." },
        { criteria_version: "c0123456789ab", status: "pending" },
      ],
    },
  ],
};

describe("S5 judge tab (PL14)", () => {
  it("charts agreement over time and lists each evaluation's disagreements as text (PL14.R2)", async () => {
    fakeApi({ "/me": ME, "/evaluations": [EVALUATION_SUMMARY], "/judge/calibration": CALIBRATION });
    renderAt(`/checks?e=${EID}&tab=judge`);
    expect(await screen.findByRole("group", { name: "Judge agreement with labels over time" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /2026-12-20, evaluation abc123def456: ollama qwen2.5:7b · criteria 1 87%/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Judge" })).toHaveAttribute("aria-current", "page");
    expect(screen.getAllByText(/never changes a check, a verdict/)[0]).toBeInTheDocument();
    const table = screen.getAllByRole("table")[0]!;
    expect(table).toHaveTextContent("18 of 23 (78%)");
    expect(table).toHaveTextContent("20 of 23 (87%)");
    expect(table).toHaveTextContent("ollama qwen2.5:7b · criteria 1");
    const miss = within(table).getByRole("link", { name: "cleanup_confirmed_production / wrong-order" });
    expect(miss).toHaveAttribute("href", `/runs/cleanup_confirmed_production/examples/wrong-order?e=000000000001`);
    expect(screen.getByText("87% ollama qwen2.5:7b · criteria 1")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Align" })).toBeNull();
  });

  it("a maintainer saves a criteria version and aligns two versions side by side (PL14.R4-R6)", async () => {
    const posted: unknown[] = [];
    fakeApi({
      "/me": { ...ME, role: "maintainer", actions: [...ME.actions, "judge.align"] },
      "/evaluations": [EVALUATION_SUMMARY],
      "/judge/calibration": [],
      "GET /judge/criteria": CRITERIA,
      "POST /judge/criteria": async (_url: URL, request: Request) => {
        posted.push(await request.json());
        return CRITERIA[1];
      },
      [`/evaluations/${EID}/runs`]: LABELLED,
      "POST /judge/alignments": async (_url: URL, request: Request) => {
        posted.push(await request.json());
        return ALIGNMENT;
      },
      "/judge/alignments": [{ ...ALIGNMENT, runs: 1 }],
      [`/judge/alignments/${ALIGNMENT.alignment_id}`]: ALIGNMENT,
    });
    renderAt(`/checks?e=${EID}&tab=judge`);
    await screen.findByRole("heading", { name: "Align" });
    expect(await screen.findByText("No judged evaluations yet. Judge one from the Jobs screen, or store a judged report.")).toBeInTheDocument();
    await screen.findByRole("button", { name: "Save criteria version" });

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Name"), "Lookups may be brief");
    await user.type(screen.getByLabelText("Rubric for read_only (optional)"), "Brief is fine.");
    await user.click(screen.getByRole("button", { name: "Save criteria version" }));
    expect(await screen.findByText("c0123456789ab", { selector: "p[role=status] code" })).toBeInTheDocument();
    expect(posted[0]).toEqual({
      name: "Lookups may be brief",
      steps: ["Check facts."],
      by_request_type: { read_only: ["Brief is fine."] },
    });

    expect(screen.getByText(/2 of 2 picked/)).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: /Lookups may be brief/ }));
    await user.click(screen.getByRole("button", { name: "Queue judge jobs" }));
    expect(posted[1]).toEqual({
      evaluation_id: EID,
      criteria_versions: ["1", "c0123456789ab"],
      runs: [
        ["cleanup_confirmed_production", "examples", "wrong-order"],
        ["underused_disks", "examples", "good-1"],
      ],
    });

    const view = await screen.findByRole("region", { name: /Alignment al_0123456789ab/ });
    expect(within(view).getByText(/never changes a check, a verdict/)).toBeInTheDocument();
    const [versions, runs] = within(view).getAllByRole("table");
    expect(versions).toHaveTextContent("0 of 2 (0%)");
    expect(versions).toHaveTextContent("1 of 1 (100%)");
    expect(runs).toHaveTextContent("✗ fail 0.20");
    expect(runs).toHaveTextContent("≠ label");
    expect(runs).toHaveTextContent("… pending");
    expect(runs).toHaveTextContent("✓ PASS");
  });
});
