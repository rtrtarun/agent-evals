# B7 Storage limit per tenant (PL1.R5)

**Status: built.** A service admin can cap how much a tenant keeps. The worker measures every tenant every hour. At the limit, new writes stop with `507 storage_full` until data is deleted or the limit is raised. PL1.R5 asks for three limits: evaluations per hour (M2.2), judge spend per day (M4.5), and storage, which is this stage.

| | |
|---|---|
| Code | `measure_storage`, `check_storage`, `StorageFull` and `storage_mb` in `set_limits` and `listing`, in [tenants.py](../../../evalservice/tenants.py); the 507 handler and the check on `POST /evaluations` in [app.py](../../../evalservice/app.py); the check on `POST /imports` ([imports.py](../../../evalservice/imports.py)), `POST /drafts/generate` ([synth.py](../../../evalservice/synth.py)), `POST /online/traces` and the online poll ([online.py](../../../evalservice/online.py)); the measurement in the worker tick ([__main__.py](../../../evalservice/__main__.py)) |
| Migration | [0025_storage.sql](../../../evalservice/migrations/0025_storage.sql): `tenant_limits.storage_mb` and `tenant_storage` |
| Routes | `PUT /api/v1/tenants/{id}/limits` takes `storage_mb`; `GET /api/v1/tenants` shows `storage_mb`, `storage_bytes` and `storage_measured_at`; error code `storage_full` (507) |
| UI | "Storage MiB" in each tenant's limit form, and the last measurement under it ([SettingsAdmin.tsx](../../../web/src/pages/SettingsAdmin.tsx)) |
| Tests | 2 in [test_team.py](../../../tests/test_team.py), 1 in [test_online.py](../../../tests/test_online.py), all Postgres; 1 web test in [team.test.tsx](../../../web/src/pages/team.test.tsx) |

## 1. Why

One VM serves every tenant from one Postgres. A tenant that stores without bound can fill the disk for all of them. M2.2 left the storage limit out because it assumed object storage. Everything the service keeps is in Postgres, so the limit can measure rows directly.

## 2. High-level design

```mermaid
flowchart LR
    W["worker tick<br/>(every minute)"] -->|"at most hourly"| M["measure_storage<br/>sum(pg_column_size(row))<br/>per tenant, every tenant table"]
    M --> S[("tenant_storage<br/>bytes, measured_at")]
    L[("tenant_limits.storage_mb")] --> C{"check_storage"}
    S --> C
    C -->|"under, or no limit,<br/>or not measured"| OK["write goes on"]
    C -->|"bytes ≥ limit"| F["507 storage_full<br/>(poll: skipped, cursor kept)"]
```

## 3. Low-level design

- **Measurement.** `measure_storage` sums `pg_column_size(row)` over every table in `DELETE_ORDER` and the audit tables, grouped by tenant. It runs as `evals_platform`, in `tenants.py`, the one module permitted to leave the tenant scope.
  - The worker's tick calls it every minute. It measures only when the oldest measurement is an hour old, or when a tenant has none yet.
  - Each tenant's row is replaced. A measurement is a gauge, not a result, so the insert-only rule for results does not apply.
  - The figure is the size of the row data. It leaves out indexes, TOAST overhead and dead rows, so it is less than the disk use. But it grows with what the tenant stores. That is what the limit needs.
- **The limit.** `storage_mb` sits with the other limits in `tenant_limits`, set by a service admin through `PUT /tenants/{id}/limits` and audited as `tenant.limits`. Null means no limit.
- **The check.** `check_storage` reads the limit and the last measurement, one row each. With no limit, or no measurement yet, the write goes on. At `bytes ≥ storage_mb × 1 MiB` it raises `StorageFull`, which the app answers with `507 storage_full` and a message that says what to do.
- **Where it applies.** Every request that makes a tenant's data grow:
  - `POST /evaluations`, after the hourly limit;
  - `POST /imports` and `POST /drafts/generate`, before the job is queued;
  - `POST /online/traces`.
  - The online poll skips a full tenant and logs `online.storage_full`. It leaves the cursor where it was, so the traces are read after there is room.
- **Not checked.** Reads, deletes and the judge are not checked. Judge results are small, and judge spend has its own limit. The operator's `ingest` and `import-traces` commands are not checked either: the operator runs the server.

## 4. Alternatives

- **Measure at every write.** Rejected: a sum of a large tenant's rows on each request makes writes slow as the tenant grows. One hourly scan per tenant table costs little on the M2 VM, and a check reads one row.
- **Count bytes as rows are inserted.** Rejected: there are a dozen insert sites, and retention and tenant deletes must all subtract. A periodic measurement is always right after the next tick.
- **`pg_total_relation_size` per table.** Not per tenant: tenants share tables.

## 5. Verification

| Test | Shows |
|---|---|
| `test_pl1_r5_storage_is_measured_per_tenant_once_an_hour` | An evaluation adds bytes. Every tenant is measured. A second call in the hour measures nothing, but a new tenant is measured immediately. `GET /tenants` shows the bytes and the time |
| `test_pl1_r5_a_storage_limit_stops_writes_at_the_last_measurement` | Not measured yet: the write goes through. Under the limit: it goes through. At 2 MiB of 2 MiB: `POST /evaluations` and `POST /imports` get 507 `storage_full`, and no job is queued. Another tenant is not affected. A limit of 0 is refused. Lifting the limit lets writes through |
| `test_pl1_r5_a_full_tenant_is_not_polled_and_keeps_its_cursor` | The poll reads nothing from Langfuse, logs `online.storage_full` and leaves the cursor. `POST /online/traces` gets 507. Lifted, the poll queues the trace |
| `test_pl15_r3_...` (updated) | The limits response includes `storage_mb` |
| Web | The form sends `storage_mb`, and the row shows "Storage: 3.1 MiB, measured 2026-12-26 09:00 UTC." or "not measured yet" |
| Full suite | 538 tests, 2 skipped with every package and the database. With system Python, 249 skip |

## 6. Changes for users

- Service admins set "Storage MiB" next to the other limits in Settings, and see each tenant's last measurement.
- A tenant at its limit gets `507 storage_full` on new evaluations, imports, draft generation and online traces. Current data stays readable, and deletes still work.

## 7. Limits

- The measurement is up to an hour old. Because of this, a tenant can pass its limit by up to an hour of writes.
- Jobs queued before the limit was reached still run and store their results.
- Row bytes, not disk bytes: indexes and bloat are not counted. The limit is a fair share between tenants, not a disk quota.
