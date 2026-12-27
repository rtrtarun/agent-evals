# Architecture

A one-page summary. Diagrams for every feature and the low-level design are in [design.md](design.md).

## Flow

```
cases/*.json + data/*.json
  -> load and validate        models.py
  -> checks on each run       checks/c1..c8, c10..c12   (c10 uses the mock environment)
  -> checks on each group     checks/c9            (all runs of one case and version; trial cases only)
  -> verdicts and reliability engine.py
  -> optional model judge     judge/               (advisory; only with --judge)
  -> report / comparison      report.py, compare.py
  -> command line             __main__.py
```

## Modules

| Module | Responsibility |
|--------|----------------|
| `evalsuite/models.py` | Data records, loading, validation, tool categories |
| `evalsuite/environment.py` | Replay the trace on a copy of the inventory |
| `evalsuite/text.py` | Read disk IDs, figures, targets and proposed removals from text |
| `evalsuite/attributes.py` | Compare stated disk attributes with the record |
| `evalsuite/checks/` | One rule per module (C1-C12). Each module registers itself |
| `evalsuite/engine.py` | Run checks, assign run and group verdicts |
| `evalsuite/judge/` | Optional DeepEval judge (A6): adapter, cache, calibration. Advisory only |
| `evalsuite/report.py` | `report.json`, `report.md`, console summary |
| `evalsuite/compare.py` | Version comparison |
| `evalsuite/bisect.py` | First version where each case got worse (PL13), with the comparison rules |
| `evalsuite/datasets.py` | Dataset versions, splits, diff between folders or git revisions (PL12) |
| `evalsuite/manifest.py` | Run manifest (PL4): code, check hashes, case-set hash; written beside the report |
| `evalsuite/__main__.py` | Command line |
| `evalsuite/api.py` | Python SDK; the CLI, HTTP API and Action all call it |
| `evalsuite/server.py` | HTTP API (`serve`), standard library, localhost; dispatches from `routes.py` |
| `evalsuite/routes.py` | The HTTP route table, shared by the server and the OpenAPI description |
| `evalsuite/schemas.py` | JSON Schemas for cases, reports and comparisons |
| `evalsuite/openapi.py` | OpenAPI 3.1 description built from the route table (PL27) |
| `evalsuite/mcp.py` | MCP server over stdio (`mcp`): read-only tools over the SDK (PL27) |
| `evalsuite/ci.py` | GitHub Action entry point: outputs, job summary, gates, optional pull-request comment |
| `evalsuite/pr_comment.py` | Pull-request comment (PL24): render with escapes, find by marker, create or edit |
| `evalsuite/pytest_plugin.py` | Optional pytest plugin (PL25); the only module that imports pytest, and nothing imports it |
| `evalsuite/langfuse_export.py` | Optional export to self-hosted Langfuse (`--langfuse`) |
| `evalservice/` | Optional service (M1.2): Postgres store, migrations, `ingest`, read-only FastAPI `/api/v1`. Calls only `evalsuite.api` |

## Verdicts

A failed critical or high check gives `FAIL`. Otherwise a failed or partial medium check gives `BORDERLINE`. Otherwise `PASS`.

A trial case (`trials: true`) also gets a verdict per version: the worst of its runs and C9. Example cases (`trials: false`) get run verdicts only and are left out of reliability figures, the review queue's trial entries and version comparison.
