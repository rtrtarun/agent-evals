"""PL6.T2: the provisioned dashboards load in Grafana with no missing data source.

    docker run -d --name evals-grafana -p 127.0.0.1:3000:3000 \\
      -e GF_SECURITY_ADMIN_PASSWORD=check \\
      -v "$PWD/deploy/grafana/provisioning:/etc/grafana/provisioning:ro" \\
      -v "$PWD/deploy/grafana/dashboards:/var/lib/grafana/dashboards:ro" \\
      grafana/grafana:13.4.1
    python deploy/grafana/check.py http://127.0.0.1:3000 check

Standard library only. Exits 1 and says why if a dashboard is missing, or if a panel or a
query names a data source Grafana does not have.
"""
import base64
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DASHBOARDS = Path(__file__).parent / "dashboards"


def get(base, password, path):
    request = urllib.request.Request(base + path)
    token = base64.b64encode(f"admin:{password}".encode()).decode()
    request.add_header("Authorization", f"Basic {token}")
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def wait(base, password, seconds=120):
    """Until Grafana answers and has loaded every dashboard file."""
    wanted = {json.loads(p.read_text(encoding="utf-8"))["uid"] for p in DASHBOARDS.glob("*.json")}
    deadline = time.monotonic() + seconds
    while True:
        try:
            found = {d["uid"] for d in get(base, password, "/api/search?type=dash-db")}
            if wanted <= found:
                return wanted
        except (urllib.error.URLError, ConnectionError, ValueError):
            pass
        if time.monotonic() > deadline:
            raise SystemExit(f"Grafana did not load the dashboards {sorted(wanted)} in time")
        time.sleep(2)


def problems(base, password, uids):
    sources = {d["uid"] for d in get(base, password, "/api/datasources")}
    found = []
    for uid in sorted(uids):
        board = get(base, password, f"/api/dashboards/uid/{uid}")["dashboard"]
        for panel in board.get("panels", []):
            for where in [panel, *panel.get("targets", [])]:
                named = (where.get("datasource") or {}).get("uid")
                if named not in sources:
                    found.append(f"{uid} / {panel.get('title')}: data source {named!r} missing")
        for variable in board.get("templating", {}).get("list", []):
            named = (variable.get("datasource") or {}).get("uid")
            if variable.get("type") == "query" and named not in sources:
                found.append(f"{uid} / variable {variable['name']}: data source {named!r} missing")
    return found


def main(argv):
    base, password = (argv + ["http://127.0.0.1:3000", "admin"][len(argv):])[:2]
    uids = wait(base.rstrip("/"), password)
    found = problems(base.rstrip("/"), password, uids)
    for line in found:
        print(f"error: {line}")
    if not found:
        print(f"ok: {len(uids)} dashboards loaded, every data source present")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
