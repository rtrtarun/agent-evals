# M4.4 Alerts (PL18)

**Status: built.**
- A tenant's maintainers set alert rules on the seven metrics of PL18.R1, plus the "new failure cluster" rule of PL28.R4.
- The worker checks the rules every minute against the stored results. It sends each new alert one time, by email or to one generic webhook (D9 A). The alert has a link to the screen that explains it.
- Repeats in a window join one alert, and mutes are audited (PL18.R3).
- Screen S13 shows rules, recent alerts and mutes.

| | |
|---|---|
| Service | [alerts.py](../../../evalservice/alerts.py) (rules, mutes, the evaluator, delivery, routes); the evaluator tick in `jobs.work` and the `alert` job kind in [jobs.py](../../../evalservice/jobs.py); `--tick-every` on `worker` (named `--alerts-every` until M4.8) in [\_\_main\_\_.py](../../../evalservice/__main__.py); SMTP and webhook settings in [config.py](../../../evalservice/config.py); `alerts.manage` in [permissions.py](../../../evalservice/auth/permissions.py) |
| Migration | [0021_alerts.sql](../../../evalservice/migrations/0021_alerts.sql) |
| UI | [Alerts.tsx](../../../web/src/pages/Alerts.tsx) (S13, in the sidebar for every role); the `alert` kind on the Jobs screen |
| Deploy | The worker gets `EVALS_PUBLIC_URL`, `EVALS_SMTP_*` and `EVALS_PRIVATE_WEBHOOK_HOSTS` in [docker-compose.yml](../../../deploy/vm/docker-compose.yml) and [vm.env.example](../../../deploy/vm/vm.env.example); an "Alerts" paragraph in the [VM README](../../../deploy/vm/README.md) |
| Tests | [test_alerts.py](../../../tests/test_alerts.py) (24: 9 standard library, 15 with Postgres); route registries in [test_team.py](../../../tests/test_team.py) and [test_service.py](../../../tests/test_service.py); [alerts.test.tsx](../../../web/src/pages/alerts.test.tsx) (2); S13 in the e2e axe scan, seeded with two rules and their alerts |
| Plan | [m4-operations.md M4.4](../../milestones/m4-operations.md#m44-alerts-pl18) |

## High-level design

```mermaid
flowchart LR
    S["stored results:<br/>evaluations, comparisons,<br/>judge results, drafts, jobs"] --> E
    R["alert_rules<br/>(per tenant)"] --> E["evaluator<br/>in the worker,<br/>every minute"]
    M["alert_mutes"] --> E
    E -->|"new event"| EV["alert_events<br/>(once per rule)"]
    EV --> G{"open alert of this<br/>rule and subject<br/>in the window?"}
    G -->|yes| J["count it"]
    G -->|no, muted| Q["record it,<br/>send nothing"]
    G -->|no| A["new alert +<br/>alert job"]
    A --> W["worker sends:<br/>email or webhook"]
    W -->|"fails"| D["retry, then<br/>dead letter (S12)"]
```

- **The evaluator reads the store, not Prometheus.** Rules are per tenant, and the store keeps each tenant apart under row-level security. Only `evals_alert_tenants()` crosses tenants. Like the job claim, it is a SECURITY DEFINER function, and it returns tenant ids only. Each tenant is then evaluated in its own scope as the actor `alerts`.
- **It runs in the worker, not in a new process.** The plan's "scheduler process" is one more service to deploy and watch. The worker already runs everywhere the service does.
  - `jobs.work` runs a tick first and then every 60 seconds between jobs (`worker --tick-every`, 0 turns it off; M4.8 renamed it from `--alerts-every`, as the tick also polls for online evaluation).
  - With several workers, a transaction-scoped advisory lock lets one evaluate a tenant at a time; the others skip it.
  - A tick that fails is logged by its error type and tried again next minute. Jobs continue to run.
- **An event fires one time.** `alert_events` keys each event by rule and an event key (for example `regression:<evaluation>:v1:v2`). An event already there is skipped, so later cycles see nothing new.
- **Groups (PL18.R3).** Each event has a subject: a dataset, a job kind, a judge series or "tools". An event joins the newest alert of the same rule and subject. That alert must have opened in the rule's window (60 minutes by default). It raises that alert's count, and nothing is sent. Otherwise a new alert opens.
- **Mutes (PL18.R3).**
  - A mute has an end time. Mutes are insert-only. To end one early, the service inserts a mute that ends now. Each one is audited (`alert.mute`), with its reason.
  - While muted, events are recorded on a muted alert and never sent. So nothing fires late when the mute ends.
  - A muted alert and an unmuted one never share a group.
- **Each send is a job (PL5).** A new unmuted alert queues an `alert` job keyed by its id.
  - A failed send is retried with backoff and ends as a dead letter on S12.
  - A dead alert job never raises a dead-letter alert, so a broken channel cannot alert about itself. `evals_dead_letters{kind="alert"}` in Grafana still shows it.
- **A new rule does not alert on history.** Each rule looks only at what was stored after it was made.
- **A cycle looks back two days at most.** An event fires one time, so this bounds the work of a cycle and does not change what fires. A worker stopped for longer than two days misses what happened in between. A comparison already alerted on is not clustered again.

## Low-level design

### The metrics (PL18.R1)

| Metric | An event is | Subject | Link (PL18.R2) |
|---|---|---|---|
| `regression` | an evaluation's stored comparison with regressions | dataset | S4 `/compare?e=…&base=…&new=…` |
| `pass_rate` | an evaluation whose PASS share of runs is below the threshold | dataset | S1 `/?e=…` |
| `label_mismatch` | an evaluation with runs whose verdict differs from their label | dataset | S2 `/runs?e=…&label_mismatch=true` |
| `new_cluster` | an evaluation whose comparison's new version has failure clusters absent from its base (`api.clusters`, PL28.R4) | dataset | S2 `/runs?e=…&group=failure&base=…&version=…` |
| `judge_agreement` | a judged evaluation with lower agreement with labels than the previous one. The previous one has the same provider, model and criteria version. The drop must be more than the threshold (default 0). An evaluation with judge jobs still queued or active is not compared yet | judge series | S5 `/checks?tab=judge&e=…` |
| `unknown_tool` | a tool name, in a draft imported from a trace, that the mock environment does not know (the first draft that calls it) | tools | S11 `/drafts/…` |
| `dead_letter` | a job (not an alert job) that went dead | job kind | S12 `/jobs?status=dead&job=…` |
| `online_pass_rate` (added in M4.8, [08-online.md](08-online.md)) | a UTC day with at least 20 online scores whose pass rate is below the threshold | online | S1 `/` |

Thresholds are fractions from 0 to 1. A `pass_rate` or `online_pass_rate` rule must have one. A `judge_agreement` rule can have one. No other rule takes one.

### Migration 0021

| Table | Holds | Access for `evals_app` |
|---|---|---|
| `alert_rules` | name, metric, threshold, channel, the target encrypted and its summary, window, `deleted_at` | select, insert; update of `deleted_at` only |
| `alert_mutes` | rule, until, reason, who, when | select, insert |
| `alerts` | rule, subject, muted, title, link, detail, events, opened and last at | select, insert; update of `events` and `last_at` only |
| `alert_events` | rule, event key, alert, at | select, insert |

All four have row-level security and are in tenant export and delete. Alerts and their events go a year after their last event (D6). Rules and mutes are settings, kept until the tenant is deleted. The jobs kind check gains `alert`.

### The target is a secret

Chat webhooks carry their token in the URL. So the target (an address or a URL) is a Fernet token under `EVALS_SECRET_KEY`, sealed to the tenant and the rule as tenant secrets are. Only a summary is stored in clear: the address, or `https://host/...` for a webhook. That summary is all that routes, the audit input and the tenant export ever show. Without the key, a new rule gets 503. A test checks that the token appears in no response, audit row, job row, job error or export.

### Routes

| Route | Role | Does |
|---|---|---|
| `GET /alert-rules` | viewer | live rules, with `muted_until` |
| `POST /alert-rules` | maintainer (`alerts.manage`) | add a rule; 400 for a threshold on the wrong metric or a bad target; 503 without the secret key; audited `alert.rule_create` |
| `DELETE /alert-rules/{id}` | maintainer | stop a rule; its alerts stay; an unsent alert of it is not sent; audited `alert.rule_delete` |
| `POST /alert-rules/{id}/mute` | maintainer | `{minutes, reason}`, 0 ends a mute; audited `alert.mute` |
| `GET /alerts` | viewer | newest alerts with their rule, link, count and delivery status (the job's status and last error) |
| `GET /alert-mutes` | viewer | mutes, newest first |

### Sending (PL18.R2, D9 A)

- **The message** names the rule, what happened, the tenant and subject, and the link (`EVALS_PUBLIC_URL` plus the path). It carries ids and counts, never recorded text.
- **Webhook.** It posts JSON `{"text": …, "alert": {…}}`. Slack-style inbound webhooks show the `text` field.
  - The URL must be https with no user name. Its host must resolve to public addresses only (SR-7, as for Langfuse hosts). The exception is a host that an operator lists in `EVALS_PRIVATE_WEBHOOK_HOSTS`.
  - Redirects are not followed. The timeout is 10 seconds.
  - A 2xx answer is sent. 408, 429 and 5xx are retried. Any other answer is dead immediately.
  - An error message names the status or the error type, never the URL.
- **Email.** It is sent through `EVALS_SMTP_HOST` with STARTTLS (or `ssl`, or `none`), as `EVALS_SMTP_FROM`, with a login if one is set. Whitespace in the subject is collapsed, so no header can be injected. Without a mail server, an email alert is dead immediately with "email is off".

### S13

The Alerts screen has four parts:
- **Recent alerts.** Each title links to its screen, with the subject and the count of grouped events. The delivery shows as an icon plus a word: "sent", "sending" or "retrying" with the error, "not sent", or "muted".
- **Rules.** For maintainers, each rule has mute (1 hour to 7 days, with a reason) and end mute. It also has delete with a confirmation.
- **Add a rule.** For maintainers.
- **Mutes.**

Every value comes from the API.

## Tests

| Test | Shows |
|---|---|
| PL18.T1 `test_pl18_t1_a_planted_regression_fires_one_alert_linked_to_s4` | The sample's v1→v2 comparison has one regression (`cleanup_regression`). One worker pass, with the evaluator tick first, opens one alert linked to `/compare?e=…&base=v1&new=v2` and posts it to the webhook with the full link. The next cycle and the next worker pass send nothing |
| PL18.T2 `test_pl18_t2_a_muted_rule_fires_nothing_until_the_mute_ends` | A dead-letter rule muted for 60 minutes. Dead jobs at minutes 0 and 30 (time faked) join one muted alert and queue no job. A dead job at minute 61 opens and sends a new alert. The mute is audited |
| PL18.R3 | Two dead judge jobs and one dead import job give two alerts, counts 2 and 1. Another in the window joins; one after it opens a new alert. Ending a mute early works, and both mutes are listed |
| PL18.R1 | Each metric. Pass rate: below 90% fires, below 50% does not. Label mismatch. New clusters: as many as `api.clusters` finds. A drop in judge agreement: 100% → 57%; one evaluation alone does not fire. Unknown tool: one time per name, later names grouped. Dead letters: alert jobs excepted. A new rule ignores history |
| PL18.R2 | Email through a fake SMTP server with the link in the body. A webhook that answers 500 is retried with the status as the error; 404 is dead. A private address is dead with the reason. Email with no server is dead with "email is off" |
| Drafts are never graded | PL21.T2's structural guard now permits `alerts.py` to read `draft_cases`. It checks that its one query reads tool names and draft ids only |
| Secrets, scope | The webhook token is in no response, audit row, job or export. Another tenant sees no rule or alert and evaluates nothing. A deleted rule's unsent alert is not sent, and the tenant leaves `evals_alert_tenants()` |
| Worker | The tick runs first and then every interval between jobs. A failed tick is logged by type and the worker continues. A cycle two days after an evaluation does not see it |
| Web | S13 lists alerts with their links and delivery status, and rules with the webhook host only. A maintainer adds a rule and mutes one with a reason; a viewer sees no controls. e2e: S13 passes axe and fits 1280 × 800 |

## Not verified

- **A real mail server or chat webhook.** The tests use fakes. Slack-style webhooks read `text`; other tools can need a relay.
- **PL18.T1 on the VM in five minutes.** The worker's tick runs every 60 seconds. The tests show one cycle is enough, but there is no screenshot or log from a VM.
- **DNS rebinding.** The webhook host is checked when the job runs, then connected to by name, as for Langfuse hosts. A host that changes its answer between the two is not caught.

## Not done

- **Webhook signatures.** Added in [backlog B2](../backlog/02-webhook-signing.md). Each new webhook rule has a secret, and each post is signed in the Standard Webhooks form.
- **Rule edits.** Delete the rule and add a new one, so the audit log shows each change.
- **Grafana alerts** on the same metrics (D9 C) are not set up. The dashboards show the numbers, and the platform's rules send the alerts.
