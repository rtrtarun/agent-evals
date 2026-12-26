"""PL6.T2: the provisioned dashboards load in Grafana with no missing data source.

    docker run -d --name evals-grafana -p 127.0.0.1:3000:3000 \\
      -e GF_SECURITY_ADMIN_PASSWORD=check \\
      -v "$PWD/deploy/grafana/provisioning:/etc/grafana/provisioning:ro" \\
      -v "$PWD/deploy/grafana/dashboards:/var/lib/grafana/dashboards:ro" \\
      grafana/grafana:13.4.1
    python deploy/grafana/check.py http://127.0.0.1:3000 check

Standard library only. Exits 1 and says why if a dashboard is missing, or if a panel or a
query names a data source Grafana does not have.

With --queries project=ci-project (backlog B9), it also runs every ClickHouse panel and
variable query through Grafana (/api/ds/query) with that variable value, and fails on an
error or an empty result. CI runs it against a ClickHouse seeded with
testdata/langfuse-scores.sql.
"""
import base64
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DASHBOARDS = Path(__file__).parent / "dashboards"
CLICKHOUSE = "grafana-clickhouse-datasource"


def get(base, password, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(base + path, data=data)
    token = base64.b64encode(f"admin:{password}".encode()).decode()
    request.add_header("Authorization", f"Basic {token}")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=30) as response:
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


def substitute(sql, values):
    """What Grafana's front end does to ${name:sqlstring} and ${name} before a query."""
    def quoted(match):
        return "'" + values[match[1]].replace("'", "''") + "'"   # as Grafana's sqlstring
    sql = re.sub(r"\$\{(\w+):sqlstring\}", quoted, sql)
    return re.sub(r"\$\{(\w+)\}", lambda m: values[m[1]], sql)


def query_problems(base, password, uids, values):
    """Run every ClickHouse panel and variable query; report errors and empty results."""
    found, ran = [], 0
    for uid in sorted(uids):
        board = get(base, password, f"/api/dashboards/uid/{uid}")["dashboard"]
        items = [(f"{uid} / {p.get('title')}", t) for p in board.get("panels", [])
                 for t in p.get("targets", [])]
        items += [(f"{uid} / variable {v['name']}", v["query"])
                  for v in board.get("templating", {}).get("list", [])
                  if isinstance(v.get("query"), dict)]
        for where, target in items:
            if (target.get("datasource") or {}).get("type") != CLICKHOUSE:
                continue
            ran += 1
            query = {**target, "refId": "A", "rawSql": substitute(target["rawSql"], values),
                     "intervalMs": 3600000, "maxDataPoints": 500}
            try:
                result = get(base, password, "/api/ds/query", {
                    "from": "now-30d", "to": "now", "queries": [query]})["results"]["A"]
            except urllib.error.HTTPError as error:
                found.append(f"{where}: HTTP {error.code} {error.read()[:300]!r}")
                continue
            rows = sum(len((f["data"].get("values") or [[]])[0]) for f in result.get("frames", []))
            if result.get("error") or not rows:
                found.append(f"{where}: {result.get('error') or 'no rows'}")
    return found, ran


def main(argv):
    values = {}
    if "--queries" in argv:
        at = argv.index("--queries")
        values = dict(pair.split("=", 1) for pair in argv[at + 1].split(","))
        argv = argv[:at] + argv[at + 2:]
    base, password = (argv + ["http://127.0.0.1:3000", "admin"][len(argv):])[:2]
    base = base.rstrip("/")
    uids = wait(base, password)
    found = problems(base, password, uids)
    ran = 0
    if values and not found:
        more, ran = query_problems(base, password, uids, values)
        found += more
    for line in found:
        print(f"error: {line}")
    if not found:
        print(f"ok: {len(uids)} dashboards loaded, every data source present"
              + (f"; {ran} ClickHouse queries returned rows" if values else ""))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
