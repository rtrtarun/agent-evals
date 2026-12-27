# M1.9 Platform UI in React (PL23, D1 C)

**Status: built.** Code: [web/](../../../web/): [src/App.tsx](../../../web/src/App.tsx), [src/api/client.ts](../../../web/src/api/client.ts), [src/components/](../../../web/src/components/), [src/pages/](../../../web/src/pages/). Service side: [evalservice/app.py](../../../evalservice/app.py) (security headers, UI files). Tests: [web/src/**/*.test.tsx](../../../web/src/pages/pages.test.tsx), [web/e2e/ui.spec.ts](../../../web/e2e/ui.spec.ts), [tests/test_service.py](../../../tests/test_service.py) (`WebServing`, `LateComparison`), [tests/test_features.py](../../../tests/test_features.py). Plan: [m1-insight.md M1.9](../../milestones/m1-insight.md#m19-platform-ui-in-react-pl23).

## Why

The reports are Markdown and JSON files, one evaluation at a time. M1 promises that a local user can browse any run and find where a case broke. That needs screens over the stored evaluations from M1.2:

- counts;
- filtered run lists;
- one run with every check;
- a version comparison with bisect;
- check statistics;
- datasets;
- the platform status.

D1 chose a React single-page app over the JSON API, built with Vite and served by the service, so a user opens one address.

## High-level design

```mermaid
flowchart LR
    subgraph browser["Browser (same origin, CSP script-src 'self')"]
        R["React Router<br/>one URL per screen,<br/>filters in the query string"] --> P["Screens S1-S5, S7, S17"]
        P --> Q["TanStack Query hooks<br/>(api/client.ts)"]
        Q --> F["openapi-fetch<br/>typed by schema.ts"]
    end
    F -->|"GET /api/v1/..."| API["evalservice FastAPI<br/>127.0.0.1:8001"]
    API --> PG[("Postgres")]
    API -->|"GET /, /runs, /assets/..."| DIST["web/dist<br/>(built, not committed)"]
    OAS["python -m evalservice openapi"] --> J["web/openapi.json"] --> T["npm run types<br/>src/api/schema.ts"] --> F
```

- **The UI only shows what the API returns (PL23.R1).** There is no grading, count or verdict logic in `web/`. Counts come from the evaluation summary; failed checks come from the run rows.
- **Types come from the service.** `python -m evalservice openapi` writes the service's OpenAPI 3.1 file, and `openapi-typescript` turns it into `src/api/schema.ts`. A field renamed in the service fails the type-check, and CI fails if either generated file is stale.
- **One address.** `python -m evalservice serve` serves `web/dist` at `/` and the API at `/api/v1`. In development, `npm run dev` proxies `/api` to the service.

## Low-level design

### Screens and routes

| Screen | Route | Reads | Shows |
|---|---|---|---|
| S1 Overview | `/` | `evaluations/{id}`, `compare` per stored pair | Verdict tiles with links to filtered runs, label mismatches, reliability per version, dimensions, regressions per stored comparison, the review queue |
| S2 Runs | `/runs?version=&verdict=&check=&split=&case_id=&label_mismatch=` | `runs` | Every run: verdict, failed checks, label, split; the filters are the query string |
| S3 Run detail | `/runs/:case/:version/:run` | `runs/{case}/{version}/{run}`, `checks` | Request, response, tool calls in order, simulated end state, every check with status word, severity and reason, the advisory judge, the manifest |
| S4 Compare | `/compare?base=&new=&against=&allow_check_change=&bisect=` | `compare`, `bisect` | Regressions, improvements, acceptable variations, unchanged; a warning when the checks differ; "Find where it broke" adds the bisect table |
| S5 Checks | `/checks` | `checks` | Each check's totals by status and failure rate |
| S7 Datasets | `/datasets?d=&from=&to=` | `datasets`, `versions`, `diff` | Versions with split counts; cases added, removed and changed between two versions |
| S17 Status | `/status` | `platform/features` | PL1–PL30 with milestone, state and spec link |

Every screen keeps `?e=EVALUATION` (the evaluation picker in the top bar), so any view is a URL that can be shared (PL23.R6). Without `?e=`, the newest evaluation of any dataset is shown. The picker names each evaluation's dataset first (`cases · 407887dd91cd · code … · time`), because a store can hold several datasets and several evaluations of each. Evaluations from before and after a grading change sit side by side. A comparison across them is refused with a warning until "Compare even if the checks changed" is ticked (PL4.R2).

S6 (Marketplace) is M6. The other screens in section 11 need sign-in or writes, which arrive in M2 and later.

### Shared components

- `<Verdict>` and `<CheckStatus>`: always an icon plus a word (`✓ PASS`, `◐ partial`). The icon is `aria-hidden`, so screen readers hear the word one time (PL23.R3).
- `<JudgeBadge>`: always "Judge (advisory)", shown apart from the verdict with "Never changes the verdict." (PL23.R5).
- `<RecordedText>`: requests, responses, tool arguments, tool errors and judge reasons go into a `<pre>` as React text children. Markdown is not rendered.
- `<Loading>`, `<ErrorState>` (`role="alert"`), `<Empty>` and the `<Query>` wrapper give every screen its three states (PL23.R8).

### Security for untrusted recorded text (PL23.R2)

Three layers, so one mistake is not enough:

1. **React escapes text.** Recorded text is only ever a text child. ESLint `no-restricted-syntax` rejects `dangerouslySetInnerHTML`, assignments to `innerHTML` or `outerHTML`, and `insertAdjacentHTML`; `no-eval` and `no-implied-eval` are errors.
2. **Content-Security-Policy on every response** (`SECURITY_HEADERS` in `app.py`): `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`, plus `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`. No inline script is permitted. The Vite build emits none: `index.html` loads one module script and one stylesheet from `/assets/`.
3. **No external origin.** No CDN, no web fonts, system font stack. The UI works with no network (plan item 5). Nothing in a response can make the browser fetch from another origin.

### Serving the build (`_serve_web`)

- A catch-all `GET /{path}` is added only when `web/dist/index.html` exists.
- A real file under the folder is served as is. Any other path gets `index.html`, so client routes such as `/runs/cleanup_regression/v2/t3` load the app.
- `/api` and `/api/...` never fall back to the UI: an unknown API path is a JSON `404 not_found`.
- The path is resolved and must stay inside the folder (`Path.is_relative_to`); `..` segments, encoded or not, get `index.html`, never a file outside.

### Fix found by the end-to-end tests: late comparisons

An ingest of a folder with an evaluation already stored returned `exists` and wrote nothing. Because of this, a `comparison.json` added after the first ingest was dropped, and S1 showed no regressions. Now, when the report is identical and the folder brings a checked comparison for a pair not yet stored, ingest inserts it and prints `already stored; comparison added`. It is still an insert, so stored results stay insert-only. Regression test: `LateComparison`.

### Toolchain and pins

All exact versions in `package.json`, locked in `package-lock.json`, installed with `npm ci`:

| Package | Version | Why this one |
|---|---|---|
| react, react-dom | 19.3.1 | D1 |
| react-router | 8.5.5 | Data router, `useSearchParams` |
| @tanstack/react-query | 5.108.9 | Caching, loading and error states |
| openapi-fetch / openapi-typescript | 0.17.0 / 7.13.0 | Typed client from the service's OpenAPI file |
| vite, @vitejs/plugin-react | 8.4.6 / 6.4.0 | Build and dev server |
| typescript | 5.9.3 | openapi-typescript needs TypeScript 5 and typescript-eslint needs below 6.1 |
| eslint, typescript-eslint, eslint-plugin-react-hooks | 10.17.0 / 8.77.0 / 7.1.1 | eslint-plugin-react does not support ESLint 10, so it is not used |
| vitest, jsdom, Testing Library | 5.1.2 / 31.3.0 / 16.3.3 | Unit tests |
| @playwright/test, @axe-core/playwright | 1.66.1 / 4.14.1 | End-to-end and accessibility |
| @types/node | 24.19.5 | Types for `playwright.config.ts` only; `src/` does not see Node types |

Node 24 (`web/.nvmrc`). The production bundle is about 379 kB of JavaScript (117 kB gzipped) and 3 kB of CSS.

### Running it

```bash
cd web && npm ci && npm run build && cd ..
python -m evalservice ingest reports       # see 08-service-store.md for the database
python -m evalservice serve                # UI at http://127.0.0.1:8001/
# development, with hot reload against the running service:
cd web && npm run dev                      # http://127.0.0.1:5173/
```

## Alternatives

| Option | Why not |
|---|---|
| Server-rendered HTML from FastAPI (Jinja) | D1 chose a React app. M2–M6 add interactive screens (review panel, drafts inbox) that suit a client app. |
| Hand-written API types | They drift. Generating them from the service's OpenAPI file makes a mismatch a type error. |
| Next.js or another server framework | A second server process. The UI is static files over a current API. |
| A component library (MUI, Chakra) | Larger bundle and supply chain for seven read-only screens; a small stylesheet meets the AA contrast rules |
| Rendering Markdown in responses | Markdown renderers emit HTML, and recorded text is untrusted. Plain text is shown, as the plan says. |
| Committing `web/dist` | Generated output in git drifts from the source. CI builds it; the release will too. |
| Inline-script CSP exceptions (`'unsafe-inline'`, nonces) | Not needed: the build has no inline script, so the strictest policy works |

## Verification

**Unit tests (Vitest, jsdom, Testing Library):** 20 tests in 2 files. They check these items:

- the verdict, status, severity and label badges always have words;
- the judge badge always says advisory;
- markup in recorded text creates no elements;
- S1 shows the API's counts and links each to its filtered run list;
- empty and error states;
- S2 reads its filters from the query string and sends them to the API. It writes them back into the URL;
- S3 shows the response as text and check statuses as words, and has no write controls;
- S17 lists features with their state as a word.

**End-to-end tests (Playwright, Chromium)** against the real service and Postgres. `web/e2e/serve.py` evaluates and compares `cases/`, evaluates the hostile fixture, ingests both (the fixture as dataset `hostile`), then serves `web/dist`. Point `EVALS_DATABASE_URL` at a throwaway database, as CI does. Stored results cannot be deleted. Because of this, the fixture evaluation stays in a database that you use, and as the newest it becomes the UI's default view.

| Test | Shows |
|---|---|
| S1 verdict counts | `report.json` says 34 PASS, 7 BORDERLINE, 14 FAIL, and the tiles show exactly those (exit criterion 1) |
| S4 regression | S1 says "Regressions: 1 (cleanup_regression)"; S4 has "Regressions (1)" with a link to the case (exit criterion 1) |
| S3 failed checks | For `cleanup_regression/v2/t3`, the verdict, the number of checks, and each failed or partial check's word and reason equal `report.json` (exit criterion 1) |
| Hostile markup (PL23.R2) | [tests/fixtures/web/hostile/hostile.json](../../../tests/fixtures/web/hostile/hostile.json) puts `<script>`, `<img onerror>`, `javascript:` links, `<svg onload>` and `<iframe srcdoc>` in the request, response, tool name, arguments and error. All show as text; `main` has no `script`, `img`, `iframe`, `svg` or `javascript:` link; `window.__pwned` is unset; no dialog opened; no CSP violation; the page carries the CSP header |
| Keyboard (PL23.R7) | The first Tab reaches "Skip to content", and Enter moves focus to `main` |
| API 404 and deep links | `/api/v1/nothing-here` is a JSON `not_found`; `/runs?verdict=FAIL` loads the app |
| Each screen (PL23.R7, PL23.R9) | S1, S2, S3, S4 with bisect, S5, S7, S17 and Not found. No axe violations for WCAG 2.0, 2.1 and 2.2 A and AA. No sideways scroll at 1280 × 800 |
| The hostile run | No axe violations either |

**Service tests** (`tests/test_service.py`):
- `WebServing`, which needs FastAPI but no database. It checks these items:
  - files and client routes;
  - the security headers on UI, asset and API responses;
  - `/api` paths never fall back to the UI;
  - encoded `..` cannot reach a file outside the folder;
  - no UI without a built folder.
- `LateComparison`: the ingest fix above.

**Features file** (`tests/test_features.py`, standard library): ids, names and milestones in `features.json` equal the traceability table in section 13 of the platform spec; statuses are `built`, `in progress` or `design`, and features of later milestones are `design`; every spec link names a real heading.

**Static checks.** `tsc --noEmit` and ESLint are clean. A probe file confirmed each banned HTML-injection pattern is reported. The build has no inline script, and its only absolute URLs are library string constants (SVG namespaces, error-help links), not requests.

**CI** gets a **Web UI** job with these steps:

- a Postgres service container and the service packages;
- `npm ci` and `npm audit --omit=dev --audit-level=high`;
- lint, type-check and unit tests;
- a check that `openapi.json` and `schema.ts` match a new generation;
- build, Chromium, and the end-to-end tests.

The Playwright report is uploaded when a test fails.

## Changes for users

- `python -m evalservice serve` now serves the UI at `/` when `web/dist` is built.
- `python -m evalservice openapi` prints the service's OpenAPI file with no database.
- `GET /api/v1/evaluations/{id}/runs` accepts `case_id`.
- Ingest adds a newly supplied comparison to an evaluation that is already stored.
- Every service response carries the CSP and the two other security headers.

## Differences from the plan, and limits

- **One pull request.** The plan split the UI over PRs 9 and 10; it lands with the rest of M1 in PR #4, as the owner asked for one PR per milestone.
- **S6 is not in M1.** The plan said "S1–S7"; S6 is the Marketplace (PL10, M6). M1 has S1–S5, S7 and S17.
- **The review queue is a section of S1,** not the S8 screen. S8 needs the M2 review panel.
- **PL23.R4 (hide actions that the role cannot take)** has nothing to hide in M1. There are no roles and no write controls. A unit test checks that S3 has no buttons that write.
- **WCAG 2.2 AA (PL23.R7)** is checked by axe and one keyboard test. Automated checks find only part of the WCAG failures; a manual screen-reader and keyboard walk-through belongs to the M1 exit checklist.
- **PL23 stays "in progress"** on S17: the M1 part is built, and later milestones add screens.
- **Chromium only** in the end-to-end tests. Firefox and WebKit can be added as Playwright projects.
- **Automated dependency-update pull requests,** listed in the plan's risks, are not set up yet. The lockfile, `npm ci` and the audit step are.
