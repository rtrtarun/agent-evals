# M0 Foundation: what is built

**Status: done.** This page is the baseline the later plans build on. What M0 delivered, and where, is in [platform-spec.md section 4](../platform-spec.md#4-m0-foundation-done).

## What later milestones reuse

| Part | Module | Reused by |
|---|---|---|
| Case parser and validation | `evalsuite/models.py` | Every milestone. M1 adds `split` and `expected_tool_calls`, M3 adds `tags` and `source`, and M6 adds `turns`. |
| Checks C1–C11 and the verdict rule | `evalsuite/checks/`, `evalsuite/engine.py` | Every milestone. No milestone changes the verdict rule; M1 adds C12 and M6 adds C13. |
| Mock environment | `evalsuite/environment.py` | Trace import (M3) and online scoring (M5) fill the inventory from recorded tool results. |
| Reports, reliability, review queue | `evalsuite/report.py` | UI (M1), review (M2), metrics (M4) |
| Version comparison | `evalsuite/compare.py` | Bisect (M1), alerts (M4) |
| Advisory judge and cache | `evalsuite/judge/` | Judge jobs (M4), alignment (M4), synthetic drafts (M3) reuse its provider adapters |
| SDK | `evalsuite/api.py` | The only way later code grades. The service in M2 calls it and nothing else. |
| HTTP API | `evalsuite/server.py` | Stays for the M0 routes. M1 adds a route table for its OpenAPI file; the `/api/v1` routes and the React UI live in the new service. |
| GitHub runner | `action.yml`, `evalsuite/ci.py` | Pull-request comments (M1), releases (M5), Marketplace (M6) |
| Langfuse export | `evalsuite/langfuse_export.py`, `deploy/langfuse/` | Per-tenant projects (M2), trace import (M3), online write-back (M5) |

## What M0 guarantees that later plans must keep

- 63 tests pass (2 skip without DeepEval), with no label mismatches.
- The sample suite gives 55 runs: 34 PASS, 14 FAIL and 7 BORDERLINE. A comparison of `v1` with `v2` gives 1 regression.
- `report.json` is byte-identical across runs, and CI checks that the committed reports are current.
- The core imports only the standard library. The judge and the Langfuse export are optional and imported only when asked for.

Every later plan has an exit check that these still hold.
