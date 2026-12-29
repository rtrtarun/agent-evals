"""Seed a database with the sample results and serve the built UI, for the demo recorder.

Playwright starts this as its web server (demo/playwright.config.ts). It evaluates and
compares cases/ into a temporary folder and ingests the result as dataset "cases". Nothing
else goes in, so the demo shows only the committed sample results. Then it serves the API
and web/dist on --port in local mode. Needs EVALS_DATABASE_URL (a throwaway database) and
requirements-service.txt.
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "web" / "dist"


def _python(*args):
    subprocess.run([sys.executable, *map(str, args)], cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8003)
    port = parser.parse_args().port
    if not (DIST / "index.html").is_file():
        sys.exit("web/dist is missing: run npm run build first")
    with tempfile.TemporaryDirectory() as tmp:
        samples = Path(tmp, "samples")
        _python("-m", "evalsuite", "run", "--cases", ROOT / "cases", "--out", samples)
        _python("-m", "evalsuite", "compare", "v1", "v2", "--cases", ROOT / "cases", "--out", samples)
        _python("-m", "evalservice", "ingest", samples, "--cases", ROOT / "cases")
    sys.path.insert(0, str(ROOT))
    from evalservice.__main__ import main as service
    # In this process, so stopping the web server stops uvicorn too.
    return service(["serve", "--port", str(port), "--web", str(DIST), "--auth", "local"])


if __name__ == "__main__":
    sys.exit(main())
