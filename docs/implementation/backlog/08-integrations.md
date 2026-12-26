# B8 Integrations: SIEM stream, annotation-queue mirror, SCIM (PL3.R5, PL11.R6, PL2.R5)

Three "should" requirements that connect the service to systems around it. Each is its own commit.

| Part | Requirement | Status |
|---|---|---|
| B8.1 SIEM stream | PL3.R5 | **Built** |
| B8.2 Langfuse annotation-queue mirror | PL11.R6 | Planned |
| B8.3 SCIM provisioning | PL2.R5 | Planned |

## B8.1 Audit log to a SIEM (PL3.R5)

**Status: built.** When the operator sets `EVALS_SIEM_URL`, the worker sends every tenant's new audit rows to it, in chain order, at least once.

| | |
|---|---|
| Code | [evalservice/siem.py](../../../evalservice/siem.py) (`line`, `post`, `forward`, `forward_all`); `siem_url` and `siem_authorization` in [config.py](../../../evalservice/config.py); the call in the worker tick ([__main__.py](../../../evalservice/__main__.py)); `siem_cursors` in the keep-on-delete and export lists of [tenants.py](../../../evalservice/tenants.py) |
| Migration | [0026_siem.sql](../../../evalservice/migrations/0026_siem.sql): `siem_cursors` and `evals_audit_tenants()` |
| Deploy | `EVALS_SIEM_URL` and `EVALS_SIEM_AUTHORIZATION` in [vm.env.example](../../../deploy/vm/vm.env.example) and the worker in [docker-compose.yml](../../../deploy/vm/docker-compose.yml) |
| Tests | [tests/test_siem.py](../../../tests/test_siem.py): 3 without a database (format, refused post, settings), 3 with Postgres |

### Why

The audit chain proves that the service did not change a row. It cannot prove that the database owner did not rewrite the whole chain ([03-audit-log.md](../m2/03-audit-log.md), limits). A copy in a log store the service cannot write to closes that gap. Security teams also want audit events next to their other logs.

### Design

```mermaid
flowchart LR
    W["worker tick<br/>(every minute)"] --> T["evals_audit_tenants()"]
    T --> F["forward, per tenant<br/>rows after siem_cursors.seq,<br/>at most 500"]
    F -->|"POST, one HEC event per line<br/>Authorization: EVALS_SIEM_AUTHORIZATION"| S["SIEM<br/>(Splunk HEC, Vector, Fluent Bit, Logstash)"]
    S -->|2xx| C[("siem_cursors.seq = last row")]
    S -.->|"error: logged, cursor kept"| W
```

- **What is sent.** Each row as `{"time", "source": "agent-evals", "sourcetype": "agent-evals:audit", "event": {tenant_id, seq, at, actor, action, target, input_hash, prev_hash, hash}}`. That is the HTTP Event Collector's event format. A row holds only the hash of its input, never the input, so nothing secret leaves. A test plants a secret in an audited input and checks it is not in any post.
- **Order and delivery.** A chain's rows commit in seq order, because the head is locked while a row is added. So reading rows after the cursor never skips one. The post runs outside a transaction. The cursor moves only after a 2xx. A failure is logged as `siem.failed` with the status, never the reply, and the same rows are sent on the next tick. A SIEM may therefore see a row twice. `tenant_id` and `seq` identify it.
- **Across tenants.** The forwarder lists chains with a `SECURITY DEFINER` function that returns ids only, as the online poll does. It reads each chain as that tenant, under row-level security. `tenants.py` stays the only module that leaves the tenant scope.
- **Deletes.** `siem_cursors` is kept when a tenant is deleted, like the chain, so the `tenant.delete` row is still sent.
- **Settings.** `EVALS_SIEM_URL` must be http or https with no user name. The operator sets it, so a private address is allowed, such as a Vector container on the VM. `EVALS_SIEM_AUTHORIZATION` is sent as the whole header value and is not shown in the settings' repr.

### Alternatives

- **Syslog.** Rejected: plain syslog has no delivery receipt, so at-least-once is impossible, and TLS syslog needs certificates on both ends. Every common SIEM has an HTTP input.
- **Send each row as it is written.** Rejected: it would put a network call inside every write's transaction, or lose rows when the SIEM is down. The tick adds at most a minute of delay.
- **A SIEM per tenant.** Not built: the operator's security team runs one log store. Rows carry `tenant_id`, so the SIEM can route them.

### Verification

| Test | Shows |
|---|---|
| `test_pl3_r5_a_row_is_an_hec_event_with_no_input` | The event fields equal the row, and the time is the row's time |
| `test_pl3_r5_a_refused_post_names_the_status_only` | The authorization header is sent. A 503 is "the SIEM answered 503" |
| `test_pl3_r5_the_url_is_checked_and_the_header_is_not_shown` | ftp, a user name and a bare host are refused. An http URL on the VM is accepted. The header is not in the repr |
| `test_pl3_r5_every_chain_is_sent_in_order_once` (Postgres) | Two tenants' rows are sent in seq order. A second pass sends nothing. A new row is sent alone. The cursors end at 4 and 2. The planted secret is in no post |
| `test_pl3_r5_a_failed_post_is_sent_again` (Postgres) | A 500 is logged and moves no cursor. The next pass sends both rows |
| `test_pl3_r5_batches_and_no_url_sends_nothing` (Postgres) | No URL, no post. With a batch of 2, five rows go as 2, 2, 1 |

`docker compose config` accepts the VM file with the new settings.

### Limits

- Not sent to a live SIEM. The format follows the HEC documentation and is tested against a fake HTTP client.
- One endpoint for every tenant.
- DNS rebinding is not relevant: the operator sets the URL.
