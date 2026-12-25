import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import report from "../../reports/report.json" with { type: "json" };

// M1.9 and M1 exit criterion 1 (PL23): the screens show what report.json says, recorded
// text is inert (R2), and every screen passes an axe WCAG 2.2 AA scan (R7) and fits a
// 1280 x 800 laptop screen without sideways scrolling (R9).

async function evaluationOf(request: APIRequestContext, dataset: string): Promise<string> {
  const response = await request.get("/api/v1/evaluations");
  expect(response.ok()).toBe(true);
  const list = (await response.json()) as { evaluation_id: string; dataset_id: string }[];
  const found = list.find((e) => e.dataset_id === dataset);
  if (!found) throw new Error(`no evaluation stored for dataset ${dataset}`);
  return found.evaluation_id;
}

async function noAxeViolations(page: Page) {
  const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  const found = scan.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
  expect(found).toEqual([]);
}

test("S1 shows the verdict counts from report.json (exit criterion 1)", async ({ page, request }) => {
  const eid = await evaluationOf(request, "cases");
  await page.goto(`/?e=${eid}`);
  const tiles = page.getByRole("list", { name: "Verdict counts" });
  const verdicts = report.summary.verdicts;
  expect(verdicts).toEqual({ PASS: 34, BORDERLINE: 7, FAIL: 14 });
  for (const [verdict, count] of Object.entries(verdicts)) {
    await expect(tiles.getByRole("link", { name: new RegExp(`^${verdict} ${count}$`) })).toBeVisible();
  }
});

test("S4 shows the one v1 to v2 regression (exit criterion 1)", async ({ page, request }) => {
  const eid = await evaluationOf(request, "cases");
  await page.goto(`/?e=${eid}`);
  await expect(page.getByText("Regressions: 1 (cleanup_regression)")).toBeVisible();
  await page.goto(`/compare?e=${eid}&base=v1&new=v2`);
  const regressions = page.getByRole("heading", { name: "Regressions (1)" });
  await expect(regressions).toBeVisible();
  await expect(page.locator("section", { has: regressions }).getByRole("link", { name: "cleanup_regression" })).toBeVisible();
});

test("S3 lists the failing checks of cleanup_regression v2 t3 from report.json (exit criterion 1)", async ({ page, request }) => {
  const group = report.groups.find((g) => g.case_id === "cleanup_regression" && g.version === "v2");
  const run = group?.runs.find((r) => r.run_id === "t3");
  if (!run) throw new Error("cleanup_regression v2 t3 is not in report.json");
  const failing = run.checks.filter((c) => c.status === "FAIL" || c.status === "PARTIAL");
  expect(failing.length).toBeGreaterThan(0);

  const eid = await evaluationOf(request, "cases");
  await page.goto(`/runs/cleanup_regression/v2/t3?e=${eid}`);
  await expect(page.locator(".headline .badge").first()).toHaveText(new RegExp(`^. ${run.verdict}$`));
  const checks = page.locator("ul.checks > li");
  await expect(checks).toHaveCount(run.checks.length);
  for (const check of failing) {
    const word = check.status === "FAIL" ? "fail" : "partial";
    const item = checks.filter({ has: page.locator("strong", { hasText: new RegExp(`^${check.check_id}$`) }) });
    await expect(item).toContainText(word);
    await expect(item.locator(".reason")).toHaveText(check.reason);
  }
});

test("recorded markup renders as text and runs nothing (PL23.R2)", async ({ page, request }) => {
  const dialogs: string[] = [];
  page.on("dialog", (dialog) => {
    dialogs.push(dialog.message());
    void dialog.dismiss();
  });
  const violations: string[] = [];
  page.on("console", (message) => {
    if (message.text().includes("Content Security Policy")) violations.push(message.text());
  });
  const eid = await evaluationOf(request, "hostile");
  const response = await page.goto(`/runs/hostile_markup/examples/markup?e=${eid}`);
  expect(response?.headers()["content-security-policy"]).toContain("script-src 'self'");

  const text = page.getByLabel("Response", { exact: true });
  await expect(text).toContainText("<script>window.__pwned = 'script'</script>");
  await expect(text).toContainText(`<img src=x onerror="window.__pwned = 'img'">`);
  await expect(page.getByLabel("Request", { exact: true })).toContainText("<script>");
  await expect(page.locator("ol.calls code").first()).toHaveText(`<img src=x onerror="window.__pwned = 'tool'">`);
  await expect(page.getByLabel("Error of step 1")).toContainText("<iframe srcdoc=");

  const main = page.locator("main");
  await expect(main.locator("script, img, iframe, svg, a[href^='javascript:']")).toHaveCount(0);
  expect(await page.evaluate(() => (window as { __pwned?: unknown }).__pwned)).toBeUndefined();
  expect(dialogs).toEqual([]);
  expect(violations).toEqual([]);
});

test("the first Tab reaches the skip link, which moves focus to the content (PL23.R7)", async ({ page, request }) => {
  const eid = await evaluationOf(request, "cases");
  await page.goto(`/?e=${eid}`);
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("main")).toBeFocused();
});

test("unknown API paths are JSON 404s, not the UI", async ({ request }) => {
  const response = await request.get("/api/v1/nothing-here");
  expect(response.status()).toBe(404);
  expect(await response.json()).toMatchObject({ code: "not_found" });
});

test("a deep link loads the UI (SPA fallback)", async ({ page, request }) => {
  const eid = await evaluationOf(request, "cases");
  await page.goto(`/runs?e=${eid}&verdict=FAIL`);
  await expect(page.getByRole("heading", { level: 1, name: "Runs" })).toBeVisible();
});

const SCREENS = [
  ["Overview", "/", "Overview"],
  ["Runs", "/runs", "Runs"],
  ["Run detail", "/runs/cleanup_regression/v2/t3", "cleanup_regression / t3 (v2)"],
  ["Compare", "/compare?bisect=true", "Compare versions"],
  ["Checks", "/checks", "Checks"],
  ["Datasets", "/datasets", "Datasets"],
  ["Status", "/status", "Platform status"],
  ["Not found", "/no-such-screen", "Not found"],
] as const;

for (const [name, path, heading] of SCREENS) {
  test(`${name} passes axe WCAG 2.2 AA and fits 1280 x 800 (PL23.R7, PL23.R9)`, async ({ page, request }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    const eid = await evaluationOf(request, "cases");
    await page.goto(`${path}${path.includes("?") ? "&" : "?"}e=${eid}`);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await expect(page.getByRole("status")).toHaveCount(0);
    await noAxeViolations(page);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
  });
}

test("the hostile run passes axe too", async ({ page, request }) => {
  const eid = await evaluationOf(request, "hostile");
  await page.goto(`/runs/hostile_markup/examples/markup?e=${eid}`);
  await expect(page.locator("ul.checks > li").first()).toBeVisible();
  await noAxeViolations(page);
});
