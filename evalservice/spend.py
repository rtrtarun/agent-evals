"""M4.5 Judge spend per tenant against a daily limit (PL15.R3, PL1.R5).

A service admin sets a tenant's judge_usd_per_day and time zone (PUT /tenants/{id}/limits).
Before each judge call, the judge job sums the tenant's judge_spend since its local
midnight. At or over the limit, the job is deferred to the next local midnight, without
using an attempt (jobs.Deferred). After each call it records the tokens and the cost from
the configured price table (config.DEFAULT_PRICES, EVALS_MODEL_PRICES).

The check is made before a call, so the last call of a day can take spend past the limit
by one call's cost. With a limit set, a model with no price is refused rather than counted
as free.
"""
from . import jobs, scoped

_DAY_START = "date_trunc('day', now() AT TIME ZONE %s) AT TIME ZONE %s"


def limit(conn, ctx):
    """{judge_usd_per_day, time_zone}, or None when the tenant has no judge limit."""
    found = scoped.row(conn, ctx, "SELECT judge_usd_per_day::float8 AS judge_usd_per_day, "
                       "time_zone FROM tenant_limits WHERE tenant_id = %s", (ctx.tenant_id,))
    return found if found and found["judge_usd_per_day"] is not None else None


def today(conn, ctx, time_zone):
    """{spent, until}: the tenant's judge spend since its local midnight, and the next one."""
    return conn.execute(
        "SELECT COALESCE(sum(cost_usd), 0)::float8 AS spent, "
        "(date_trunc('day', now() AT TIME ZONE %s) + interval '1 day') AT TIME ZONE %s AS until "
        f"FROM judge_spend WHERE tenant_id = %s AND at >= {_DAY_START}",
        (time_zone, time_zone, ctx.tenant_id, time_zone, time_zone)).fetchone()


def check(conn, ctx, model, price):
    """Raise jobs.Deferred when today's limit is reached, or JobError (not retried) when
    there is a limit but the model has no price. Does nothing without a limit."""
    found = limit(conn, ctx)
    if found is None:
        return
    if price is None:
        raise jobs.JobError(f"the tenant has a daily judge limit but {model} has no price; "
                            "add it to EVALS_MODEL_PRICES", retry=False)
    now = today(conn, ctx, found["time_zone"])
    if now["spent"] >= found["judge_usd_per_day"]:
        raise jobs.Deferred(f"the daily judge limit of ${found['judge_usd_per_day']:.2f} is "
                            f"reached; waiting for midnight in {found['time_zone']}", now["until"])


def record(conn, ctx, job_id, evaluation_id, model, usage):
    """One judge_spend row for a call that reported usage. Insert-only."""
    if not usage:
        return
    conn.execute("INSERT INTO judge_spend (tenant_id, job_id, evaluation_id, model, "
                 "input_tokens, output_tokens, cost_usd) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                 (ctx.tenant_id, job_id, evaluation_id, model, usage.get("input_tokens"),
                  usage.get("output_tokens"), usage.get("cost_usd")))
