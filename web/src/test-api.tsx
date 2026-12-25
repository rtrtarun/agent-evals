// Test helpers: render the app at a URL against a fake /api/v1 (fetch is replaced).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { vi } from "vitest";
import { routes } from "./App";

export type Handler = (url: URL, request: Request) => unknown | Response | Promise<unknown>;

/** Replace fetch: each /api/v1 path maps to a JSON body, a Response, or 404. A key may
 * name the method ("POST /reviews"); a bare path answers any method. */
export function fakeApi(handlers: Record<string, Handler | unknown>) {
  const calls: URL[] = [];
  const fetch = vi.fn(async (request: Request) => {
    const url = new URL(request.url);
    calls.push(url);
    const path = url.pathname.replace("/api/v1", "");
    const key = `${request.method} ${path}` in handlers ? `${request.method} ${path}` : path;
    if (!(key in handlers)) {
      return new Response(JSON.stringify({ error: `no route ${key}`, code: "not_found" }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      });
    }
    const handler = handlers[key];
    const body = typeof handler === "function" ? await (handler as Handler)(url, request) : handler;
    if (body instanceof Response) return body;
    return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetch);
  return calls;
}

export function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queries}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { ...view, router };
}

export const EVALUATION_SUMMARY = {
  evaluation_id: "abc123def456",
  dataset_id: "cases",
  dataset_version: "894e163af510ac05",
  version_filter: null,
  ingested_at: "2026-12-25T07:00:00Z",
  code_sha: "0d6da19aaaaaaaaa",
  dirty: false,
  versions: ["examples", "v1", "v2"],
  cases: 11,
  runs: 55,
  verdicts: { PASS: 34, BORDERLINE: 7, FAIL: 14 },
  label_mismatches: 0,
};

export const ME = {
  auth: "oidc",
  via: "session",
  user: { user_id: "u_ada", email: "ada@example.com", name: "Ada" },
  service_admin: false,
  tenant_id: "acme",
  role: "author",
  tenants: [
    { tenant_id: "acme", name: "Acme", role: "author" },
    { tenant_id: "globex", name: "Globex", role: "viewer" },
  ],
  actions: ["read", "evaluation.start", "review.record"],
  csrf_token: "csrf-from-me",
};
