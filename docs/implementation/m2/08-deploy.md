# M2.7 Deploy on one VM (D5)

**Status: built and tried on the developer's machine; not yet deployed to a VM.** The owner asked for support for both clouds and their own hardware. Because of this, the stack works on any Linux VM, and backups go to any object store. A real deployment needs a host, a domain, an OIDC client and a bucket from the owner. That is the step where data leaves the machine.

| | |
|---|---|
| Deploy | [deploy/vm/](../../../deploy/vm/README.md): `Dockerfile`, `docker-compose.yml`, `Caddyfile`, `backup.sh`, `restore.sh`, `vm.env.example`, `rclone.env.example`, and the runbook `README.md`; [.dockerignore](../../../.dockerignore) |
| Code | [migrations/0009_sweeps.sql](../../../evalservice/migrations/0009_sweeps.sql), [retention.py](../../../evalservice/retention.py) (SR-5), [config.py](../../../evalservice/config.py) and [tenants.py](../../../evalservice/tenants.py) `check_limits` (SR-3), [app.py](../../../evalservice/app.py) `refused` (SR-4), [`__main__.py`](../../../evalservice/__main__.py) (log output) |
| Tests | [tests/test_team.py](../../../tests/test_team.py): `test_sr3_a_default_limit_covers_tenants_without_their_own`, `test_sr4_a_refused_request_is_logged_without_its_secret`, `test_sr5_retention_sweeps_dead_sessions_and_sign_in_attempts`; a trial run of the whole stack (below) |
| Plan | [m2-team.md M2.7](../../milestones/m2-team.md#m27-deploy-on-one-vm-d5) |

## Why

D5 chose one VM for M2 to M4. The plan for M2.7 asks for four things:

- Compose with the service, Postgres and Caddy for TLS, with no public Postgres port.
- Secrets from an env file outside git.
- A nightly encrypted `pg_dump` to object storage, with one tested restore.
- A runbook.

The security review (M2.6) left three findings for this stage: SR-3, SR-4 and SR-5. They are fixed here, because they are what a public deployment needs first.

## High-level design

```mermaid
flowchart LR
    U["browsers, CI"] -->|443| C["caddy"]
    C --> S["service<br/>(evals_service)"]
    S --> P[("postgres")]
    M["migrate<br/>(owner, one-shot)"] --> P
    R["retention<br/>(owner, daily)"] --> P
    B["backup<br/>(nightly, gpg)"] --> P
    B --> V[("backups volume")]
    O["offsite<br/>(hourly, rclone)"] --> V
    O -.-> OS["any object store"]
    subgraph db["network db (internal)"]
        P
        M
        R
        B
    end
```

| Choice | Why |
|---|---|
| **Docker Compose on one VM** | D5. The same file runs on any provider's VM and on your own hardware. Nothing is tied to a cloud API |
| **Caddy** | Automatic certificates and renewal, HTTP→HTTPS, in one short file. For `localhost` it uses its own CA, so the stack can be tried without a domain |
| **rclone for off-site copies** | One tool for S3, Google Cloud Storage, Azure Blob and every S3-compatible store, configured from environment variables. The owner can pick any of them |
| **gpg before the copy** | Backups are encrypted on the VM, so the object store and its operator never see plaintext. The store's own encryption is a second layer |
| **A one-shot `migrate` job as the owner** | The service logs in as `evals_service` (SR-1) and cannot migrate. `migrate` applies migrations and sets the service's password, and the service starts only after it succeeds |
| **An image built from the repository** | No registry is needed. `.dockerignore` is an allow-list, so env files, reports and the private PDF never enter the build context |

## What changed

### The security findings left for M2.7

| ID | Change |
|---|---|
| SR-3 | `EVALS_DEFAULT_EVALUATIONS_PER_HOUR` (`Settings.default_evaluations_per_hour`). `tenants.check_limits` uses it when a tenant has no `tenant_limits` row. A row with a null limit means a service admin lifted it on purpose, and the default does not apply. `deploy/vm` sets 60 |
| SR-4 | The `security_headers` middleware calls `refused()` for every 401 and 403. It writes one JSON line to the `evalservice.security` logger, with the credential described but never shown: `key:<id>`, `malformed authorization header`, `session cookie` or `none`. `serve` prints the `evalservice` loggers to stderr; tests and library use get a `NullHandler` |
| SR-5 | Migration 0009 gives `evals_retention` delete policies on `sessions` (idle 8 hours, or older than 7 days) and `oidc_logins` (older than 10 minutes). It also turns on row-level security on `oidc_logins`, with an open policy for `evals_app`. `retention.TABLES` sweeps both |

### `deploy/vm`

| File | What it does |
|---|---|
| `Dockerfile` | Builds the UI with Node 24 (`npm ci`, `vite build`). The runtime is `python:3.13.3-slim-bookworm` with `requirements-service.txt`, and it runs as uid 10001. Its health check calls `/api/v1/health` with the public host name, so the Host check (SR-2) accepts it |
| `docker-compose.yml` | The containers below. Shared settings: a hardened block (read-only root, a tmpfs `/tmp`, `cap_drop: ALL`, `no-new-privileges`), and the owner's URL, used only by jobs |
| `Caddyfile` | One site, `EVALS_DOMAIN`: compression, a 6 MB body cap (the service's own limit is 5 MB), HSTS, no `Server` header, JSON access log |
| `backup.sh` | `umask 077`. `pg_dump -Fc` and `pg_dumpall --roles-only --no-role-passwords`, each piped through `gpg --symmetric --cipher-algo AES256`, with the passphrase on file descriptor 3. Each is written as `.part`, then renamed, then given a `.sha256`. Removes files older than `BACKUP_KEEP_DAYS`. `now` runs one time; otherwise it waits for `BACKUP_HOUR` UTC each day |
| `restore.sh` | `check [STAMP]` checks the checksums, applies the roles and restores into `evals_restore_check`. It compares the counts of evaluations, run results, reviews, audit events and memberships with the live database. Then it drops the scratch database. `restore STAMP` replaces the live database (`DROP DATABASE … WITH (FORCE)`) |
| `vm.env.example`, `rclone.env.example` | Every variable, with `CHANGEME` and how to generate each secret. `rclone.env` has blocks for S3, GCS, Azure Blob and S3-compatible stores |
| `README.md` | The runbook: VM choice per provider, first start and the first service admin. Also day-to-day commands, upgrade, backup, restore, restore onto a new VM, and rotation of each secret |

| Container | Runs as | Database login | Networks |
|---|---|---|---|
| `postgres` | postgres image | owns the database | `db` |
| `migrate` | uid 10001, read-only | owner | `db` |
| `service` | uid 10001, read-only | `evals_service` | `db`, `web` |
| `caddy` | caddy image | none | `web`, ports 80 and 443 |
| `backup` | postgres image | owner | `db` |
| `offsite` | rclone image | none | `web` |
| `retention` | uid 10001, read-only | owner, as `evals_retention` | `db` |
| `tools` (on demand) | uid 10001, read-only | owner | `db` |

The `db` network is `internal`: Postgres and the jobs cannot reach the internet, and nothing outside can reach them.

## Alternatives

| Option | Why not |
|---|---|
| A managed database (RDS, Cloud SQL, Azure Database) | Ties the deployment to one provider, which the owner did not want. Possible later: point `EVALS_DATABASE_URL` at it and drop the `postgres` and `backup` containers |
| Kubernetes or a provider's container service | More to run than one VM needs. D5 chose one VM |
| nginx with certbot | Two pieces and a renewal timer, where Caddy is one |
| The provider's backup service (snapshots) | Provider-specific, and a disk snapshot of a live Postgres is only crash-consistent. `pg_dump` is consistent and portable |
| `restic` or `borg` for backups | Deduplication does not help for one small nightly dump, and both add a repository format to learn. gpg and rclone are enough |
| A rate limit in the service | Needs shared state, and belongs in front of the service. Left to the proxy or the provider (SR-3 and SR-5, still open) |

## Verification

| Check | Result |
|---|---|
| `python -m unittest` with Postgres | 221 tests, OK (2 skip: DeepEval) |
| Without the optional packages | OK, 87 skip |
| The three new tests | Pass |

**Trial run of the whole stack** on the developer's machine, 2026-12-25. It ran as Compose project `agent-evals-vmtrial`, with `EVALS_DOMAIN=localhost` and ports 18080 and 18443. Nothing left the machine.

| Step | Result |
|---|---|
| `docker compose up -d --build` | Image built; `migrate` applied 0001–0009 and set the service login |
| `GET https://localhost:18443/api/v1/health` | `{"status":"ok","auth":"oidc"}`, with CSP, HSTS and `nosniff` |
| `GET /api/v1/me` without sign-in | 401, and a `request.refused` line in the service log |
| `GET /review` | 200, the UI |
| HTTP | 308 to HTTPS |
| Unknown host names | A wrong SNI fails TLS. SNI `localhost` with `Host: evil.test` gets Caddy's empty 200; the service is not reached |
| Published ports | Only Caddy's |
| Service container | Database user `evals_service`; uid 10001; read-only root |
| `retention` | Ran; nothing old enough to delete |
| `GET /api/v1/auth/login` | 503, as expected with a made-up issuer |
| Ingest through `tools` | 1 evaluation, 55 runs |
| `backup.sh now` | Two `.gpg` files and their `.sha256`, mode 600 |
| `restore.sh check` | Counts equal |
| Full restore drill | Service stopped, `restore`, `up -d`, `migrate` "up to date", health OK, `audit-verify` intact |
| `offsite` | Copied to rclone's local backend |
| Clean-up | `down -v`; no containers or volumes left; the trial env files deleted |

## Not done

- **A real deployment.** It needs the owner's VM, domain, identity provider client and bucket. Then the plan asks for PL1.T1, PL2.T1 and a manual review of the sample queue on the VM.
- **Let's Encrypt, a real identity provider, and S3, GCS or Azure Blob** were not tried; they need credentials.
- **Rate limits at the proxy** (SR-3, SR-5). The standard Caddy build has none; the runbook gives the options.
- **`pip-audit` in CI.** It is a new tool, so it needs the owner's approval.
- **Image publication.** The image is built on the VM from the repository. A registry and signed images can come with M3 or M4.
