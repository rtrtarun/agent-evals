# Backlog: M1 to M4 leftovers

After M4, the owner asked for one pull request before M5 starts. It finishes every item of M1 to M4 that was in progress or left out. The owner's decisions on 2026-12-26:

- **New dependencies approved:**
  - the Langfuse SDK in the service image;
  - the OpenAI SDK;
  - Ollama called through httpx only (no new package);
  - the Grafana ClickHouse plugin.
- **Accepted as built:**
  - the specification edit that documents `cost_usd` and `latency_ms` as optional, verdict-free run fields (in `report.json` only when recorded);
  - D10 and judge calibration from stored results;
  - the alert and online tick in the worker.

  Recorded in [milestones/decisions.md](../../milestones/decisions.md#choices-made-during-m4-accepted-after-it-2026-12-26) in B13.
- **C5 and C6 wording gaps** found by the M4 safety review are fixed here.
- **Untagged online traces** take a per-tenant default request type set in Settings. The 5% rate and the daily cap stay fixed.

Each stage is one commit with its note here, in the layout of [the implementation notes](../README.md).

| Stage | Note | Status |
|---|---|---|
| B1 C5 and C6 wording gaps | [01-c5-c6.md](01-c5-c6.md) | Built: new claim and proposal forms, no M1.10 rule loosened, no sample verdict changed |
| B2 Webhook signatures (PL18) | [02-webhook-signing.md](02-webhook-signing.md) | Built: a secret per webhook rule, shown one time; Standard Webhooks headers on every post |
| B3 Langfuse export as a job (PL5) | [03-langfuse-export-job.md](03-langfuse-export-job.md) | Built: `export_inputs` stored at ingest, a `langfuse_export` handler that uses the tenant's integration, the Langfuse SDK in the image and CI; PL5 is built |
| B4 OpenAI and Ollama providers | [04-model-providers.md](04-model-providers.md) | Built: the model integration takes anthropic, openai or ollama; synthetic drafts and the judge job use it; Ollama over httpx, behind the operator's `EVALS_OLLAMA_HOSTS` |
| B5 Version map from Langfuse prompts (PL16) | [05-langfuse-prompts.md](05-langfuse-prompts.md) | Built: `python -m evalsuite versions --from-langfuse PROMPT` writes `versions.json` from prompt labels; runs still read only the file |
| B6 Draft sampling (PL21.R7, PL28.R4) | [06-sampling.md](06-sampling.md) | Built: a random share and new tool names on any import; cluster keys stored with online scores, so an import can read the live traces of a failure cluster; an import form on S12 |
| B7 Storage limit per tenant (PL1.R5) | [07-storage-limit.md](07-storage-limit.md) | Built: `storage_mb` with the other limits; the worker measures each tenant's rows hourly; new writes get `507 storage_full` at the limit |
| B8 SIEM stream, annotation-queue mirror, SCIM (PL3.R5, PL11.R6, PL2.R5) | [08-integrations.md](08-integrations.md) | Built: B8.1 SIEM stream built (audit rows as HEC events, at least one time, off until `EVALS_SIEM_URL` is set); B8.2 annotation-queue mirror built (a `langfuse_annotation` job adds the review queue's exported traces to a Langfuse queue); B8.3 SCIM built (SCIM 2.0 `Users` with an admin API key; a pushed user waits for their first sign-in) |
| B9 ClickHouse datasource, spend metric, cost and latency summary (PL6.R4, PL15) | [09-spend-costs-clickhouse.md](09-spend-costs-clickhouse.md) | Built: judge spend, today's spend and the limit in `/metrics`; `GET /evaluations/{id}/costs` and a table on S2; Langfuse's ClickHouse in Grafana through a read-only user, with a score-trend dashboard checked in CI against ClickHouse |
| B10 Members "last seen" and a review inbox | [10-last-seen-inbox.md](10-last-seen-inbox.md) | Built: `memberships.last_seen_at` through a narrow definer function, shown on S15; `GET /review-inbox` and an inbox screen over each dataset's newest evaluation |
| B11 Judge criteria from the CLI, criteria versions in the job, a suggested rubric (PL14) | [11-judge-criteria.md](11-judge-criteria.md) | Built: `--judge-criteria FILE` runs a candidate offline, with its own cache keys and its version in the manifest; the judge job takes a saved `criteria_version`; `judge-criteria/suggested-lookup.json` ships switched off |
| B12 Default request type for online traces (PL22) | [12-online-default-type.md](12-online-default-type.md) | Built: `default_request_type` in the online settings (never `cleanup_confirmed`), used only for traces without a type tag, and marked on each score |
| B13 Records, runbooks for real-system checks, counts | [13-records-runbooks.md](13-records-runbooks.md) | Done: the accepted M4 choices recorded; `deploy/vm/real-system-checks.md` and `smoke.sh` for the checks that need a VM; PL1, PL2, PL3 and PL11 built |
| B14 Wording edge cases, generated cases, loud failures | [14-wording.md](14-wording.md) | Built: an external review found that "999 dollars" and "10 percent" passed C2. 953 labelled wording runs, 5 known misses for the owner. C2 reports figures that it cannot read. B15, a semantic layer, is planned |
