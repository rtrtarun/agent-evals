# Self-hosted Langfuse for the export

This runs Langfuse on your own machine with Docker, then sends the evaluation results to it. Data goes only to `127.0.0.1`.

Tested on 2026-12-24 with Langfuse 4.105.0, SDK 5.3.0 and Docker Desktop with 8 GB of memory. Langfuse suggests 16 GB; 8 GB was enough for this test.

## Start Langfuse

Run these from this folder:

```bash
curl -fsSL -o docker-compose.yml \
  https://raw.githubusercontent.com/langfuse/langfuse/v4.105.0/docker-compose.yml
cp langfuse.env.example langfuse.env      # then replace every CHANGEME
docker compose -p agent-evals-langfuse --env-file langfuse.env up -d
curl http://127.0.0.1:3000/api/public/health   # {"status":"OK","version":"4.105.0"}
```

- `docker-compose.yml` is Langfuse's own file, pinned to the release. Read it before you start it.
- `docker-compose.override.yml` is ours. Compose loads it automatically. It keeps every port on `127.0.0.1`, and it publishes no database port.
- The UI is at http://127.0.0.1:3000. Sign in with the `LANGFUSE_INIT_USER_*` values.

## Export

From the repository root, with Python 3.11 or newer:

```bash
pip install -r requirements-langfuse.txt
export LANGFUSE_PUBLIC_KEY=pk-lf-...  LANGFUSE_SECRET_KEY=sk-lf-...  LANGFUSE_BASE_URL=http://127.0.0.1:3000
python -m evalsuite run --langfuse
```

It prints one line per dataset:

```text
Langfuse agent-evals/examples: sent examples-cc801314; already there nothing
Langfuse agent-evals/trials: sent v1-0cc6e81e, v2-ffec9485; already there nothing
```

The suffix is a hash of that version's graded runs. Running the export again with the same results sends nothing. Changed results get a new name, so old and new runs sit side by side.

## What you get

| Langfuse | Content |
|---|---|
| Dataset `agent-evals/examples` | 25 items, one per labelled example |
| Dataset `agent-evals/trials` | 15 items: 5 cases × 3 trial slots |
| Dataset runs | `examples-…`, `v1-…`, `v2-…`, one per version |
| Scores | 535: `verdict` (55), `label_match` (55), one per applicable check (C1–C11), and `pass_rate` per run (3). With the judge, also `J1 judge`. |

## Score trends in the VM stack's Grafana (optional)

`docker-compose.grafana.yml` lets the VM stack's Grafana read the scores (backlog B9, PL6.R4):

```bash
# in langfuse.env: GRAFANA_CLICKHOUSE_PASSWORD=<the same as LANGFUSE_CLICKHOUSE_PASSWORD in vm.env>
docker compose -p agent-evals-langfuse --env-file langfuse.env -f docker-compose.yml \
  -f docker-compose.override.yml -f docker-compose.grafana.yml up -d
```

- **The user.** It adds a ClickHouse user, `grafana`, that may only read the `scores` table ([clickhouse-grafana-user.xml](clickhouse-grafana-user.xml)).
- **The network.** It joins ClickHouse to the network `agent-evals-langfuse`, so start the VM stack first. Nothing is published on the host.
- **The dashboard** is "Agent evals: Langfuse score trends".

## Stop or remove it

```bash
docker compose -p agent-evals-langfuse --env-file langfuse.env down      # keeps the data
docker compose -p agent-evals-langfuse --env-file langfuse.env down -v   # deletes the data
```
