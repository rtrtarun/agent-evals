"""D6 retention (M2.4): runs 1 year, audit events 7 years. Also expired sign-in attempts and
sessions (SR-5, migration 0009), jobs finished over a year ago (M3.0, migration 0010) and
draft cases unchanged for 90 days (M3.2, migration 0012). Job errors go with their job, and
judge inputs with their evaluation (M4.1, migration 0016), and so do judge alignments and
their results (M4.6, migration 0020). Alerts and their events go a year after their last
event (M4.4, migration 0021), and online scores a year after scoring (M4.8, migration 0022).

    python -m evalservice retention [--dry-run]

An operator command, never an HTTP route. It works as evals_retention, whose row-level
policies (migration 0005) match only rows past their limit. So the DELETEs below carry no
WHERE: Postgres decides which rows are old enough, and refuses any other.
"""

TABLES = ("alert_events", "alerts", "online_scores", "draft_cases", "job_errors", "judge_spend", "jobs",
          "draft_changes", "reviews", "comparisons", "alignment_results", "judge_alignments",
          "judge_results", "judge_inputs", "export_inputs", "check_results", "run_results", "manifests",
          "evaluations", "audit_events", "sessions", "oidc_logins")


def run(conn, dry_run=False):
    """Delete what D6 allows, children first. Returns {table: rows deleted (or due)}."""
    counts = {}
    with conn.transaction():
        conn.execute("SET LOCAL ROLE evals_retention")
        for table in TABLES:
            if dry_run:
                counts[table] = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            else:
                counts[table] = conn.execute(f"DELETE FROM {table}").rowcount
    return counts
