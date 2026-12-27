# Deploy on one VM (D5, M2.7)

The service, Postgres, TLS, backups and retention on a single Linux VM, with Docker Compose. It is not tied to a provider: it runs the same on a VM at any cloud provider and on your own hardware. Backups go to any object store that rclone supports.

**This sends evaluation data to the VM, and encrypted backups to the object store.** That needs the owner's approval (agents.md section 1).

Tested on 2026-12-25 on this machine as a trial run, with Docker 28.3 and `EVALS_DOMAIN=localhost`; nothing left the machine. The trial covered:

- the build;
- start-up: migrations, then the service as `evals_service`;
- TLS through Caddy's own CA, the security headers and HSTS;
- 401 without sign-in, and the log line for it;
- a host name that the service does not serve never gets to it;
- only Caddy publishes ports;
- a read-only, non-root service container;
- retention;
- an encrypted backup, the restore check, a full restore drill, and the audit chain after it;
- the off-site copy through rclone's local backend.

**Not tested:** a public domain with Let's Encrypt, sign-in through a real identity provider, and real S3, GCS or Azure buckets. Those need your VM, your provider and your credentials.

## What runs

```mermaid
flowchart LR
    U["browsers, CI"] -->|"443 (80 redirects)"| C["caddy<br/>TLS, HSTS, 6 MB body cap"]
    C --> S["service<br/>evals_service login<br/>read-only, non-root"]
    S --> P[("postgres<br/>no published port")]
    W["worker<br/>queued jobs, evals_service"] --> P
    S -.->|"sign-in, GitHub"| X["internet"]
    M["migrate (one-shot, owner)"] --> P
    R["retention (daily, owner)"] --> P
    B["backup (nightly)<br/>pg_dump | gpg AES256"] --> P
    B --> V[("backups volume")]
    O["offsite (hourly)<br/>rclone copy"] --> V
    O -.-> OS["object storage<br/>S3, GCS, Azure, ..."]
```

| Container | Network | Secrets it gets |
|---|---|---|
| `postgres` | `db` (internal, no route out) | owner password |
| `migrate` | `db` | owner URL, service password |
| `service` | `db`, `web` | service URL, OIDC client, `EVALS_SECRET_KEY` |
| `worker` | `db`, `web` (outbound to each tenant's Langfuse, M3.2) | service password, `EVALS_SECRET_KEY` |
| `caddy` | `web`, ports 80 and 443 | none |
| `backup` | `db` | owner password, backup passphrase |
| `offsite` | `web` | object store credentials (`rclone.env`) |
| `retention` | `db` | owner URL |
| `tools` (on demand) | `db` | owner URL, `EVALS_SECRET_KEY` |

## Choose a VM

Any 64-bit Linux VM with Docker Engine 24 or newer and the Compose plugin will do.

**Size.** 2 vCPU, 4 GB of memory and 40 GB of disk are enough for M2. Grading runs in the request until M4, so add CPUs before memory.

| Where | VM | Firewall | Object storage for backups (`rclone.env`) |
|---|---|---|---|
| AWS | EC2 (for example `t3.medium`), Ubuntu 24.04 | Security group: 80 and 443 from anywhere, 22 from your admin addresses | S3 bucket; an IAM user or role permitted `s3:PutObject` on that bucket only |
| Google Cloud | Compute Engine (`e2-medium`) | VPC firewall rules, as above | Cloud Storage bucket; a service account with Storage Object Creator on it |
| Azure | Virtual Machine (`B2s`) | Network security group, as above | Blob Storage container; an account key, or a SAS limited to that container |
| Others and on-premises | Any VM or server | Your firewall, as above | Any S3-compatible store (MinIO, Cloudflare R2, Backblaze B2, ...), or skip off-site copies |

On every provider:

- Before the first start, point a DNS A (or AAAA) record for `EVALS_DOMAIN` at the VM. Caddy then gets its certificate.
- Turn on the provider's disk encryption.
- Keep SSH to admin addresses, with keys only.

## First start

On the VM, as root or a member of the `docker` group:

```bash
git clone https://github.com/rtrtarun/agent-evals.git && cd agent-evals/deploy/vm
cp vm.env.example vm.env && cp rclone.env.example rclone.env
chmod 600 vm.env rclone.env
# Edit both files and replace every CHANGEME. Keep BACKUP_PASSPHRASE and
# EVALS_SECRET_KEY in your password manager as well: they are not recoverable.
docker compose --env-file vm.env up -d --build
docker compose --env-file vm.env ps          # service healthy, migrate exited 0
curl https://$EVALS_DOMAIN/api/v1/health     # {"status":"ok","auth":"oidc"}
```

**Identity provider (D4).**

- Register a confidential OIDC client with redirect URI `https://EVALS_DOMAIN/api/v1/auth/callback`, scopes `openid email profile`, and the authorization code flow with PKCE.
- Put its issuer, client id and secret in `vm.env`.

**The first service admin.** Sign in one time in the browser, then:

```bash
docker compose --env-file vm.env run --rm tools python -m evalservice grant-service-admin you@example.com
```

That person creates tenants and their first admins under Settings. Tenant admins then add members, keys and the GitHub App.

A tenant can also let its identity provider add and remove members over SCIM 2.0. The base URL is `https://<host>/api/v1/scim/v2`. The token is an admin API key of that tenant. See [backlog/08-integrations.md](../../docs/implementation/backlog/08-integrations.md#b83-scim-provisioning-pl2r5).

**Merged drafts (M3.3, optional).** When an author approves a draft, the service opens a pull request in the cases repository. To let GitHub report the merge, do these steps:

1. Give the GitHub App a webhook secret of 20 or more characters.
2. Subscribe it to pull request events.
3. Set its webhook address to `https://EVALS_DOMAIN/api/v1/github/webhook`.

Enter the same secret in the integration form under Settings. Without a webhook, an author presses "Check the pull request" on the draft instead.

**Audit log to a SIEM (backlog B8.1).** Set `EVALS_SIEM_URL` and `EVALS_SIEM_AUTHORIZATION` (the whole header value) in `vm.env`. The worker then posts every tenant's new audit rows every minute, as Splunk HEC events. Rows carry hashes, never input. Leave it empty to keep audit rows on the VM.

**Synthetic drafts (M3.4) and model providers (backlog B4).** The image includes the `anthropic` and `openai` packages. Nothing calls a provider until an admin sets the model integration under Settings: Anthropic, OpenAI or an Ollama server. An Anthropic tenant that names no model gets `EVALS_SYNTH_MODEL` (default `claude-sonnet-5-6`). Set it in `vm.env` to change the default. OpenAI and Ollama tenants name their model, and the judge job also uses it.

An Ollama server must be https on a public address, unless its host name is in `EVALS_OLLAMA_HOSTS`. Then plain http also works, for example for an Ollama container on this VM.

**Metrics (M4.2).** Prometheus scrapes the service every 30 s with `EVALS_METRICS_TOKEN`, and Grafana shows the Quality, Judge and Operations dashboards. Grafana listens only on the VM's loopback: `ssh -L 3000:127.0.0.1:3000 you@vm`, then open http://localhost:3000 and sign in as `admin` with `GRAFANA_ADMIN_PASSWORD`. The dashboards are provisioned read-only; change them in `deploy/grafana/dashboards/`.

**Langfuse score trends (B9).** Grafana also has a Langfuse ClickHouse data source and a score-trend dashboard. On first start, Grafana downloads one pinned plugin from grafana.com. To fill the dashboard, start Langfuse with `deploy/langfuse/docker-compose.grafana.yml`, after this stack, and set `LANGFUSE_CLICKHOUSE_PASSWORD` in `vm.env` to its `GRAFANA_CLICKHOUSE_PASSWORD`. Grafana then reads Langfuse's `scores` table as a read-only user. See [backlog/09-spend-costs-clickhouse.md](../../docs/implementation/backlog/09-spend-costs-clickhouse.md).

**Judge spend (M4.5).** A service admin sets a tenant's judge limit in USD a day, and its time zone, in Settings next to its evaluations per hour. The worker checks the day's spend before each judge call. At the limit, the other judge jobs wait until midnight in that time zone; they do not fail.

Prices come from a built-in table of Anthropic list prices (December 2026); set `EVALS_MODEL_PRICES` in `vm.env` when they change.

**Alerts (M4.4).** The worker checks every tenant's alert rules every minute and sends each new alert one time, by email or webhook. For email, set `EVALS_SMTP_HOST`, `EVALS_SMTP_FROM` and, if the server needs them, `EVALS_SMTP_USER` and `EVALS_SMTP_PASSWORD` in `vm.env`. Without a mail server, email alerts end as dead letters on the Jobs screen and webhook alerts still work.

A webhook must be an https URL whose host resolves to a public address, unless you list the host in `EVALS_PRIVATE_WEBHOOK_HOSTS`. Its URL is stored encrypted with `EVALS_SECRET_KEY`. Links in alerts use `https://EVALS_DOMAIN`. Each new webhook rule shows a signature secret one time; receivers check the `webhook-signature` header (Standard Webhooks, backlog B2).

**Online evaluation (M4.8).** An admin turns it on in Settings, with the tag a live trace must carry. Every minute the worker reads the new tagged trace ids from the tenant's Langfuse integration. It scores 5% of them (at most 10,000 a day) and writes `online.verdict` back to each trace. A trace is graded only if it also has a `request_type:<type>` tag.

The Langfuse host must resolve to a public address, unless it is listed in `EVALS_PRIVATE_SOURCE_HOSTS` (the Langfuse stack on this VM is private). To score traces that are not in Langfuse, post an OTLP JSON export to `POST /api/v1/online/traces` with an author API key.

**Tracing (M4.3).** Off until `OTEL_EXPORTER_OTLP_ENDPOINT` is set in `vm.env`. The service and the worker then send OpenTelemetry traces over OTLP/HTTP. They send one for each evaluation, and one for each judge request with a span for each judge call. Spans hold ids, names and verdicts, never response text or inventory. Langfuse can receive them at `https://LANGFUSE-HOST/api/public/otel`, with `OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%20<base64 of public-key:secret-key>`.

**The judge job (M4.1).** The image also includes `requirements-judge.txt` (DeepEval), so the worker scores runs exactly as `python -m evalsuite run --judge anthropic` does. A maintainer queues it from the Jobs screen, with the tenant's model integration key. The model is `EVALS_JUDGE_MODEL` (default `claude-opus-5-6`). Failed jobs retry with backoff; after 6 tries they wait on the Jobs screen as dead letters.

## Day to day

| Task | Command (from `deploy/vm`) |
|---|---|
| Status | `docker compose --env-file vm.env ps` |
| Logs | `docker compose --env-file vm.env logs -f service worker caddy` |
| Refused requests (SR-4) | `docker compose --env-file vm.env logs service \| grep request.refused` |
| Stop, and keep all data | `docker compose --env-file vm.env down` |
| Start | `docker compose --env-file vm.env up -d` |
| Check a tenant's audit chain | `docker compose --env-file vm.env run --rm tools python -m evalservice audit-verify --tenant TENANT` |
| What retention will delete (it runs daily) | `docker compose --env-file vm.env run --rm tools python -m evalservice retention --dry-run` |
| Check the live stack (read-only; after the first start and each upgrade) | `bash smoke.sh`, with `SMOKE_API_KEY` and `SMOKE_TENANT` set; `--restore` also tests a restore. See [real-system-checks.md](real-system-checks.md) for it and the manual checks |

**Upgrade.**

```bash
git pull
docker compose --env-file vm.env exec backup bash /scripts/backup.sh now   # a backup first
docker compose --env-file vm.env up -d --build
```

`migrate` applies new migrations before the service starts. A service built from new code refuses to start on an old schema (SR-1).

**Never run `docker compose down -v`.** It deletes the database and the local backups.

## Backups and restore

- **Nightly** at `BACKUP_HOUR` (UTC), `backup` writes `evals-<time>.dump.gpg` (the database) and `roles-<time>.sql.gpg` (the roles, without passwords), each with a `.sha256`.
- **Encryption:** gpg, AES256, under `BACKUP_PASSPHRASE`.
- **Retention:** files older than `BACKUP_KEEP_DAYS` are removed from the VM.
- **Off-site:** `offsite` copies new files to `BACKUP_REMOTE` every hour. Set a lifecycle rule on the bucket to match D6. Keep each backup at least as long as you need it.

| Task | Command |
|---|---|
| Back up now | `docker compose --env-file vm.env exec backup bash /scripts/backup.sh now` |
| List backups | `docker compose --env-file vm.env exec backup ls -l /backups` |
| **Test a restore** (scratch database; the live one is untouched) | `docker compose --env-file vm.env exec backup bash /scripts/restore.sh check [STAMP]` |
| Restore over the live database | see below |

**Test the restore one time before the service goes live, and then monthly.** The plan's exit criterion asks for one tested restore.

**Restore over the live database.**

```bash
docker compose --env-file vm.env stop service worker retention caddy
docker compose --env-file vm.env exec backup bash /scripts/restore.sh restore STAMP
docker compose --env-file vm.env up -d      # migrate resets the evals_service login
docker compose --env-file vm.env run --rm tools python -m evalservice audit-verify --tenant TENANT
```

**On a new VM**, for example after the loss of the old one:

1. Do the first start with the same `vm.env` and `rclone.env`. The backup passphrase must be the one the backups were made with.
2. Copy the backups from object storage into the `backups` volume:

   ```bash
   docker run --rm --env-file rclone.env -v agent-evals_backups:/backups --entrypoint sh \
     rclone/rclone:1.71.2 -c 'rclone copy "$BACKUP_REMOTE" /backups'
   ```

3. Run the restore as above.

## Keys and passwords

| Secret | How to rotate |
|---|---|
| `EVALS_SECRET_KEY` (tenant secrets) | Set `EVALS_SECRET_KEY=NEW,OLD` and run `up -d`. Then run `tools python -m evalservice rotate-secret-key`, set `EVALS_SECRET_KEY=NEW`, and run `up -d` again |
| `EVALS_SERVICE_PASSWORD` | Change it in `vm.env`, then `up -d`: `migrate` sets the new password before the service restarts |
| `POSTGRES_PASSWORD` (owner) | Run `docker compose --env-file vm.env exec postgres psql -U evals -c "ALTER ROLE evals PASSWORD '...'"`, then change `vm.env` and run `up -d` |
| OIDC client secret | Rotate at the provider, change `vm.env`, then `up -d` |
| `BACKUP_PASSPHRASE` | Change `vm.env` and run `up -d`. **Keep the old passphrase** as long as backups made with it exist |
| Object store credentials | Change `rclone.env`, then `up -d offsite` |

API keys and sessions are managed in the app (S16, and sign-out).

## Security notes

These follow [docs/security-review-m2.md](../../docs/security-review-m2.md):

- **The service never has the owner's password,** and it logs in as `evals_service` (SR-1). Only `migrate`, `retention`, `backup` and `tools` use the owner.
- **The service answers only to `EVALS_DOMAIN`** (SR-2). A request for any other name does not reach it.
- **Each tenant gets `EVALS_DEFAULT_EVALUATIONS_PER_HOUR`** unless a service admin sets its own limit (SR-3).
- **Every 401 and 403 is one JSON log line,** with the key id or "session cookie", never a secret (SR-4).
- **Old sessions and sign-in tries are swept daily** by `retention` (SR-5).
- **Caddy has no request rate limit.** The standard Caddy build lacks the plugin. If you need one, put the VM behind your provider's load balancer or WAF. Or build Caddy with a rate-limit module.
- **Containers:** the service image runs as uid 10001, with a read-only root file system, no Linux capabilities and `no-new-privileges`. `.dockerignore` is an allow-list, so env files and the private PDF never enter the image.
