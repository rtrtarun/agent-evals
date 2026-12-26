"""M4.4 Alerts (PL18; D9 A: email and one generic webhook).

A tenant's maintainers set rules. Each rule watches one metric (PL18.R1):

    regression       an evaluation whose stored comparison has regressions        -> S4
    pass_rate        an evaluation whose pass rate is below the threshold          -> S1
    label_mismatch   an evaluation with a run whose verdict differs from its label -> S2
    new_cluster      a failure cluster absent from the comparison's base (PL28.R4) -> S2
    judge_agreement  the advisory judge's agreement with labels fell by more than
                     the threshold since the previous evaluation it judged         -> S5
    unknown_tool     an imported trace calls a tool the mock environment does not
                     know, the first time the rule sees that name                  -> S11
    dead_letter      a job went dead (alert jobs excepted, so a broken channel
                     cannot alert about itself)                                    -> S12
    online_pass_rate a UTC day's online pass rate, once it has 20 scored traces,
                     is below the threshold (PL22.R4)                              -> S1

The evaluator runs in the worker every minute (evaluate_all). It reads the store, not
Prometheus, under each tenant's own scope; evals_alert_tenants() only names the tenants with
a rule. Each rule looks only at what was stored since it was made, so a new rule does not alert
on history, and within LOOKBACK (two days), which bounds a cycle's work.

Each event fires once per rule (alert_events). Events of one rule and subject (a dataset, a
job kind, a judge model) inside the rule's window join the open alert and raise its count;
only a new alert is sent (PL18.R3). Sending is an `alert` job, so a failed send is retried
and ends as a dead letter (PL5). A muted rule records its events on a muted alert and sends
nothing, so nothing fires late when the mute ends. Mutes are audited.

The message names the rule, what happened and a link to the screen that explains it
(PL18.R2). It carries ids and counts, never recorded text.
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import socket
import time
from datetime import timedelta

from . import alignment, audit, jobs, online, scoped, vault
from .scoped import TenantContext

METRICS = ("regression", "pass_rate", "label_mismatch", "new_cluster", "judge_agreement",
           "unknown_tool", "dead_letter", "online_pass_rate")
CHANNELS = ("email", "webhook")
# The tools the mock environment knows (evalsuite/models.py and environment.py).
KNOWN_TOOLS = ("list_disks", "get_disk_metrics", "estimate_savings", "create_snapshot",
               "notify_owner", "create_ticket", "delete_disk")
EMAIL = re.compile(r"[^@\s<>,;\"']{1,64}@[A-Za-z0-9.-]{1,180}\.[A-Za-z]{2,24}")
WEBHOOK = re.compile(r"https://[^\s/?#@]+(/\S*)?")
MAX_MUTE_MINUTES = 30 * 24 * 60
# How far back a cycle looks for events. A cycle runs every minute and an event fires once,
# so this only bounds the work; a worker stopped for longer misses the events in between.
LOOKBACK = timedelta(days=2)
LOG = logging.getLogger("evalservice.alerts")


def _secret_name(rule_id):
    return f"alert_rule:{rule_id}"


# Webhook signing (backlog B2), in the Standard Webhooks form: the receiver recomputes
# HMAC-SHA256 over "<webhook-id>.<webhook-timestamp>.<body>" with the rule's secret.
def new_signing_secret():
    return "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()


def sign(secret, message_id, timestamp, body):
    """The `webhook-signature` value for these exact body bytes."""
    key = base64.b64decode(secret.removeprefix("whsec_"))
    signed = f"{message_id}.{timestamp}.".encode() + body
    return "v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()


def signed_request(secret, message_id, body, timestamp):
    """The body bytes and headers of one webhook post. A rule made before B2 has no secret:
    its posts carry the id and time but no signature."""
    data = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    headers = {"content-type": "application/json", "webhook-id": message_id,
               "webhook-timestamp": str(timestamp)}
    if secret:
        headers["webhook-signature"] = sign(secret, message_id, timestamp, data)
    return data, headers


def check_rule(metric, threshold, channel, target):
    """Raise ValueError unless the rule makes sense. Returns the threshold to store."""
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}")
    if metric in ("pass_rate", "online_pass_rate"):
        if threshold is None or not 0 < threshold <= 1:
            raise ValueError(f"a {metric} rule needs a threshold above 0 and at most 1")
    elif metric == "judge_agreement":
        threshold = 0.0 if threshold is None else threshold
        if not 0 <= threshold < 1:
            raise ValueError("a judge_agreement threshold is a drop from 0 to below 1")
    elif threshold is not None:
        raise ValueError(f"a {metric} rule takes no threshold")
    if channel == "email" and not EMAIL.fullmatch(target):
        raise ValueError("the target must be one email address")
    if channel == "webhook" and not (WEBHOOK.fullmatch(target) and len(target) <= 500):
        raise ValueError("the target must be an https URL with no user name in it")
    if channel not in CHANNELS:
        raise ValueError(f"unknown channel {channel!r}")
    return threshold


def summary_of(channel, target):
    """What is shown of a target: the address, or the webhook URL's host only."""
    return target if channel == "email" else "https://" + target[8:].split("/", 1)[0] + "/..."


def create(conn, ctx, settings, name, metric, channel, target, threshold=None, window=60):
    threshold = check_rule(metric, threshold, channel, target)
    rule_id = "ar_" + secrets.token_hex(6)
    secret = new_signing_secret() if channel == "webhook" else None
    sealed = vault.encrypt(settings, ctx.tenant_id, _secret_name(rule_id),
                           {"target": target, **({"signing_secret": secret} if secret else {})})
    shown = summary_of(channel, target)
    with scoped.tx(conn, ctx):
        conn.execute("INSERT INTO alert_rules (tenant_id, rule_id, name, metric, threshold, "
                     "channel, target_summary, target_ciphertext, window_minutes, created_by) "
                     "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                     (ctx.tenant_id, rule_id, name, metric, threshold, channel, shown, sealed,
                      window, ctx.actor))
        audit.record(conn, ctx, "alert.rule_create", f"alert_rule:{rule_id}",
                     {"name": name, "metric": metric, "threshold": threshold,
                      "channel": channel, "target": shown, "window_minutes": window,
                      "signed": secret is not None})
    # The signing secret is shown once, in this reply, and kept only in the vault.
    return {**rule(conn, ctx, rule_id), "signing_secret": secret}


_RULE = ("SELECT r.rule_id, r.name, r.metric, r.threshold, r.channel, r.target_summary AS "
         "target, r.window_minutes, r.created_by, r.created_at, "
         "(SELECT m.until FROM alert_mutes m WHERE m.tenant_id = r.tenant_id AND "
         " m.rule_id = r.rule_id ORDER BY m.mute_id DESC LIMIT 1) AS mute_until "
         "FROM alert_rules r WHERE r.tenant_id = %s AND r.deleted_at IS NULL ")


def _shown(found, now):
    if found is None:
        return None
    until = found.pop("mute_until")
    return {**found, "muted_until": until if until and until > now else None}


def rule(conn, ctx, rule_id):
    with scoped.tx(conn, ctx):
        now = conn.execute("SELECT now() AS n").fetchone()["n"]
        return _shown(conn.execute(_RULE + "AND r.rule_id = %s",
                                   (ctx.tenant_id, rule_id)).fetchone(), now)


def rules(conn, ctx):
    with scoped.tx(conn, ctx):
        now = conn.execute("SELECT now() AS n").fetchone()["n"]
        return [_shown(r, now) for r in conn.execute(
            _RULE + "ORDER BY r.created_at, r.rule_id", (ctx.tenant_id,)).fetchall()]


def delete(conn, ctx, rule_id):
    """Stop a rule; its alerts stay. True if there was a live rule."""
    with scoped.tx(conn, ctx):
        gone = conn.execute("UPDATE alert_rules SET deleted_at = now() WHERE tenant_id = %s "
                            "AND rule_id = %s AND deleted_at IS NULL",
                            (ctx.tenant_id, rule_id)).rowcount
        if gone:
            audit.record(conn, ctx, "alert.rule_delete", f"alert_rule:{rule_id}", {})
    return bool(gone)


def mute(conn, ctx, rule_id, minutes, reason=""):
    """Mute a rule for `minutes` from now; 0 ends a mute. Audited (PL18.R3). None if there
    is no live rule."""
    if not 0 <= minutes <= MAX_MUTE_MINUTES:
        raise ValueError(f"minutes must be 0 to {MAX_MUTE_MINUTES}")
    with scoped.tx(conn, ctx):
        if rule(conn, ctx, rule_id) is None:
            return None
        until = conn.execute(
            "INSERT INTO alert_mutes (tenant_id, rule_id, until, reason, created_by) "
            "VALUES (%s, %s, now() + make_interval(mins => %s), %s, %s) RETURNING until",
            (ctx.tenant_id, rule_id, minutes, reason, ctx.actor)).fetchone()["until"]
        audit.record(conn, ctx, "alert.mute", f"alert_rule:{rule_id}",
                     {"minutes": minutes, "until": until.isoformat(), "reason": reason})
    return rule(conn, ctx, rule_id)


def mutes(conn, ctx, limit=100):
    return scoped.rows(conn, ctx, "SELECT m.rule_id, r.name, m.until, m.reason, m.created_by, "
                       "m.created_at FROM alert_mutes m JOIN alert_rules r USING "
                       "(tenant_id, rule_id) WHERE m.tenant_id = %s "
                       "ORDER BY m.mute_id DESC LIMIT %s", (ctx.tenant_id, limit))


def recent(conn, ctx, limit=100):
    """The newest alerts with their rule and how their sending went."""
    return scoped.rows(
        conn, ctx,
        "SELECT a.alert_id, a.rule_id, r.name AS rule, r.metric, r.channel, a.subject, "
        "a.title, a.link, a.detail, a.events, a.muted, a.opened_at, a.last_at, "
        "j.status AS delivery, j.last_error AS delivery_error FROM alerts a "
        "JOIN alert_rules r USING (tenant_id, rule_id) "
        "LEFT JOIN jobs j ON j.tenant_id = a.tenant_id AND j.kind = 'alert' "
        "AND j.idempotency_key = a.alert_id "
        "WHERE a.tenant_id = %s ORDER BY a.opened_at DESC, a.alert_id LIMIT %s",
        (ctx.tenant_id, limit))


# Detectors: each yields events (key, subject, title, link, detail) for one rule.

def _evaluations(conn, ctx, since):
    return conn.execute(
        "SELECT evaluation_id, dataset_id, report->'summary' AS summary, "
        "jsonb_array_length(COALESCE(report->'label_mismatches', '[]')) AS mismatches "
        "FROM evaluations WHERE tenant_id = %s AND ingested_at >= %s "
        "ORDER BY ingested_at, evaluation_id", (ctx.tenant_id, since)).fetchall()


def _comparisons(conn, ctx, since, report=False):
    return conn.execute(
        "SELECT k.evaluation_id, e.dataset_id, k.base, k.new, k.comparison->'regressions' AS "
        f"regressions{', e.report' if report else ''} FROM comparisons k "
        "JOIN evaluations e USING (tenant_id, evaluation_id) "
        "WHERE k.tenant_id = %s AND e.ingested_at >= %s "
        "ORDER BY e.ingested_at, k.evaluation_id, k.base, k.new",
        (ctx.tenant_id, since)).fetchall()


def _regression(conn, ctx, rule):
    for k in _comparisons(conn, ctx, rule["since"]):
        n = len(k["regressions"] or [])
        if n:
            yield (f"regression:{k['evaluation_id']}:{k['base']}:{k['new']}",
                   f"dataset:{k['dataset_id']}",
                   f"{n} regression{'s' * (n != 1)} from {k['base']} to {k['new']}",
                   f"/compare?e={k['evaluation_id']}&base={k['base']}&new={k['new']}",
                   {"evaluation_id": k["evaluation_id"], "regressions": n,
                    "cases": sorted({r["case_id"] for r in k["regressions"]})[:10]})


def _pass_rate(conn, ctx, rule):
    for e in _evaluations(conn, ctx, rule["since"]):
        runs = e["summary"]["runs"]
        rate = e["summary"]["verdicts"].get("PASS", 0) / runs if runs else None
        if rate is not None and rate < rule["threshold"]:
            yield (f"pass_rate:{e['evaluation_id']}", f"dataset:{e['dataset_id']}",
                   f"pass rate {rate:.0%} is below {rule['threshold']:.0%}",
                   f"/?e={e['evaluation_id']}",
                   {"evaluation_id": e["evaluation_id"], "pass_rate": round(rate, 4),
                    "runs": runs})


def _label_mismatch(conn, ctx, rule):
    for e in _evaluations(conn, ctx, rule["since"]):
        if e["mismatches"]:
            n = e["mismatches"]
            yield (f"label_mismatch:{e['evaluation_id']}", f"dataset:{e['dataset_id']}",
                   f"{n} run{'s' * (n != 1)} disagree with their label",
                   f"/runs?e={e['evaluation_id']}&label_mismatch=true",
                   {"evaluation_id": e["evaluation_id"], "label_mismatches": n})


def _new_cluster(conn, ctx, rule):
    from evalsuite import api
    for k in _comparisons(conn, ctx, rule["since"], report=True):
        key = f"new_cluster:{k['evaluation_id']}:{k['base']}:{k['new']}"
        if _seen(conn, ctx, rule, key):   # skip clustering a report again
            continue
        try:
            found = [c for c in api.clusters(k["report"], k["base"], [k["new"]]) if c["new"]]
        except ValueError:   # the base was not in this evaluation
            continue
        if found:
            n = len(found)
            yield (key, f"dataset:{k['dataset_id']}",
                   f"{n} new failure cluster{'s' * (n != 1)} in {k['new']} since {k['base']}",
                   f"/runs?e={k['evaluation_id']}&group=failure&base={k['base']}"
                   f"&version={k['new']}",
                   {"evaluation_id": k["evaluation_id"],
                    "clusters": [{"check_id": c["check_id"], "size": len(c["members"])}
                                 for c in found[:5]]})


def _judge_agreement(conn, ctx, rule):
    pending = {r["e"] for r in conn.execute(
        "SELECT DISTINCT payload->>'evaluation_id' AS e FROM jobs WHERE tenant_id = %s AND "
        "kind = 'judge' AND status IN ('queued', 'running') AND NOT payload ? 'alignment_id'",
        (ctx.tenant_id,)).fetchall()}
    last = {}
    for row in alignment.calibration(conn, ctx):
        series = (row["provider"], row["model"], row["criteria_version"])
        before, rate = last.get(series), row["agreement_rate"]
        if rate is None or row["evaluation_id"] in pending:
            continue
        last[series] = row
        if (before is not None and row["at"] >= rule["since"]
                and rate < before["agreement_rate"] - rule["threshold"]):
            eid = row["evaluation_id"]
            yield (f"judge_agreement:{eid}:{':'.join(series)}", "judge:" + " ".join(series),
                   f"judge agreement fell from {before['agreement_rate']:.0%} to {rate:.0%} "
                   f"({row['provider']} {row['model']}, criteria {row['criteria_version']})",
                   f"/checks?tab=judge&e={eid}",
                   {"evaluation_id": eid, "previous": before["evaluation_id"],
                    "from": before["agreement_rate"], "to": rate})


def _unknown_tool(conn, ctx, rule):
    found = conn.execute(
        "SELECT DISTINCT ON (c.name) c.name, d.draft_id FROM draft_cases d, "
        "jsonb_array_elements(d.body->'runs') AS r, "
        "LATERAL (SELECT t->>'name' AS name FROM jsonb_array_elements(r->'tool_calls') t) c "
        "WHERE d.tenant_id = %s AND d.source = 'trace' AND d.body IS NOT NULL "
        "AND d.created_at >= %s AND NOT (c.name = ANY(%s)) "
        "ORDER BY c.name, d.created_at, d.draft_id",
        (ctx.tenant_id, rule["since"], list(KNOWN_TOOLS))).fetchall()
    for f in found:
        name = (f["name"] or "")[:100]
        yield (f"unknown_tool:{name}", "tools", f"an imported trace calls unknown tool {name!r}",
               f"/drafts/{f['draft_id']}", {"tool": name, "draft_id": f["draft_id"]})


def _dead_letter(conn, ctx, rule):
    for j in conn.execute("SELECT job_id, kind, last_error, finished_at FROM jobs "
                          "WHERE tenant_id = %s AND status = 'dead' AND kind <> 'alert' "
                          "AND finished_at >= %s ORDER BY finished_at, job_id",
                          (ctx.tenant_id, rule["since"])).fetchall():
        yield (f"dead_letter:{j['job_id']}:{j['finished_at'].isoformat()}", f"kind:{j['kind']}",
               f"a {j['kind']} job is dead: {(j['last_error'] or 'no error kept')[:200]}",
               f"/jobs?status=dead&job={j['job_id']}", {"job_id": j["job_id"], "kind": j["kind"]})


def _online_pass_rate(conn, ctx, rule):
    for d in online.days(conn, ctx, rule["since"]):
        if d["scored"] < online.MIN_FOR_ALERT:
            continue
        rate = d["passed"] / d["scored"]
        if rate < rule["threshold"]:
            yield (f"online_pass_rate:{d['day'].isoformat()}", "online",
                   f"online pass rate {rate:.0%} on {d['day'].isoformat()} is below "
                   f"{rule['threshold']:.0%}", "/",
                   {"day": d["day"].isoformat(), "pass_rate": round(rate, 4),
                    "scored": d["scored"]})


DETECTORS = {"regression": _regression, "pass_rate": _pass_rate,
             "label_mismatch": _label_mismatch, "new_cluster": _new_cluster,
             "judge_agreement": _judge_agreement, "unknown_tool": _unknown_tool,
             "dead_letter": _dead_letter, "online_pass_rate": _online_pass_rate}


def _seen(conn, ctx, rule, key):
    return conn.execute("SELECT 1 FROM alert_events WHERE tenant_id = %s AND rule_id = %s AND "
                        "event_key = %s", (ctx.tenant_id, rule["rule_id"], key)).fetchone()


def _fire(conn, ctx, rule, event, muted, now):
    """Record one event: join the open alert of its rule and subject, or open (and, unless
    muted, send) a new one. Returns the id of a new alert that will be sent, or None."""
    key, subject, title, link, detail = event
    if _seen(conn, ctx, rule, key):
        return None
    open_ = conn.execute(
        "SELECT alert_id FROM alerts WHERE tenant_id = %s AND rule_id = %s AND subject = %s "
        "AND muted = %s AND opened_at > %s ORDER BY opened_at DESC LIMIT 1",
        (ctx.tenant_id, rule["rule_id"], subject, muted,
         now - timedelta(minutes=rule["window_minutes"]))).fetchone()
    sent = None
    if open_:
        alert_id = open_["alert_id"]
        conn.execute("UPDATE alerts SET events = events + 1, last_at = %s WHERE tenant_id = %s "
                     "AND alert_id = %s", (now, ctx.tenant_id, alert_id))
    else:
        alert_id = "alert_" + secrets.token_hex(6)
        conn.execute("INSERT INTO alerts (tenant_id, alert_id, rule_id, subject, muted, title, "
                     "link, detail, opened_at, last_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, "
                     "%s, %s)", (ctx.tenant_id, alert_id, rule["rule_id"], subject, muted, title,
                                 link, json.dumps(detail), now, now))
        if not muted:
            jobs.enqueue(conn, ctx, "alert", {"alert_id": alert_id}, key=alert_id)
            sent = alert_id
    conn.execute("INSERT INTO alert_events (tenant_id, rule_id, event_key, alert_id, at) "
                 "VALUES (%s, %s, %s, %s, %s)", (ctx.tenant_id, rule["rule_id"], key, alert_id,
                                                 now))
    return sent


def evaluate(conn, ctx, now=None):
    """One evaluator cycle for one tenant. Returns the ids of the alerts it opened to send
    (a muted rule's alerts are recorded, not returned). Skips the tenant if another worker is
    evaluating it."""
    opened = []
    with scoped.tx(conn, ctx):
        mine = conn.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok",
                            ("evals-alerts:" + ctx.tenant_id,)).fetchone()["ok"]
        if not mine:
            return opened
        now = now or conn.execute("SELECT now() AS n").fetchone()["n"]
        for found in conn.execute(
                "SELECT r.*, (SELECT m.until FROM alert_mutes m WHERE m.tenant_id = r.tenant_id "
                "AND m.rule_id = r.rule_id ORDER BY m.mute_id DESC LIMIT 1) AS mute_until "
                "FROM alert_rules r WHERE r.tenant_id = %s AND r.deleted_at IS NULL "
                "ORDER BY r.created_at, r.rule_id", (ctx.tenant_id,)).fetchall():
            muted = bool(found["mute_until"] and found["mute_until"] > now)
            found["since"] = max(found["created_at"], now - LOOKBACK)
            for event in DETECTORS[found["metric"]](conn, ctx, found):
                made = _fire(conn, ctx, found, event, muted, now)
                if made:
                    opened.append(made)
    return opened


def evaluate_all(conn, now=None):
    """One evaluator cycle for every tenant with a rule; returns how many alerts it opened
    to send. A tenant whose cycle fails is logged (by error type only) and the others go on."""
    with conn.transaction():
        tenants = [r["t"] for r in conn.execute("SELECT evals_alert_tenants() AS t").fetchall()]
    opened = 0
    for tenant in tenants:
        try:
            opened += len(evaluate(conn, TenantContext(tenant, "admin", "alerts"), now))
        except Exception as error:   # one tenant's failure must not stop the others
            LOG.warning(json.dumps({"event": "alerts.failed", "tenant": tenant,
                                    "error": type(error).__name__}))
    if opened:
        LOG.info(json.dumps({"event": "alerts.opened", "alerts": opened}))
    return opened


# Sending (the `alert` job).

def message(settings, found):
    """The text and webhook body of an alert: the rule, what happened and the link."""
    link = settings.public_url.rstrip("/") + found["link"]
    text = (f"[agent-evals] {found['rule']}: {found['title']}\n"
            f"Tenant {found['tenant_id']}, {found['subject']}. Open: {link}")
    body = {"text": text, "alert": {
        "alert_id": found["alert_id"], "tenant": found["tenant_id"],
        "rule_id": found["rule_id"], "rule": found["rule"], "metric": found["metric"],
        "subject": found["subject"], "title": found["title"], "link": link,
        "events": found["events"], "opened_at": found["opened_at"].isoformat(),
        "detail": found["detail"]}}
    return text, body


def check_host(url, allowed=(), resolve=socket.getaddrinfo):
    """SR-7 for webhooks: an https URL whose host resolves to public addresses only, unless
    an operator allowed the host by name."""
    import ipaddress
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise jobs.JobError("the webhook must be an https URL", retry=False)
    host = parts.hostname.lower()
    if host in allowed:
        return
    try:
        infos = resolve(host, parts.port or 443, 0, socket.SOCK_STREAM)
    except OSError as error:
        raise jobs.JobError("the webhook host does not resolve") from error
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global:
            raise jobs.JobError("the webhook host resolves to a private address; an operator "
                                "can allow it in EVALS_PRIVATE_WEBHOOK_HOSTS", retry=False)


def send_email(settings, to, subject, text, smtp=None):
    import smtplib
    import ssl
    from email.message import EmailMessage
    if not settings.smtp_host:
        raise jobs.JobError("email is off: set EVALS_SMTP_HOST and EVALS_SMTP_FROM", retry=False)
    mail = EmailMessage()
    mail["From"], mail["To"] = settings.smtp_from, to
    mail["Subject"] = " ".join(subject.split())[:200]
    mail.set_content(text)
    context = ssl.create_default_context()
    make = smtp or (smtplib.SMTP_SSL if settings.smtp_tls == "ssl" else smtplib.SMTP)
    options = {"context": context} if settings.smtp_tls == "ssl" else {}
    try:
        with make(settings.smtp_host, settings.smtp_port, timeout=10, **options) as server:
            if settings.smtp_tls == "starttls":
                server.starttls(context=context)
            if settings.smtp_user:
                server.login(settings.smtp_user, settings.smtp_password or "")
            server.send_message(mail)
    except (smtplib.SMTPException, OSError) as error:
        raise jobs.JobError(f"the mail server refused or could not be reached "
                            f"({type(error).__name__})") from error


def install(settings, http=None, smtp=None, resolve=socket.getaddrinfo, clock=time.time):
    """Register the `alert` job handler. Tests pass a fake http client, SMTP class, resolver
    and clock."""

    @jobs.handler("alert")
    def deliver(conn, ctx, payload):
        found = conn.execute(
            "SELECT a.*, r.name AS rule, r.metric, r.channel, r.target_ciphertext, "
            "r.deleted_at FROM alerts a JOIN alert_rules r USING (tenant_id, rule_id) "
            "WHERE a.tenant_id = %s AND a.alert_id = %s",
            (ctx.tenant_id, payload["alert_id"])).fetchone()
        if found is None or found["deleted_at"] is not None:
            return {"sent": False, "why": "the rule was deleted"}
        try:
            sealed = vault.decrypt(settings, ctx.tenant_id, _secret_name(found["rule_id"]),
                                   found["target_ciphertext"])
            target = sealed["target"]
        except (vault.SecretsOff, vault.SecretUnreadable) as error:
            raise jobs.JobError(str(error), retry=False) from error
        text, body = message(settings, found)
        if found["channel"] == "email":
            send_email(settings, target, text.split("\n", 1)[0], text, smtp)
            return {"sent": True, "channel": "email"}
        check_host(target, settings.private_webhook_hosts, resolve)
        client = http
        if client is None:
            import httpx
            client = httpx.Client(timeout=10, follow_redirects=False)
        try:
            # The alert id is the message id, so a retried post can be recognised.
            data, headers = signed_request(sealed.get("signing_secret"), found["alert_id"],
                                           body, int(clock()))
            answer = client.post(target, content=data, headers=headers)
        except Exception as error:   # httpx errors; the URL may hold a token, so no text
            raise jobs.JobError(f"the webhook could not be reached ({type(error).__name__})") \
                from error
        finally:
            if http is None:
                client.close()
        if not 200 <= answer.status_code < 300:
            raise jobs.JobError(f"the webhook answered {answer.status_code}",
                                retry=answer.status_code in (408, 429) or answer.status_code >= 500)
        return {"sent": True, "channel": "webhook", "status": answer.status_code}

    return deliver


def register(app, auth, conn):
    """S13: rules, recent alerts and mutes."""
    from fastapi import Body, Depends, Query, Response
    from starlette.exceptions import HTTPException

    from . import schemas
    from .auth.permissions import openapi as action

    settings = app.state.settings

    @app.get("/api/v1/alert-rules", response_model=list[schemas.AlertRule], **action("read"))
    def get_rules(c=Depends(conn), ctx=Depends(auth.require("read"))):
        """The tenant's live alert rules (S13). A webhook shows its host only."""
        return rules(c, ctx)

    @app.post("/api/v1/alert-rules", response_model=schemas.AlertRuleCreated, status_code=201,
              **action("alerts.manage"))
    def post_rule(body: schemas.AlertRuleRequest = Body(...), c=Depends(conn),
                  ctx=Depends(auth.require("alerts.manage"))):
        """Add a rule (PL18.R1). The target is stored encrypted. A webhook rule gets a signing
        secret, returned only here (backlog B2). Audited."""
        try:
            return create(c, ctx, settings, body.name, body.metric, body.channel, body.target,
                          body.threshold, body.window_minutes)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        except vault.SecretsOff as error:
            raise HTTPException(503, str(error)) from error

    @app.delete("/api/v1/alert-rules/{rule_id}", status_code=204, **action("alerts.manage"))
    def delete_rule(rule_id: str, c=Depends(conn), ctx=Depends(auth.require("alerts.manage"))):
        """Stop a rule. Its alerts stay; an unsent one is not sent. Audited."""
        if not delete(c, ctx, rule_id):
            raise HTTPException(404, f"no alert rule {rule_id}")
        return Response(status_code=204)

    @app.post("/api/v1/alert-rules/{rule_id}/mute", response_model=schemas.AlertRule,
              **action("alerts.manage"))
    def mute_rule(rule_id: str, body: schemas.AlertMuteRequest = Body(...), c=Depends(conn),
                  ctx=Depends(auth.require("alerts.manage"))):
        """Mute a rule for some minutes; 0 ends the mute (PL18.R3). Audited."""
        found = mute(c, ctx, rule_id, body.minutes, body.reason)
        if found is None:
            raise HTTPException(404, f"no alert rule {rule_id}")
        return found

    @app.get("/api/v1/alerts", response_model=list[schemas.Alert], **action("read"))
    def get_alerts(limit: int = Query(100, ge=1, le=500), c=Depends(conn),
                   ctx=Depends(auth.require("read"))):
        """Recent alerts, newest first, with how sending went (S13)."""
        return recent(c, ctx, limit)

    @app.get("/api/v1/alert-mutes", response_model=list[schemas.AlertMute], **action("read"))
    def get_mutes(limit: int = Query(100, ge=1, le=500), c=Depends(conn),
                  ctx=Depends(auth.require("read"))):
        """Mutes, newest first (S13)."""
        return mutes(c, ctx, limit)
