#!/bin/bash
# Checks of a deployed VM stack that the tests cannot make (backlog B13).
# Run on the VM, from deploy/vm, after the first start and after each upgrade:
#   bash smoke.sh               read-only checks over HTTPS and of the containers
#   bash smoke.sh --restore     also test a restore of the newest backup into a scratch
#                               database (the live one is untouched)
# Optional, from the environment:
#   SMOKE_API_KEY=evk_...       a viewer API key: checks /me and /evaluations with it
#   SMOKE_TENANT=acme           verifies that tenant's audit chain
#   SMOKE_LANGFUSE_PROJECT=id   also runs the Langfuse ClickHouse panel queries in Grafana
# It reads vm.env for EVALS_DOMAIN and the Grafana password. It changes no data, and it
# prints no secret. Each line is PASS, FAIL or SKIP; the exit code is the number of FAILs.
# The full list of real-system checks, with the manual ones: real-system-checks.md.
set -uo pipefail
cd "$(dirname "$0")"
[ -f vm.env ] || { echo "run from deploy/vm on the VM: vm.env is missing" >&2; exit 2; }
set -a
# shellcheck disable=SC1091
. ./vm.env
set +a
: "${EVALS_DOMAIN:?vm.env has no EVALS_DOMAIN}"
BASE="https://$EVALS_DOMAIN"
COMPOSE=(docker compose --env-file vm.env)
FAILS=0

pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; FAILS=$((FAILS + 1)); }
skip() { echo "SKIP  $1"; }
check() {   # check NAME COMMAND...: PASS when the command succeeds
	local name="$1"
	shift
	if "$@" >/dev/null 2>&1; then pass "$name"; else fail "$name"; fi
}
status_of() {   # status_of URL [CURL ARGS...]: the HTTP status, or 000
	local url="$1"
	shift
	curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$@" "$url"
}

# 1. Containers
for service in postgres service worker caddy backup offsite prometheus grafana; do
	state="$("${COMPOSE[@]}" ps --format '{{.State}}' "$service" 2>/dev/null | head -1)"
	if [ "$state" = "running" ]; then pass "container $service is running"; else fail "container $service is ${state:-missing}"; fi
done

# 2. TLS, the health route and the edge (M2.7, SR-2)
health="$(curl -fsS --max-time 15 "$BASE/api/v1/health" 2>/dev/null)"
if [ "$health" = '{"status":"ok","auth":"oidc"}' ]; then
	pass "health over HTTPS, sign-in by OIDC"
else
	fail "health over HTTPS (got: ${health:-no answer}; expected status ok and auth oidc)"
fi
issuer="$(echo | openssl s_client -connect "$EVALS_DOMAIN:443" -servername "$EVALS_DOMAIN" 2>/dev/null |
	openssl x509 -noout -issuer 2>/dev/null)"
case "$issuer" in
*"Let's Encrypt"* | *"ZeroSSL"*) pass "certificate from a public CA ($issuer)" ;;
"") fail "no certificate read from $EVALS_DOMAIN:443" ;;
*) fail "certificate not from a public CA ($issuer); a localhost trial uses Caddy's own CA" ;;
esac
code="$(status_of "http://$EVALS_DOMAIN/api/v1/health")"
if [ "$code" = "308" ] || [ "$code" = "301" ]; then pass "plain HTTP redirects to HTTPS ($code)"; else fail "plain HTTP answered $code, not a redirect"; fi
headers="$(curl -sSI --max-time 15 "$BASE/api/v1/health" 2>/dev/null | tr -d '\r')"
if [ -z "$headers" ]; then
	fail "no response headers from $BASE"
else
	if echo "$headers" | grep -qi '^strict-transport-security: max-age=31536000'; then pass "HSTS header"; else fail "no HSTS header"; fi
	if echo "$headers" | grep -qi '^server:'; then fail "a Server header is sent"; else pass "no Server header"; fi
fi
ip="$(getent hosts "$EVALS_DOMAIN" 2>/dev/null | awk '{print $1; exit}')"
if [ -n "$ip" ]; then
	code="$(status_of "https://wrong-host.invalid/api/v1/health" -k --resolve "wrong-host.invalid:443:$ip")"
	if [ "$code" != "200" ]; then pass "another host name gets no answer from the service ($code)"; else fail "the service answered another host name (SR-2)"; fi
else
	fail "$EVALS_DOMAIN does not resolve on the VM"
fi

# 3. Metrics need the scraper token (M4.2)
code="$(status_of "$BASE/metrics")"
if [ "$code" = "401" ]; then pass "/metrics refuses a request without the token"; else fail "/metrics without the token answered $code, not 401"; fi
targets="$("${COMPOSE[@]}" exec -T prometheus wget -qO- 'http://127.0.0.1:9090/api/v1/targets?state=active' 2>/dev/null)"
if echo "$targets" | grep -q '"health":"up"'; then pass "Prometheus scrapes the service"; else fail "Prometheus has no healthy target"; fi

# 4. Reading with an API key (PL2.R2)
if [ -n "${SMOKE_API_KEY:-}" ]; then
	auth=(-H "Authorization: Bearer $SMOKE_API_KEY")
	for route in /api/v1/me /api/v1/evaluations /api/v1/platform/features; do
		code="$(status_of "$BASE$route" "${auth[@]}")"
		if [ "$code" = "200" ]; then pass "GET $route with the API key"; else fail "GET $route with the API key answered $code"; fi
	done
	code="$(status_of "$BASE/api/v1/evaluations")"
	if [ "$code" = "401" ]; then pass "GET /api/v1/evaluations without a key is 401"; else fail "GET /api/v1/evaluations without a key answered $code"; fi
else
	skip "API key checks (set SMOKE_API_KEY to a viewer key)"
fi

# 5. Grafana dashboards, and Langfuse's ClickHouse when connected (M4.2, B9)
if command -v python3 >/dev/null; then
	args=(http://127.0.0.1:"${GRAFANA_PORT:-3000}" "$GRAFANA_ADMIN_PASSWORD")
	[ -n "${SMOKE_LANGFUSE_PROJECT:-}" ] && args+=(--queries "project=$SMOKE_LANGFUSE_PROJECT")
	check "Grafana loads every dashboard${SMOKE_LANGFUSE_PROJECT:+ and the ClickHouse queries return rows}" \
		python3 ../grafana/check.py "${args[@]}"
else
	skip "Grafana dashboards (python3 is not installed)"
fi

# 6. Audit chain (PL3.R4)
if [ -n "${SMOKE_TENANT:-}" ]; then
	check "audit chain of $SMOKE_TENANT verifies" \
		"${COMPOSE[@]}" run --rm tools python -m evalservice audit-verify --tenant "$SMOKE_TENANT"
else
	skip "audit chain (set SMOKE_TENANT)"
fi

# 7. Backups (M2.7)
newest="$("${COMPOSE[@]}" exec -T backup sh -c 'ls -t /backups/evals-*.dump.gpg 2>/dev/null | head -1' 2>/dev/null)"
if [ -n "$newest" ]; then pass "a backup exists ($(basename "$newest"))"; else fail "no backup in the backups volume"; fi
if [ "${1:-}" = "--restore" ]; then
	check "the newest backup restores into a scratch database" \
		"${COMPOSE[@]}" exec -T backup bash /scripts/restore.sh check
else
	skip "restore test (pass --restore)"
fi

echo "$FAILS failed"
exit "$FAILS"
