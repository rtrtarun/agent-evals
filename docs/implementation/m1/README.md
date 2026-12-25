# M1 Insight: implementation notes

The plan is [milestones/m1-insight.md](../../milestones/m1-insight.md). These notes record what was built, stage by stage, and why.

| Stage | Note | Status |
|---|---|---|
| M1.1 Run manifest (PL4) | [01-run-manifest.md](01-run-manifest.md) | Built |
| M1.3 Dataset versions and splits (PL12) | [02-dataset-splits.md](02-dataset-splits.md) | Built |
| M1.4 Regression bisect (PL13) | [03-bisect.md](03-bisect.md) | Built |
| M1.5 Trajectory expectations (PL26) | [04-trajectory-check.md](04-trajectory-check.md) | Built |
| M1.6 Pull-request comments (PL24) | [05-pr-comments.md](05-pr-comments.md) | Built; verified on PR #4 |
| M1.7 pytest plugin (PL25) | [06-pytest-plugin.md](06-pytest-plugin.md) | Built |
| M1.8 OpenAPI and MCP (PL27) | [07-openapi-mcp.md](07-openapi-mcp.md) | Built (core server); the service's file comes with M1.2 |
| M1.2 Service and Postgres store | [08-service-store.md](08-service-store.md) | Built |
| M1.9 React UI (PL23) | [09-react-ui.md](09-react-ui.md) | Built |

The order differs from the plan's numbering. The stages that touch only the core (`evalsuite/`) come first, because the service and the UI read what they produce.

## M1 at a glance

```mermaid
flowchart LR
    subgraph core["evalsuite/ (standard library only)"]
        MAN["manifest"] --- DS["datasets, splits"]
        BIS["bisect"] --- C12["C12 trajectory"]
        PR["PR comment"] --- PT["pytest plugin"]
        OA["OpenAPI, MCP"]
    end
    subgraph svc["evalservice/ (FastAPI, Postgres)"]
        ING["ingest"] --> DB[("Postgres")]
        DB --> API["read API /api/v1"]
    end
    subgraph web["web/ (React)"]
        UI["screens S1-S7, S17"]
    end
    core --> ING
    API --> UI
```
