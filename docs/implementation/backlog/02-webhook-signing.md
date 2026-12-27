# B2 Webhook signing (PL18)

**Status: built.** Each new webhook alert rule gets its own signature secret. Every post carries `webhook-id`, `webhook-timestamp` and `webhook-signature` headers in the [Standard Webhooks](https://www.standardwebhooks.com/) form. Because of this, a receiver can check that the alert came from this service and was not replayed.

| | |
|---|---|
| Service | `new_signing_secret`, `sign`, `signed_request` and the `alert` handler in [alerts.py](../../../evalservice/alerts.py); `AlertRuleCreated` in [schemas.py](../../../evalservice/schemas.py) |
| UI | The "Add a rule" form in [Alerts.tsx](../../../web/src/pages/Alerts.tsx) shows the secret one time |
| Tests | [test_alerts.py](../../../tests/test_alerts.py): `test_b2_signature_matches_the_standard_webhooks_vector`, `test_b2_a_signed_request_covers_the_exact_body` (standard library), `test_b2_a_webhook_post_is_signed_with_the_rule_secret` and the extended `test_pl1_r3_the_webhook_url_is_never_shown_or_logged` (Postgres); [alerts.test.tsx](../../../web/src/pages/alerts.test.tsx) |
| Plan | The "Not done" list of [M4.4](../m4/04-alerts.md) |

## 1. Why

In M4.4 a webhook was protected only by its URL, as with Slack-style hooks. A custom receiver had no way to tell a real alert from a forged or replayed post. A forged post can, for example, open an incident or page someone.

## 2. High-level design

```mermaid
sequenceDiagram
    participant A as Admin (S13)
    participant S as Service
    participant V as Vault (alert_rules.target_ciphertext)
    participant W as Worker: alert job
    participant R as Receiver
    A->>S: POST /alert-rules (webhook URL)
    S->>V: seal {target, signing_secret}
    S-->>A: rule + signing_secret (only here)
    W->>V: open the rule's sealed blob
    W->>R: POST body, webhook-id = alert id,<br/>webhook-timestamp, webhook-signature
    R->>R: HMAC-SHA256 of "id.timestamp.body",<br/>reject if old or different
```

## 3. Low-level design

- **The secret:** `whsec_` followed by 32 random bytes in base64, made by `secrets.token_bytes` when a webhook rule is created.
  - It is sealed in the same vault blob as the URL, so it needs no migration and no new column.
  - Rules are never edited (M4.4), so a rule keeps its secret for life. To rotate it, delete the rule and add a new one.
  - Email rules have no secret.
- **The reply:** `POST /api/v1/alert-rules` returns `AlertRuleCreated`, which is the rule plus `signing_secret`. `GET /alert-rules` never returns it. The audit row records `"signed": true` and not the secret.
- **The signature:** `v1,` followed by the base64 of HMAC-SHA256 over `<webhook-id>.<webhook-timestamp>.<body>`. The key is the base64-decoded part after `whsec_`.
  - This is the Standard Webhooks scheme, and the test checks the specification's published vector. So the standard's libraries (`standardwebhooks`, `svix`) check our posts without custom code.
- **The body** is the M4.4 JSON, now serialised one time (sorted keys, no spaces) and posted as raw bytes. The signed bytes are exactly the sent bytes.
- **`webhook-id`** is the alert id. A retried job sends the same id, so a receiver can drop duplicates.
- **`webhook-timestamp`** is the time of each try in Unix seconds, so receivers can reject old posts. The Standard Webhooks default tolerance is five minutes.
- **Rules made before B2** have no secret in their sealed blob. Their posts carry the id and timestamp but no signature. Recreate them to get one.

## 4. Alternatives

- **An `X-Signature` header of our own,** as the M4.4 note suggested. Rejected: a standard scheme comes with libraries for receivers. A custom scheme needs its own documentation and test vectors.
- **One secret per tenant.** Rejected: a leak exposes every rule. Also, a rotation of the secret changes every receiver.
- **A rotate endpoint.** Not added. It edits a rule. M4.4 avoids edits, so that the audit log shows each change as a delete and an add.

## 5. Verification

- The specification's test vector matches.
- A signed request covers the exact body. A different timestamp gives a different signature, and a rule with no secret posts no signature header.
- A delivered alert's headers check with the secret from the create reply. `webhook-id` is the alert id, and the body's alert id matches.
- The secret is not in these places:
  - the rules list and alerts;
  - audit events, job errors and job payloads;
  - the tenant export and the stored ciphertext.
- UI: after a webhook rule is added, the secret shows one time and goes away after "I have copied it".

## 6. Changes for users

- Copy the secret shown when you add a webhook rule into the receiver.
- To check a post, recompute the signature or use a Standard Webhooks library. Reject posts with a timestamp more than five minutes old.
- Slack-style webhooks ignore the headers, so nothing changes for them.

## 7. Limits

- Not checked against a live receiver. The tests use a fake HTTP client.
- A rule made before B2 stays unsigned until it is recreated.
