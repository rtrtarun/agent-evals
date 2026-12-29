// The static demo on GitHub Pages (VITE_DEMO=1). There is no service: GET /api/v1 calls are
// answered from api.json, which web/demo/record.py records from a real service that holds
// the committed sample reports. Every write is refused. The UI code does not change.

/** The lookup key: the path after /api/v1, then the query with empty values left out and
 * the names sorted. record.py writes its keys the same way. */
export function demoKey(url: URL) {
  const params = [...url.searchParams.entries()].filter(([, value]) => value !== "");
  params.sort(([a, x], [b, y]) => (a === b ? x.localeCompare(y) : a.localeCompare(b)));
  const query = new URLSearchParams(params).toString();
  return url.pathname.replace(/^.*\/api\/v1/, "") + (query ? `?${query}` : "");
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

export const NOT_IN_DEMO =
  "This view is not in the static demo. Run the service on your computer to see it (python -m evalservice serve).";
export const READ_ONLY = "This is a read-only demo of the sample results. Run the service on your computer to make changes.";

/** Replace fetch for /api/v1 with the recorded answers. Other requests go to the network. */
export async function installDemoApi(dataUrl: string) {
  const recorded: Record<string, unknown> = await (await fetch(dataUrl)).json();
  const network = globalThis.fetch.bind(globalThis);
  globalThis.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const url = new URL(request.url);
    if (!url.pathname.includes("/api/v1/")) return network(input, init);
    if (!["GET", "HEAD"].includes(request.method)) return json({ error: READ_ONLY, code: "read_only_demo" }, 403);
    const key = demoKey(url);
    return key in recorded ? json(recorded[key]) : json({ error: NOT_IN_DEMO, code: "not_in_demo" }, 404);
  };
}
