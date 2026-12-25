/// <reference types="node" />
// Node types only here: src/ runs in the browser and must not see them.
import { defineConfig, devices } from "@playwright/test";

// End-to-end tests against the real service and Postgres (M1.9 exit criteria).
// Needs: npm run build, EVALS_DATABASE_URL (a throwaway database: the seed's evaluations
// cannot be deleted), and a Python with requirements-service.txt
// (EVALS_PYTHON, default "python").
const port = Number(process.env.EVALS_E2E_PORT ?? 8002);
const python = process.env.EVALS_PYTHON ?? "python";

export default defineConfig({
  testDir: "e2e",
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: `http://127.0.0.1:${port}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `"${python}" e2e/serve.py --port ${port}`,
    url: `http://127.0.0.1:${port}/api/v1/health`,
    reuseExistingServer: false,
    timeout: 180_000,
    stdout: "pipe",
  },
});
