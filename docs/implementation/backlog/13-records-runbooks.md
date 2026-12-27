# B13 Records, real-system runbooks and final statuses

**Status: done.** The last backlog stage changes no behaviour. It does four things:

- records the owner's decisions;
- gathers every check that needs a real system into one runbook, with a script for the automated part;
- fixes stale lines in the notes;
- sets the final statuses.

| | |
|---|---|
| Records | "Choices made during M4, accepted after it" in [milestones/decisions.md](../../milestones/decisions.md#choices-made-during-m4-accepted-after-it-2026-12-26); "Backlog decisions" in [decisions.md](../../decisions.md) |
| Runbook | [deploy/vm/real-system-checks.md](../../../deploy/vm/real-system-checks.md) and [deploy/vm/smoke.sh](../../../deploy/vm/smoke.sh), with a row in the VM [README](../../../deploy/vm/README.md)'s day-to-day table |
| Statuses | PL1, PL2, PL3 and PL11 are now `built` in [features.json](../../../evalservice/features.json), which the Status screen (S17) shows |
| Notes | The M2 and M4 tables, and the stale S16 alert line in [06-screens.md](../m2/06-screens.md). Also the text of the accepted specification edit in the [backlog README](README.md) |

## 1. Records

The owner did these things:

- accepted three choices made during M4 as built;
- chose what to do with live traces without a type tag;
- approved four packages;
- asked for the C5 and C6 fixes.

[milestones/decisions.md](../../milestones/decisions.md) now lists each one, linked to the note that carried it out.

The backlog README said the accepted specification edit "keeps `cost_usd` and `latency_ms` out of `report.json`". That was wrong. The edit documents them as optional, verdict-free run fields that `report.json` carries only when they are recorded, as section 4 of the specification says. The wording is fixed.

## 2. Real-system checks

Each stage note lists what it did not check. Most of these items need the owner's VM, domain, identity provider, bucket or accounts. [real-system-checks.md](../../../deploy/vm/real-system-checks.md) gathers them in one place:

- **`smoke.sh`**, the automated part. It is read-only, and it runs on the VM from `deploy/vm`. It checks:
  - the containers;
  - TLS from a public CA, the redirect to HTTPS, HSTS and no `Server` header;
  - the host check (SR-2);
  - that `/metrics` needs its token, and that the Prometheus target is up;
  - API key reads, and a 401 without a key;
  - the Grafana dashboards, and the ClickHouse panels when a Langfuse project is given;
  - one tenant's audit chain;
  - that a backup exists. With `--restore`, it also tests a restore into a scratch database.

  Each check prints PASS, FAIL or SKIP, and the exit code is the number of failures.
- **Seventeen manual checks.** Each has its steps, what counts as a pass, the note it comes from, and an empty result column. They include:
  - sign-in with the real identity provider, and PL1.T1 and PL2.T1 on the VM;
  - a person who reviews the sample queue;
  - the M2 security review on the VM;
  - off-site backups;
  - alert mail and signed webhooks in five minutes;
  - traces, judge calls, the suggested rubric, online evaluation, export, the mirror, redaction, SCIM, SIEM, ClickHouse, MCP and load.

**Not run.** None of the checks has been run on a VM, because none is available. `smoke.sh` was syntax-checked with `bash -n` and dry-run on a machine with no stack. Each check failed or skipped with its own message. The exit code was the number of failures.

## 3. Statuses

These features stayed "in progress" only because of their "should" requirements, which the backlog built:

| Feature | The requirement | Built in |
|---|---|---|
| PL1 | R5: per-tenant limits for evaluations per hour, judge spend per day, and storage | M2.2, M4.5 and B7 |
| PL2 | R5: SCIM | B8.3 |
| PL3 | R5: SIEM | B8.1 |
| PL11 | R6: the Langfuse mirror | B8.2 |

All four are now `built`. Built means the code and its tests, not a check on a real system; those checks are in the runbook. PL23, the platform UI, stays "in progress", because M5 and M6 add screens.

With B13, the M1 to M4 backlog is done. M5 starts only after the owner and the team discuss its scope.
