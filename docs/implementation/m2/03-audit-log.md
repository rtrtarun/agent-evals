# M2.4 Audit log (PL3) and D6 retention

**Status: built.** SIEM forwarding (PL3.R5, a should) is not built here. It came in [backlog B8.1](../backlog/08-integrations.md#b81-audit-log-to-a-siem-pl3r5).

| | |
|---|---|
| Code | [audit.py](../../../evalservice/audit.py), [retention.py](../../../evalservice/retention.py), the write routes in [app.py](../../../evalservice/app.py) and [accounts.py](../../../evalservice/accounts.py), commands in [`__main__.py`](../../../evalservice/__main__.py) |
| Migration | [0005_audit.sql](../../../evalservice/migrations/0005_audit.sql) |
| Tests | [tests/test_team.py](../../../tests/test_team.py) `AuditLog` (10 tests) |
| Plan | [m2-team.md M2.4](../../milestones/m2-team.md#m24-audit-log-pl3) |

## Why

From M2 on, people and keys change shared data: they start evaluations, add members, and create or revoke keys. Later stages add reviews, tenant exports and deletes. Two questions then need answers that hold up:

1. Who did what, and when?
2. Has anyone changed that record since?

A plain log table answers the first. It does not answer the second, because whoever can write the table can rewrite history. The service also writes its own log, so the log must be append-only for the service, and verifiable by anyone who reads it.

## High-level design

```mermaid
flowchart LR
    R["write route"] -->|"one transaction"| CH["the change<br/>(evaluation, member, key)"]
    R -->|"same transaction"| REC["audit.record()"]
    REC -->|"SELECT ... FOR UPDATE"| H[("audit_heads<br/>tenant: seq, hash")]
    REC -->|"INSERT"| E[("audit_events<br/>seq n, prev_hash = hash n-1")]
    V["POST /audit/verify<br/>audit-verify"] -->|"walk by seq,<br/>recompute each hash"| E
    V --> H
```

- **One chain per tenant.** Row `n` stores `prev_hash`, the hash of row `n-1`; row 1 stores 64 zeros. Its own `hash` is the sha256 of the canonical JSON of every field, `prev_hash` included.
  - Changing any field of a stored row changes its hash, which is caught at that row.
  - Removing a row leaves a gap in `seq` and a `prev_hash` that no longer matches.
  - Removing rows from the end is caught by the head, which still holds the last `seq` and `hash`.
- **Same transaction.** `record()` runs as a savepoint inside the route's transaction. If the change is rolled back, so is the audit row. If the audit insert fails, the change is rolled back.
- **Ordering.** The tenant's head row is locked with `SELECT … FOR UPDATE` while a row is added, so concurrent writers get consecutive `seq` numbers and correct `prev_hash` values. Tenants never wait for each other.

## Low-level design

### Migration `0005_audit.sql`

| Table | Columns | Access |
|---|---|---|
| `audit_events` | `tenant_id`, `seq`, `at` (text), `actor`, `action`, `target`, `input_hash`, `prev_hash`, `hash`; key `(tenant_id, seq)` | `evals_app` and `evals_platform`: SELECT and INSERT only (PL3.R3). Row-level security per tenant |
| `audit_heads` | `tenant_id`, `seq`, `hash` | SELECT, INSERT, UPDATE. Row-level security per tenant |

Neither table references `tenants`, so a deleted tenant's audit rows stay (D6, PL1.T2). `at` is stored as text (`2026-12-25T10:11:12.123456Z`), exactly as hashed, so verification never depends on how Postgres formats a timestamp.

### `audit.py`

```python
record(conn, ctx, action, target, data)  # -> row; call inside scoped.tx (same transaction)
events(conn, ctx, actor, action, since, until, before, limit)   # newest first
verify(conn, ctx)  # -> {valid, checked, first_seq, head_seq, broken: {seq, reason} | None}
input_hash(data)   # sha256 of canonical JSON, with key/secret/password/token values masked
```

- **`input_hash`** proves what input the action received, without storing it. Values of fields named `key`, `secret`, `secret_key`, `private_key`, `password` or `token` are replaced by `[secret]` before hashing, so the hash cannot be used to test guesses of a secret.
- **The actor** is `user:<id>`, `key:<key_id>`, `local` or `cli`, from the `TenantContext`.

**Recorded actions** (PL3.R1), one row per accepted request:

| Action | Target | Route |
|---|---|---|
| `evaluation.start` | `evaluation:<id>` | `POST /evaluations`. Recorded also when the outcome is `exists`; the outcome is in the hashed input |
| `member.add`, `member.role`, `member.remove` | `user:<id>` | `/members` |
| `api_key.create`, `api_key.revoke` | `key:<key_id>` | `/api-keys` |

Reviews (M2.5) and tenant exports and deletes (M2.2) add their own actions. A refused request (4xx) leaves no row.

**`verify`** walks the rows in `seq` order. For each it reports the first of these problems:

- the first row is `seq` 1 but does not start from 64 zeros;
- there is a gap in `seq` ("rows a to b are missing");
- `prev_hash` does not match the previous row;
- the recomputed hash differs ("the row was changed after it was written").

Finally it compares the last row with the head, to catch rows removed from the end. A chain that starts above `seq` 1 is valid and reported in `first_seq`: rows past seven years were removed by retention.

### Routes and commands

| Route or command | Who | Returns |
|---|---|---|
| `GET /api/v1/audit?actor=&action=&from=&to=&before=&limit=` | maintainer, admin | Rows newest first; `before` (a `seq`) pages back; `limit` is at most 1000 |
| `POST /api/v1/audit/verify` | maintainer, admin | The verification report. It only reads, so it writes no audit row itself |
| `python -m evalservice audit-verify --tenant T` | operator | Exit 0 if intact, 1 with the broken row on stderr |
| `python -m evalservice retention [--dry-run]` | operator | Rows deleted (or due) per table |

### Retention (D6 A: runs 1 year, audit 7 years)

`retention.py` is a command, not a route; a test checks that only `__main__.py` imports it. It works as the new role `evals_retention`, whose row-level policies match only rows past their limit:

- `audit_events`: `at::timestamptz < now() - 7 years`.
- `evaluations`: `ingested_at < now() - 1 year`.
- `manifests`, `run_results`, `check_results`, `judge_results`, `comparisons`: rows of such an evaluation.

The command's `DELETE` statements therefore have no `WHERE`. Postgres decides what is old enough, and cannot be asked to delete anything younger. Children are deleted before parents. Dataset versions are kept, since they are small and evaluations of other ages refer to them. D6's "drafts 90 days" applies to the draft cases of M3.

## Alternatives

| Option | Why not |
|---|---|
| One global chain | Every tenant's writes would queue on one lock, and a tenant's export would contain hashes covering other tenants' rows |
| Database triggers to write the log | The trigger would not know the actor or the request input without passing them through session settings. Explicit `record()` calls in the same transaction are visible in the code, and a test makes sure none is missing |
| `timestamptz` for `at` | Text avoids any formatting difference between write and verify. Retention casts it for its comparison |
| Store the full input | Inputs include case files and personal data. A hash proves the input without keeping it |
| Signing rows with a server key | Needs key management, and an attacker with the server has the key. Chaining plus an external copy (SIEM, PL3.R5) is the usual answer |

## Verification

| Test | Shows |
|---|---|
| `test_pl3_t1_each_write_route_adds_exactly_one_row` | **PL3.T1.** The test builds the list of write routes from the app and requires a call for each, so a new write route fails this test until it is covered. Each call adds exactly one row, and the newest five actions come back in order |
| `test_a_refused_write_adds_no_row` | A 404 revoke and a 400 evaluation add nothing |
| `test_rows_record_who_what_and_a_masked_input_hash` | Actor `user:<id>`; target `key:…`; `input_hash` equals the hash of the request body; masked secrets hash the same whatever their value |
| `test_pl3_t2_a_changed_row_breaks_the_chain_at_that_row` | **PL3.T2.** An owner edits row 3 directly in SQL; verify fails at row 3, "changed" |
| `test_removed_rows_are_detected_in_the_middle_and_at_the_end` | Deleting the last row fails at 6 (head check). Deleting row 3 fails at 4, "missing" |
| `test_pl3_t3_viewers_and_authors_cannot_read_the_audit_log` | **PL3.T3.** 403 for viewer and author on both routes; 200 for maintainer |
| `test_pl3_r3_the_service_cannot_change_or_delete_audit_rows` | `UPDATE` and `DELETE` as `evals_app` raise `InsufficientPrivilege` |
| `test_50_parallel_writers_leave_a_valid_chain` | 50 writes from 10 threads: valid, 50 rows, head at 50 |
| `test_d6_retention_deletes_only_rows_past_their_limit` | Nothing is due at first. An evaluation backdated 400 days is deleted with its runs; audit rows are kept |
| `test_a_chain_trimmed_by_retention_still_verifies` | Rows 1 and 2 removed: valid, `first_seq` 3 |

On the local M1 development database, `migrate` applied `0003` to `0005` over the existing data. `audit-verify --tenant local` then reported "0 audit rows, chain intact", and `retention --dry-run` found nothing due.

Totals: 196 tests. Without the optional packages and a database, 62 skip: 53 of them are service tests, and 48 of those need Postgres.

## Changes for users

- Maintainers and admins can read and verify their tenant's audit log over the API. Screen S14 comes with the UI stage.
- Operators have `audit-verify` and `retention`. Run `retention` daily, for example from cron.

## Differences from the plan, and limits

- **No SIEM forwarding** (PL3.R5, a should). It would send rows off the machine, which needs approval, and nothing is configured yet. Built in [backlog B8.1](../backlog/08-integrations.md#b81-audit-log-to-a-siem-pl3r5), off until the operator sets `EVALS_SIEM_URL`.
- **The database owner can still rewrite the whole chain.** Someone with owner rights who recomputes every hash after their edit, and the head, leaves a chain that verifies. The chain proves integrity against the service and its role, not against the database superuser. An external copy (SIEM), or publishing the head hash somewhere else, closes that gap.
- **Rows removed from the start look like retention.** A chain that begins above `seq` 1 is reported in `first_seq`, not as a break. Within the first seven years of a tenant, a `first_seq` above 1 is a sign of tampering, and the S14 screen will show it.
- **Sign-in, sign-out and tenant switches are not audited.** They change no tenant data and have no tenant at sign-in. They can be added as user events if the security review asks.
