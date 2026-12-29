import { demoKey, installDemoApi, NOT_IN_DEMO, READ_ONLY } from "./demo";

describe("static demo API", () => {
  it("keys sort the query and drop empty values", () => {
    expect(demoKey(new URL("https://x.test/agent-evals/api/v1/evaluations/e1/runs?version=v2&check=&verdict=FAIL"))).toBe(
      "/evaluations/e1/runs?verdict=FAIL&version=v2",
    );
    expect(demoKey(new URL("https://x.test/api/v1/me"))).toBe("/me");
  });

  it("answers recorded reads, and refuses writes and unknown views", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ "/me": { role: "viewer" } }))),
    );
    await installDemoApi("https://x.test/demo/api.json");
    const me = await fetch("https://x.test/api/v1/me");
    expect(await me.json()).toEqual({ role: "viewer" });
    const missing = await fetch("https://x.test/api/v1/jobs");
    expect([missing.status, (await missing.json()).error]).toEqual([404, NOT_IN_DEMO]);
    const write = await fetch("https://x.test/api/v1/reviews", { method: "POST", body: "{}" });
    expect([write.status, (await write.json()).error]).toEqual([403, READ_ONLY]);
    vi.unstubAllGlobals();
  });
});
