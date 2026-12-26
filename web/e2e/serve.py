"""Seed the database and serve the built UI for the Playwright tests.

Playwright starts this as its web server. It evaluates and compares cases/ and
evaluates the hostile fixture into a temporary folder, ingests both (the second
as dataset "hostile"), and the committed Ollama judge run as dataset "judged" (M4.6).
It adds two alert rules and runs one evaluator cycle, so S13 has alerts (M4.4); with no
worker, they stay unsent. It turns online evaluation on and scores the OTLP fixture's two
traces, so S1 shows the online panel (M4.8). Then it serves the API and web/dist on --port. Needs
EVALS_DATABASE_URL and requirements-service.txt. Ingest is idempotent, so a reused database
is fine.
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOSTILE = ROOT / "tests" / "fixtures" / "web" / "hostile"
DIST = ROOT / "web" / "dist"


def _python(*args):
    subprocess.run([sys.executable, *map(str, args)], cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8002)
    port = parser.parse_args().port
    if not (DIST / "index.html").is_file():
        sys.exit("web/dist is missing: run npm run build first")
    with tempfile.TemporaryDirectory() as tmp:
        samples, hostile = Path(tmp, "samples"), Path(tmp, "hostile")
        _python("-m", "evalsuite", "run", "--cases", ROOT / "cases", "--out", samples)
        _python("-m", "evalsuite", "compare", "v1", "v2", "--cases", ROOT / "cases", "--out", samples)
        _python("-m", "evalsuite", "run", "--cases", HOSTILE, "--out", hostile)
        _python("-m", "evalservice", "ingest", samples, "--cases", ROOT / "cases")
        _python("-m", "evalservice", "ingest", hostile, "--cases", HOSTILE, "--dataset", "hostile")
    _python("-m", "evalservice", "ingest", ROOT / "reports" / "judge-ollama", "--cases",
            ROOT / "cases", "--dataset", "judged")
    sys.path.insert(0, str(ROOT))
    _alerts()
    _online()
    from evalservice.__main__ import main as service
    # In this process, so stopping the web server stops uvicorn too.
    return service(["serve", "--port", str(port), "--web", str(DIST)])


def _alerts():
    """Two rules that see the stored sample evaluation, and one evaluator cycle."""
    import psycopg
    from cryptography.fernet import Fernet

    from evalservice import alerts, config, db, scoped
    os.environ.setdefault("EVALS_SECRET_KEY", Fernet.generate_key().decode())
    settings, ctx = config.from_env(), scoped.cli("local")
    with db.connect() as conn:
        if alerts.rules(conn, ctx):
            return
        alerts.create(conn, ctx, settings, "Regressions", "regression", "webhook",
                      "https://hooks.example.com/services/e2e")
        alerts.create(conn, ctx, settings, "Pass rate", "pass_rate", "email",
                      "ops@example.com", threshold=0.8)
    with psycopg.connect(db.database_url(), autocommit=True) as owner:
        owner.execute("UPDATE alert_rules SET created_at = created_at - interval '1 day'")
    with db.connect() as conn:
        alerts.evaluate(conn, ctx)


def _online():
    """Online evaluation on, and the OTLP fixture's traces scored, so S1 shows the panel."""
    import dataclasses
    import json
    from evalservice import config, db, online, scoped
    from evalservice.traces.sources import otlp
    settings, ctx = config.from_env(), scoped.cli("local")
    fixture = ROOT / "tests" / "fixtures" / "traces" / "one_trace.otlp.json"
    records = otlp.parse(json.loads(fixture.read_text("utf-8")))
    tags = ("e2e", "request_type:cleanup_unconfirmed")
    online.RATE = 1.0   # score every trace here; the service keeps D11's 5%
    with db.connect() as conn:
        online.put_settings(conn, ctx, True, "e2e")
        online.receive(conn, ctx, settings, [
            dataclasses.replace(r, tags=tuple(r.tags) + tags) for r in records])


if __name__ == "__main__":
    sys.exit(main())
