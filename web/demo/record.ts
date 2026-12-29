/// <reference types="node" />
import { expect, test, type Response } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { demoKey } from "../src/demo";

// Walk the UI like a reader, and keep every successful GET /api/v1 answer under the key
// that the demo looks up (src/demo.ts). Each screen and each link that a viewer can see is
// opened once. The result is demo/out/api.json, or the file in DEMO_OUT.

const OUT = resolve(process.env.DEMO_OUT ?? "demo/out/api.json");
const MOST_PAGES = 400;
// Screens that a viewer cannot open. The demo shows the UI as a viewer.
const NOT_FOR_VIEWERS = ["/drafts", "/jobs", "/audit", "/members", "/settings", "/signin"];
// The demo reader: a viewer of the local tenant, who can read and change nothing.
const VIEWER = {
  auth: "local",
  via: "local",
  user: null,
  service_admin: false,
  tenant_id: "local",
  role: "viewer",
  tenants: [{ tenant_id: "local", name: "Sample results", role: "viewer" }],
  actions: ["read"],
  csrf_token: null,
};

test("record the API answers that the demo needs", async ({ page, request }) => {
  const recorded: Record<string, unknown> = {};
  const pending: Promise<void>[] = [];
  page.on("response", (response: Response) => {
    const url = new URL(response.url());
    if (!url.pathname.startsWith("/api/v1/") || response.request().method() !== "GET" || !response.ok()) return;
    pending.push(
      response.json().then(
        (body) => void (recorded[demoKey(url)] = body),
        () => undefined,
      ),
    );
  });

  const list = (await (await request.get("/api/v1/evaluations")).json()) as { evaluation_id: string; dataset_id: string }[];
  const sample = list.find((e) => e.dataset_id === "cases");
  if (!sample) throw new Error("the sample evaluation is not stored");
  const eid = sample.evaluation_id;

  const queue = ["/", "/runs", "/review", "/inbox", "/compare", "/checks", "/datasets", "/alerts", "/status"].map(
    (path) => `${path}?e=${eid}`,
  );
  queue.push(`/compare?e=${eid}&base=v1&new=v2`);
  const seen = new Set(queue);
  for (let i = 0; i < queue.length && i < MOST_PAGES; i++) {
    await page.goto(queue[i]!);
    await page.waitForLoadState("networkidle");
    const links = await page.locator("a[href]").evaluateAll((all) => all.map((a) => (a as HTMLAnchorElement).href));
    for (const link of links) {
      const url = new URL(link);
      if (url.origin !== new URL(page.url()).origin || url.pathname.startsWith("/api/")) continue;
      if (NOT_FOR_VIEWERS.some((path) => url.pathname.startsWith(path))) continue;
      if (!url.searchParams.has("e")) url.searchParams.set("e", eid);
      const next = url.pathname + url.search;
      if (!seen.has(next)) {
        seen.add(next);
        queue.push(next);
      }
    }
  }
  await Promise.all(pending);

  recorded["/me"] = VIEWER;
  expect(Object.keys(recorded).length).toBeGreaterThan(20);
  mkdirSync(dirname(OUT), { recursive: true });
  writeFileSync(OUT, JSON.stringify(recorded));
  console.log(`${Object.keys(recorded).length} answers from ${Math.min(queue.length, MOST_PAGES)} pages: ${OUT}`);
});
