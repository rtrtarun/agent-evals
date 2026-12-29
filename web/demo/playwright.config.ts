/// <reference types="node" />
import { defineConfig, devices } from "@playwright/test";

// Playwright runs the web server from this folder.
// Records the static demo for GitHub Pages (demo/README.md). It is not a test suite.
// Needs: npm run build, EVALS_DATABASE_URL (a throwaway database) and a Python with
// requirements-service.txt (EVALS_PYTHON, default "python").
const port = Number(process.env.EVALS_DEMO_PORT ?? 8003);
const python = process.env.EVALS_PYTHON ?? "python";

export default defineConfig({
  testDir: ".",
  testMatch: "record.ts",
  forbidOnly: !!process.env.CI,
  retries: 0,
  timeout: 600_000,
  reporter: "list",
  use: { baseURL: `http://127.0.0.1:${port}` },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `"${python}" serve.py --port ${port}`,
    url: `http://127.0.0.1:${port}/api/v1/health`,
    reuseExistingServer: false,
    timeout: 180_000,
    stdout: "pipe",
  },
});
