# Real-system checks

The tests run against Postgres, fake providers and recorded fixtures. Some behaviour can only be checked against real systems:

- the VM;
- the identity provider;
- Langfuse;
- a mail server;
- a model.

This page lists every such check that M1 to M4 and the backlog left open. It gives the steps and what counts as a pass. It was written in backlog B13.

**Status: none of these has been run yet.** They need the owner's VM, domain, identity provider, bucket and accounts. Record each result in the last column, with the date and who ran it. A check that fails is a bug to fix: do not edit the check to make it pass.

## 1. The automated part: `smoke.sh`

On the VM, from `deploy/vm`:

```bash
SMOKE_API_KEY=evk_... SMOKE_TENANT=acme bash smoke.sh            # read-only
SMOKE_API_KEY=evk_... SMOKE_TENANT=acme bash smoke.sh --restore  # also a restore test
```

The script prints one line per check: PASS, FAIL or SKIP. Its exit code is the number of failures. It changes no data. `--restore` restores the newest backup into a scratch database and compares row counts; the live database is untouched. Run it after the first start and after every upgrade.

| Check | Origin |
|---|---|
| Every service container is up | M2.7 |
| `GET /api/v1/health` over HTTPS answers `ok`, with OIDC sign-in | M2.7 |
| The certificate comes from a public CA, not Caddy's own | M2.7 ("Let's Encrypt was not tried") |
| Plain HTTP redirects to HTTPS. HSTS is sent, and no `Server` header | M2.7 (the Caddyfile) |
| Another host name pointed at the VM gets no answer from the service | SR-2 |
| `/metrics` refuses a request without the token, and Prometheus's target is up | M4.2 |
| With `SMOKE_API_KEY`: `/me`, `/evaluations` and `/platform/features` answer 200. Without a key, the API answers 401 | PL2.R2 |
| Grafana loads every dashboard. With `SMOKE_LANGFUSE_PROJECT`, the ClickHouse panels return rows | M4.2, B9 |
| With `SMOKE_TENANT`: that tenant's audit chain checks | PL3.R4 |
| A backup exists. With `--restore`, it restores | M2.7 exit criterion |

The script has been syntax-checked and dry-run on a machine with no stack, where each check fails or skips cleanly. It has not been run on a VM.

## 2. Manual checks

| # | Check | Steps | Passes when | Origin | Result |
|---|---|---|---|---|---|
| 1 | Sign-in with the real identity provider | IT registers the app with redirect `https://EVALS_DOMAIN/api/v1/auth/callback`. Sign in, open S15, switch tenant, sign out | You land signed in with the role your membership gives. After sign-out, `/api/v1/me` is 401 | [M2.3](../../docs/implementation/m2/02-accounts-roles.md), M2.7 | |
| 2 | Tenant isolation on the VM (PL1.T1, PL2.T1) | Create tenants `a` and `b`, each with a viewer API key, and store an evaluation in each. With `a`'s key, `GET` `b`'s evaluation id, and list evaluations | 404 for `b`'s id. `a`'s list holds only `a`'s evaluation. A viewer's `POST /evaluations` is 403 | M2.7 plan | |
| 3 | A person reviews the sample queue | Ingest `reports/`, open S8, record a review of one item, then of the same item as a second reviewer who disagrees | The verdict is unchanged. The inbox shows the disagreement. A draft pull request is opened for `disagree` | M2.7 plan, B10 | |
| 4 | The M2 security review, re-run on the VM | Walk [security-review-m2.md](../../docs/security-review-m2.md) SR-1 to SR-5 against the live stack. For SR-1: `docker compose --env-file vm.env exec service env` has no owner password | Every finding holds as fixed or mitigated | [M2.6](../../docs/implementation/m2/07-security-review.md) | |
| 5 | Off-site backups and a restore on a new VM | Wait for `offsite`'s first copy. Then follow "On a new VM" in the [README](README.md) on a scratch VM | The bucket has the files, and `audit-verify` passes on the restored copy | M2.7 | |
| 6 | Alert mail and webhook (PL18.T1 on the VM) | Set SMTP in `vm.env`. Add a regression rule with an email and a webhook to a receiver you control. Ingest a v1→v2 comparison with a regression | One mail and one post in five minutes, with a link to `/compare`. The post's `webhook-signature` checks with the rule's secret, as in [02-webhook-signing.md](../../docs/implementation/backlog/02-webhook-signing.md). No second alert on the next tick | [M4.4](../../docs/implementation/m4/04-alerts.md), B2 | |
| 7 | Traces to a live Langfuse or collector | Set `OTEL_EXPORTER_OTLP_ENDPOINT` and `OTEL_EXPORTER_OTLP_HEADERS` as in [M4.3](../../docs/implementation/m4/03-tracing.md). Queue a judge job | A trace with the `judge.queue` and `judge` spans shows in Langfuse, linked by `traceparent` | M4.3 | |
| 8 | A real judge call with a price | Set the tenant's model integration (Anthropic) and `EVALS_MODEL_PRICES`. Queue the judge for a small evaluation | Each run's judge is `done`. `GET /evaluations/{id}/costs` and the Judge dashboard show spend. `evals_judge_spend_usd_total` rises | [M4.5](../../docs/implementation/m4/05-cost-latency.md), B9 | |
| 9 | The suggested rubric with a real model | Save `judge-criteria/suggested-lookup.json` through S5's Align view. Run an alignment of it against `"1"` over the labelled sample runs | Both versions show agreement side by side, and no verdict changes. Adopting it is the owner's choice | [M4.6](../../docs/implementation/m4/06-calibration.md), B11 | |
| 10 | Online evaluation against a live Langfuse project | Connect Langfuse. Turn online evaluation on with a tag, and send a tagged trace with a `request_type:` tag. Set a default type, then send one without | In two ticks both have `online.verdict` scores in Langfuse. The second is marked `request_type_default`. S1's online panel counts them | [M4.8](../../docs/implementation/m4/08-online.md), B12 | |
| 11 | Langfuse export and the annotation-queue mirror | Export an evaluation from the Jobs screen, then mirror its review queue | The datasets and scores are in Langfuse one time, and a second export adds nothing. The queue holds the exported traces | B3, B8.2 | |
| 12 | Trace import with the real redaction model | `python -m evalservice import-traces --otlp FILE` on the VM, with a trace that holds a name and an email | The stored draft holds placeholders, never the values | [M3.2](../../docs/implementation/m3/03-trace-import.md) | |
| 13 | SCIM from Entra ID or Okta | Point the provider at `https://EVALS_DOMAIN/api/v1/scim/v2` with an admin API key. Assign, change the role of, and unassign a test user | The member appears, then changes role, then goes. Each step has one `scim.*` audit row. The last admin cannot be removed | [B8.3](../../docs/implementation/backlog/08-integrations.md) | |
| 14 | SIEM forward | Set `EVALS_SIEM_URL` and `EVALS_SIEM_AUTHORIZATION` for a real HEC endpoint. Make a write | The audit row arrives as an event, one time | B8.1 | |
| 15 | Grafana and Langfuse's ClickHouse | Start [docker-compose.grafana.yml](../langfuse/docker-compose.grafana.yml) with Langfuse. Run `smoke.sh` with `SMOKE_LANGFUSE_PROJECT` | The Langfuse panels return rows. The `grafana` ClickHouse user's `INSERT` is refused | B9 | |
| 16 | MCP from a real client | Add `python -m evalsuite mcp --cases cases` to an MCP client (an IDE or a code assistant), and ask it to grade a case | It returns the same verdict as `python -m evalsuite run` | [M1.7](../../docs/implementation/m1/07-openapi-mcp.md) | |
| 17 | Load at the online cap (optional) | Send OTLP exports until the day's count reaches 10,000 | Scoring stays under a second per request. Further traces are counted `over_cap` | M4.8 | |

## 3. Known limits these checks will not close

- **DNS rebinding of webhook and Langfuse hosts** (M4.4). The host is checked, then connected to by name. These checks cannot catch a host that changes its answer between the two.
- **Viewers in Grafana see every Langfuse project** (B9). The read-only ClickHouse user is the boundary, not the tenant.
