"""Seed the database and serve the built UI for the Playwright tests.

Playwright starts this as its web server. It evaluates and compares cases/ and
evaluates the hostile fixture into a temporary folder, ingests both (the second
as dataset "hostile"), and the committed Ollama judge run as dataset "judged" (M4.6),
then serves the API and web/dist on --port. Needs EVALS_DATABASE_URL and
requirements-service.txt. Ingest is idempotent, so a reused database is fine.
"""
import argparse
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
    from evalservice.__main__ import main as service
    # In this process, so stopping the web server stops uvicorn too.
    return service(["serve", "--port", str(port), "--web", str(DIST)])


if __name__ == "__main__":
    sys.exit(main())
