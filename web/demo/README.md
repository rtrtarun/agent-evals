# Website demo of the web UI

The website shows the web UI with the committed sample results: 11 cases and 55 runs. The demo is read-only. It has no server and no database.

## How it works

1. The workflow `.github/workflows/pages.yml` starts Postgres and the real service.
2. `demo/serve.py` evaluates `cases/` and stores the result as dataset `cases`.
3. `demo/record.ts` opens each screen and each link that a viewer can see. It keeps each successful `GET /api/v1` answer in `demo/out/api.json`.
4. The workflow builds the UI again with `VITE_DEMO=1`.
5. In that build, `src/demo.ts` answers each `/api/v1` read from `api.json`.

The demo build has these differences:

- It uses hash addresses (`#/runs`), because GitHub Pages cannot send every path to `index.html`.
- The reader is a viewer. Screens for authors, maintainers and admins do not show.
- A write gets HTTP 403 with the message "read-only demo".
- A read that the recorder did not keep gets HTTP 404 with a message. For example, a filter combination that no link opens.

The screens do not change. They show only what the recorded API answers contain, as in the real service.

## Run the recorder on your computer

You need the items in [Service with Postgres](../../README.md#service-with-postgres) and a throwaway database.

```bash
cd web
npm ci && npm run build
npx playwright install chromium
EVALS_DATABASE_URL=postgresql://... npx playwright test -c demo/playwright.config.ts
VITE_DEMO=1 npx vite build --base ./ --outDir ../_site/demo --emptyOutDir
cp demo/out/api.json ../_site/demo/
cp -r ../site/. ../_site/
python -m http.server -d ../_site 8080      # open http://127.0.0.1:8080/
```

## Publish

The workflow builds the site on each pull request and on each push to `main`. It deploys only from `main`. The repository setting Pages > Source must be "GitHub Actions".
