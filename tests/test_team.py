"""M2 Team: tenant scoping, sign-in and roles, audit, tenants and review, against Postgres.

Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set. Each class works in its own new database.
"""
import json
import re
import unittest
from pathlib import Path

from evalsuite import api
from evalsuite.models import case_files

from .helpers import ROOT
from .test_online import otlp_document
from .test_service import NEEDS_DB, TempDatabase, local_client

try:
    from evalservice import scoped
except ImportError:  # the service packages are optional
    scoped = None

SERVICE = ROOT / "evalservice"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def inline_cases():
    """The sample cases as the HTTP API takes them: each inventory inline, not a file path."""
    cases = []
    for path in case_files(ROOT / "cases"):   # not versions.json (PL16)
        raw = json.loads(path.read_text(encoding="utf-8"))
        if "inventory_ref" in raw:
            ref = path.parent / raw.pop("inventory_ref")
            raw["inventory"] = json.loads(ref.read_text(encoding="utf-8"))
        cases.append(raw)
    return cases


def tenant_tables(conn):
    """Every table with a tenant_id column, and whether row-level security is on."""
    return {r["table_name"]: r["rls"] for r in conn.execute(
        "SELECT c.table_name, k.relrowsecurity AS rls FROM information_schema.columns c "
        "JOIN pg_class k ON k.relname = c.table_name AND k.relkind = 'r' "
        "JOIN pg_namespace n ON n.oid = k.relnamespace AND n.nspname = c.table_schema "
        "WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id'").fetchall()}


@NEEDS_DB
class TenantScoping(unittest.TestCase):
    """M2.1: row-level security, the scoped layer and the first write route (PL1.R1, R2)."""

    @classmethod
    def setUpClass(cls):
        from evalservice import db
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        cls.client = local_client(cls.database.url)
        cls.addClassCleanup(cls.client.close)

    def connect(self):
        from evalservice import db
        return db.connect(self.database.url)

    def test_every_tenant_table_has_row_level_security_and_a_policy(self):
        import psycopg
        with psycopg.connect(self.database.url) as conn:
            conn.row_factory = __import__("psycopg.rows").rows.dict_row
            tables = tenant_tables(conn)
            policies = {r["tablename"] for r in conn.execute(
                "SELECT tablename FROM pg_policies WHERE policyname = 'tenant_isolation'")}
        self.assertGreaterEqual(len(tables), 10)
        self.assertEqual([t for t, on in tables.items() if not on], [])
        self.assertEqual(sorted(set(tables) - policies), [])

    def test_without_a_context_the_service_role_sees_no_row(self):
        with self.connect() as conn:
            self.assertEqual(conn.execute("SELECT * FROM tenants").fetchall(), [])
            self.assertEqual(len(scoped.rows(conn, scoped.cli("local"),
                                             "SELECT * FROM tenants")), 1)

    def test_a_row_for_another_tenant_cannot_be_written(self):
        import psycopg
        with self.connect() as conn, self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with scoped.tx(conn, scoped.cli("local")):
                conn.execute("INSERT INTO datasets VALUES ('other', 'smuggled')")

    def test_post_evaluations_stores_what_the_sdk_grades(self):
        cases = inline_cases()
        first = self.client.post("/api/v1/evaluations", json={"cases": cases})
        self.assertEqual(first.status_code, 201, first.text)
        eid = first.json()["evaluation_id"]
        again = self.client.post("/api/v1/evaluations", json={"cases": cases})
        self.assertEqual((again.status_code, again.json()),
                         (200, {"evaluation_id": eid, "outcome": "exists"}))
        expected = api.evaluate_cases(api.parse_cases(cases))
        with self.connect() as conn:
            stored = scoped.row(conn, scoped.cli("local"), "SELECT report, started_by FROM "
                                "evaluations WHERE evaluation_id = %s", (eid,))
        self.assertEqual(canonical(stored["report"]), canonical(expected))
        self.assertEqual(stored["started_by"], "local")
        cli = api.evaluate(ROOT / "cases")
        self.assertEqual(stored["report"]["summary"], cli["summary"])
        self.assertEqual(canonical(stored["report"]["groups"]), canonical(cli["groups"]))

    def test_pl15_r2_stored_runs_show_cost_and_latency_beside_the_verdict(self):
        from .test_cost import with_cost
        cases = with_cost(inline_cases())
        posted = self.client.post("/api/v1/evaluations", json={"cases": cases})
        self.assertEqual(posted.status_code, 201, posted.text)
        eid = posted.json()["evaluation_id"]
        rows = self.client.get(f"/api/v1/evaluations/{eid}/runs").json()
        plain = api.evaluate_cases(api.parse_cases(inline_cases()))
        verdicts = {(g["case_id"], r["version"], r["run_id"]): r["verdict"]
                    for g in plain["groups"] for r in g["runs"]}
        for row in rows:
            self.assertEqual(row["verdict"], verdicts[row["case_id"], row["version"],
                                                      row["run_id"]], "PL15.T1 in the service")
            self.assertIsNotNone(row["cost_usd"])
            self.assertIsNotNone(row["latency_ms"])
        first = rows[0]
        detail = self.client.get(f"/api/v1/evaluations/{eid}/runs/{first['case_id']}/"
                                 f"{first['version']}/{first['run_id']}").json()
        self.assertEqual((detail["cost_usd"], detail["latency_ms"]),
                         (first["cost_usd"], first["latency_ms"]))

    def test_pl15_b9_cost_and_latency_per_version(self):
        import math
        from .test_cost import with_cost
        cases = with_cost(inline_cases())
        del cases[0]["runs"][0]["cost_usd"]   # one run without a cost
        posted = self.client.post("/api/v1/evaluations", json={"cases": cases})
        self.assertEqual(posted.status_code, 201, posted.text)
        eid = posted.json()["evaluation_id"]
        runs = self.client.get(f"/api/v1/evaluations/{eid}/runs").json()
        found = self.client.get(f"/api/v1/evaluations/{eid}/costs").json()
        self.assertEqual([v["version"] for v in found], sorted({r["version"] for r in runs}))
        self.assertEqual(sum(v["cost_runs"] for v in found), len(runs) - 1)

        def nearest(values, share):   # what percentile_disc returns
            return sorted(values)[max(math.ceil(share * len(values)) - 1, 0)]
        for summary in found:
            mine = [r for r in runs if r["version"] == summary["version"]]
            costs = [r["cost_usd"] for r in mine if r["cost_usd"] is not None]
            latencies = [r["latency_ms"] for r in mine]
            with self.subTest(version=summary["version"]):
                self.assertEqual((summary["runs"], summary["latency_runs"]),
                                 (len(mine), len(mine)))
                self.assertAlmostEqual(summary["cost_usd_total"], sum(costs), places=6)
                self.assertAlmostEqual(summary["cost_usd_mean"], sum(costs) / len(costs),
                                       places=6)
                self.assertEqual((summary["latency_ms_p50"], summary["latency_ms_p95"],
                                  summary["latency_ms_max"]),
                                 (nearest(latencies, 0.5), nearest(latencies, 0.95),
                                  max(latencies)))
        self.assertEqual(self.client.get("/api/v1/evaluations/nope/costs").status_code, 404)
        plain = self.client.post("/api/v1/evaluations",   # one case: its own evaluation
                                 json={"cases": inline_cases()[:1]})
        none = self.client.get(f"/api/v1/evaluations/{plain.json()['evaluation_id']}/costs")
        self.assertTrue(all((v["cost_runs"], v["cost_usd_total"], v["latency_ms_p50"]) ==
                            (0, None, None) for v in none.json()), "nothing recorded")

    def test_bad_cases_are_a_400_and_a_file_reference_is_refused(self):
        bad = self.client.post("/api/v1/evaluations", json={"cases": [{"case_id": "x"}]})
        self.assertEqual((bad.status_code, bad.json()["code"]), (400, "invalid"))
        raw = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
        ref = self.client.post("/api/v1/evaluations", json={"cases": [raw]})
        self.assertEqual(ref.status_code, 400)
        self.assertIn("inventory_ref is not accepted", ref.json()["error"])
        extra = self.client.post("/api/v1/evaluations", json={"cases": [raw], "tenant": "x"})
        self.assertEqual(extra.status_code, 400, "the body cannot name a tenant (PL1.R2)")

    def test_local_mode_serves_loopback_only_and_writes_need_the_csrf_header(self):
        from fastapi.testclient import TestClient
        remote = TestClient(self.client.app, client=("10.1.2.3", 50000), base_url="http://127.0.0.1:8001")
        self.addCleanup(remote.close)
        self.assertEqual(remote.get("/api/v1/evaluations").status_code, 401)
        bare = TestClient(self.client.app, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8001")
        self.addCleanup(bare.close)
        self.assertEqual(bare.get("/api/v1/evaluations").status_code, 200)
        refused = bare.post("/api/v1/evaluations", json={"cases": inline_cases()})
        self.assertEqual((refused.status_code, refused.json()["code"]), (403, "forbidden"))

    def test_a_body_over_the_limit_is_refused_before_it_is_read(self):
        from fastapi.testclient import TestClient
        from evalservice import app as service, config
        limited = service.create_app(self.database.url, migrate_on_start=False,
                                     settings=config.Settings(database_url=self.database.url,
                                                              max_body_bytes=1000))
        client = TestClient(limited, client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8001")
        self.addCleanup(client.close)
        response = client.post("/api/v1/evaluations", content=b"{" + b" " * 5000 + b"}",
                               headers={"Content-Type": "application/json"})
        self.assertEqual((response.status_code, response.json()["code"]), (413, "too_large"))

    def test_only_tenants_py_may_leave_the_tenant_scope(self):
        users = [p.name for p in SERVICE.rglob("*.py")
                 if re.search(r"platform_tx|evals_platform", p.read_text(encoding="utf-8"))]
        self.assertTrue(set(users) <= {"scoped.py", "tenants.py"}, users)


@NEEDS_DB
class UpgradeFromM1(unittest.TestCase):
    def test_the_m2_migrations_keep_every_m1_row(self):
        import psycopg
        from evalservice import db
        database = TempDatabase()
        self.addCleanup(database.drop)
        db.migrate(database.url, until="0002_app_role")
        tables = ("tenants", "datasets", "dataset_versions")
        with psycopg.connect(database.url, autocommit=True) as conn:
            conn.execute("INSERT INTO datasets VALUES ('local', 'cases')")
            conn.execute("INSERT INTO dataset_versions (tenant_id, dataset_id, version_id, "
                         "case_count, splits, members) VALUES ('local', 'cases', 'v', 0, "
                         "'{}', '{}')")
            before = {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables}
        self.assertIn("0003_tenancy", db.migrate(database.url))
        with psycopg.connect(database.url) as conn:
            after = {t: [r[:len(before[t][0])] for r in conn.execute(f"SELECT * FROM {t}")]
                     for t in tables}
        self.assertEqual(after, before)



# -- M2.3 accounts and roles ----------------------------------------------------------------

ISSUER, CLIENT_ID, CLIENT_SECRET = "https://idp.test", "evals", "client-secret-for-tests"
PUBLIC_URL = "https://evals.test"


class MockIdP:
    """An OIDC provider behind httpx.MockTransport: discovery, keys and a token endpoint that
    checks the client secret, the redirect URI and the PKCE verifier like a real one."""

    def __init__(self):
        import base64
        import hashlib
        import time
        from joserfc.jwk import RSAKey
        self._b64, self._sha, self._time = base64, hashlib, time
        self.key = RSAKey.generate_key(2048, parameters={"kid": "k1", "use": "sig"},
                                       private=True)
        self.grants = {}
        self.tamper = {}          # claims to override in the next ID token

    def grant(self, authorize_url, sub, email, name="Test User"):
        """The person signs in at the provider: returns the code it sends back."""
        from urllib.parse import parse_qs, urlparse
        query = {k: v[0] for k, v in parse_qs(urlparse(authorize_url).query).items()}
        code = f"code-{len(self.grants)}"
        self.grants[code] = dict(query, sub=sub, email=email, name=name)
        return code, query["state"]

    def handler(self, request):
        import httpx
        from urllib.parse import parse_qs
        from joserfc import jwt
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={
                "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token", "jwks_uri": f"{ISSUER}/jwks"})
        if request.url.path == "/jwks":
            return httpx.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        if request.url.path == "/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            basic = self._b64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
            grant = self.grants.pop(form.get("code"), None)
            if request.headers.get("authorization") != f"Basic {basic}" or grant is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            challenge = self._b64.urlsafe_b64encode(self._sha.sha256(
                form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if (challenge != grant["code_challenge"] or form["redirect_uri"] != grant["redirect_uri"]
                    or grant["code_challenge_method"] != "S256"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            now = int(self._time.time())
            claims = {"iss": ISSUER, "aud": CLIENT_ID, "sub": grant["sub"], "iat": now,
                      "exp": now + 300, "nonce": grant["nonce"], "email": grant["email"],
                      "name": grant["name"]}
            claims.update(self.tamper)
            token = jwt.encode({"alg": "RS256", "kid": "k1"}, claims, self.key)
            return httpx.Response(200, json={"id_token": token, "token_type": "Bearer"})
        return httpx.Response(404)

    def http(self):
        import httpx
        return httpx.Client(transport=httpx.MockTransport(self.handler))


class FakeGitHub:
    """Enough of GitHub's REST API for draft pull requests, in memory. It checks the App
    JWT against the public key and the installation token on every later call."""

    TOKEN = "ghs_installation_token_for_tests"

    def __init__(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.pem = key.private_bytes(serialization.Encoding.PEM,
                                     serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()).decode()
        self.files = {}           # path on the base branch: text
        self.refs, self.commits, self.pulls, self.calls = {}, [], [], []
        self.pull_states = {}     # number: {"state": ..., "merged": ...} for GET pulls/{n}
        self.refuse = None        # a path suffix to answer 422, to test failures

    def handler(self, request):
        import base64
        import httpx
        from joserfc import jwt
        from joserfc.jwk import RSAKey
        path, method = request.url.path, request.method
        self.calls.append(f"{method} {path}")
        if self.refuse and path.endswith(self.refuse):
            return httpx.Response(422, json={"message": "refused"})
        bearer = request.headers.get("authorization", "").partition(" ")[2]
        if path.startswith("/app/installations/"):
            claims = jwt.decode(bearer, RSAKey.import_key(self.pem)).claims
            assert claims["iss"] == "11" and claims["exp"] - claims["iat"] <= 600, claims
            return httpx.Response(201, json={"token": self.TOKEN})
        if bearer != self.TOKEN:
            return httpx.Response(401, json={"message": "Bad credentials"})
        rest = path.removeprefix("/repos/o/cases/")
        body = json.loads(request.content) if request.content else {}
        if rest == "git/ref/heads/main":
            return httpx.Response(200, json={"object": {"sha": "base-sha"}})
        if rest == "git/refs" and method == "POST":
            self.refs[body["ref"]] = body["sha"]
            return httpx.Response(201, json={"ref": body["ref"]})
        if rest.startswith("contents/"):
            name = rest.removeprefix("contents/")
            inside = sorted(p for p in self.files if p.startswith(name + "/")
                            and "/" not in p[len(name) + 1:])
            if method == "GET" and inside:   # a folder: its files
                return httpx.Response(200, json=[
                    {"type": "file", "name": p.rsplit("/", 1)[-1], "path": p} for p in inside])
            if method == "GET" and name in self.files:
                return httpx.Response(200, json={"sha": "blob-sha", "content": base64.b64encode(
                    self.files[name].encode()).decode()})
            if method == "PUT":
                self.commits.append({**body, "path": name, "text": base64.b64decode(
                    body["content"]).decode()})
                return httpx.Response(201, json={"content": {"path": name}})
        if rest == "pulls" and method == "POST":
            self.pulls.append(body)
            number = len(self.pulls)
            self.pull_states[number] = {"state": "open", "merged": False}
            return httpx.Response(201, json={
                "number": number, "html_url": f"https://github.com/o/cases/pull/{number}"})
        if rest.startswith("pulls/") and method == "GET":
            found = self.pull_states.get(int(rest.removeprefix("pulls/")))
            if found:
                return httpx.Response(200, json=found)
        return httpx.Response(404, json={"message": "Not Found"})


class Team:
    """An OIDC-mode service on a fresh database with tenants acme and globex."""

    def __init__(self, test, github=None):
        import httpx
        import psycopg
        from evalservice import app, config, db
        self.database = TempDatabase()
        test.addClassCleanup(self.database.drop)
        db.migrate(self.database.url)
        self.idp = MockIdP()
        self.github = github or FakeGitHub()
        from cryptography.fernet import Fernet
        self.settings = config.Settings(
            database_url=self.database.url, auth="oidc", oidc_issuer=ISSUER,
            oidc_client_id=CLIENT_ID, oidc_client_secret=CLIENT_SECRET, public_url=PUBLIC_URL,
            secret_key=Fernet.generate_key().decode())
        self.app = app.create_app(self.database.url, migrate_on_start=False,
                                  settings=self.settings, http=httpx.Client(
                                      transport=httpx.MockTransport(self.route)))
        with psycopg.connect(self.database.url, autocommit=True) as conn:
            conn.execute("INSERT INTO tenants (tenant_id, name) VALUES ('acme', 'Acme'), "
                         "('globex', 'Globex')")
        self.test = test

    def route(self, request):
        """GitHub's API to the fake GitHub, anything else to the identity provider."""
        if request.url.host == "api.github.com":
            return self.github.handler(request)
        return self.idp.handler(request)

    def owner(self, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(self.database.url, autocommit=True, row_factory=dict_row) as conn:
            cursor = conn.execute(sql, params)
            return cursor.fetchall() if cursor.description else None

    def client(self):
        from fastapi.testclient import TestClient
        client = TestClient(self.app, base_url=PUBLIC_URL, follow_redirects=False)
        self.test.addClassCleanup(client.close)
        return client

    def sign_in(self, sub, email=None, return_to="/"):
        """A client signed in as sub through the provider; X-CSRF-Token set from /me."""
        client = self.client()
        start = client.get("/api/v1/auth/login", params={"return_to": return_to})
        code, state = self.idp.grant(start.headers["location"], sub, email or f"{sub}@example.com")
        done = client.get("/api/v1/auth/callback", params={"code": code, "state": state})
        assert done.status_code == 302, done.text
        me = client.get("/api/v1/me").json()
        client.headers["X-CSRF-Token"] = me["csrf_token"]
        client.user_id = me["user"]["user_id"]
        return client

    def member(self, sub, tenant, role):
        """A signed-in person with role in tenant, and that tenant chosen."""
        client = self.sign_in(sub)
        self.owner("INSERT INTO memberships (tenant_id, user_id, role) VALUES (%s, %s, %s)",
                   (tenant, client.user_id, role))
        assert client.put("/api/v1/me/tenant", json={"tenant_id": tenant}).status_code == 200
        return client

    def key(self, admin, role, name="ci"):
        made = admin.post("/api/v1/api-keys", json={"name": name, "role": role})
        assert made.status_code == 201, made.text
        client = self.client()
        client.headers["Authorization"] = f"Bearer {made.json()['key']}"
        return client, made.json()


def sample_request(route):
    """A call for any route: ids that do not exist, and a body of the right shape."""
    path = re.sub(r"\{[^}]+\}", "nope", route.path)
    bodies = {"/api/v1/evaluations": {"cases": [{"case_id": "x"}]},
              "/api/v1/members": {"email": "nobody@example.com", "role": "viewer"},
              "/api/v1/api-keys": {"name": "probe", "role": "viewer"},
              "/api/v1/me/tenant": {"tenant_id": "acme"},
              "/api/v1/redaction": {}, "/api/v1/imports": {"tag": "probe"},
              "/api/v1/drafts/{draft_id}": {}, "/api/v1/drafts/{draft_id}/reject": {"reason": "x"},
              "/api/v1/drafts/generate": {"request_type": "read_only"},
              "/api/v1/alert-rules/{rule_id}/mute": {"minutes": 5},
              "/api/v1/evaluations/{eid}/review-queue/mirror": {"queue": "probe"},
              "/api/v1/scim/v2/Users": {"userName": "probe@example.com"},
              "/api/v1/scim/v2/Users/{scim_id}": (
                  {"Operations": [{"op": "replace", "path": "active", "value": True}]}
                  if route.methods == {"PATCH"} else {"userName": "probe@example.com"})}
    return path, bodies.get(route.path)


@NEEDS_DB
class Accounts(unittest.TestCase):
    """M2.3: OIDC sign-in, sessions, API keys, members and the permission table (PL2)."""

    @classmethod
    def setUpClass(cls):
        cls.team = Team(cls)
        cls.admin = cls.team.member("ada", "acme", "admin")

    def test_pl2_r1_sign_in_uses_pkce_and_sets_a_hardened_cookie(self):
        client = self.team.client()
        start = client.get("/api/v1/auth/login", params={"return_to": "/runs"})
        self.assertEqual(start.status_code, 302)
        location = start.headers["location"]
        self.assertTrue(location.startswith(f"{ISSUER}/authorize?"))
        for part in ("code_challenge_method=S256", "code_challenge=", "nonce=", "state=",
                     f"client_id={CLIENT_ID}", "scope=openid+email+profile"):
            self.assertIn(part, location)
        code, state = self.team.idp.grant(location, "bob", "bob@example.com", "Bob")
        done = client.get("/api/v1/auth/callback", params={"code": code, "state": state})
        self.assertEqual((done.status_code, done.headers["location"]), (302, "/runs"))
        cookie = done.headers["set-cookie"]
        self.assertTrue(cookie.startswith("__Host-evals_session="), cookie)
        for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
            self.assertIn(flag.lower(), cookie.lower())
        me = client.get("/api/v1/me").json()
        self.assertEqual((me["via"], me["user"]["email"], me["tenant_id"]),
                         ("session", "bob@example.com", None))
        token = cookie.split(";")[0].split("=", 1)[1]
        stored = self.team.owner("SELECT token_sha256 FROM sessions")
        self.assertNotIn(token, [s["token_sha256"] for s in stored], "only the hash is kept")
        columns = {r["column_name"] for r in self.team.owner(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'")}
        self.assertFalse([c for c in columns if "pass" in c], "no passwords (PL2.R1)")

    def test_a_sign_in_is_used_once_and_bad_tokens_are_refused(self):
        client = self.team.client()
        start = client.get("/api/v1/auth/login")
        code, state = self.team.idp.grant(start.headers["location"], "carol", "c@example.com")
        self.assertEqual(client.get("/api/v1/auth/callback",
                                    params={"code": code, "state": state}).status_code, 302)
        again = client.get("/api/v1/auth/callback", params={"code": code, "state": state})
        self.assertEqual(again.headers["location"], "/signin?error=state")
        for tamper in ({"nonce": "other"}, {"aud": "another-client"}, {"iss": "https://evil"},
                       {"exp": 1}):
            with self.subTest(tamper=tamper):
                self.team.idp.tamper = tamper
                self.addCleanup(setattr, self.team.idp, "tamper", {})
                fresh = self.team.client()
                start = fresh.get("/api/v1/auth/login")
                code, state = self.team.idp.grant(start.headers["location"], "eve", "e@x.com")
                refused = fresh.get("/api/v1/auth/callback", params={"code": code, "state": state})
                self.assertEqual(refused.headers["location"], "/signin?error=token")
                self.assertNotIn("set-cookie", refused.headers)
                self.team.idp.tamper = {}

    def test_return_to_never_leaves_the_site(self):
        for target in ("//evil.example/x", "https://evil.example", "/\\evil.example"):
            with self.subTest(target=target):
                client = self.team.client()
                start = client.get("/api/v1/auth/login", params={"return_to": target})
                code, state = self.team.idp.grant(start.headers["location"], "dan", "d@x.com")
                done = client.get("/api/v1/auth/callback", params={"code": code, "state": state})
                self.assertEqual(done.headers["location"], "/")

    def test_sessions_expire_after_8_idle_hours_and_end_on_sign_out(self):
        client = self.team.sign_in("frank")
        self.assertEqual(client.get("/api/v1/me").status_code, 200)
        self.team.owner("UPDATE sessions SET last_seen = now() - interval '9 hours' "
                        "WHERE user_id = %s", (client.user_id,))
        self.assertEqual(client.get("/api/v1/me").status_code, 401)
        other = self.team.sign_in("frank")
        self.assertEqual(other.post("/api/v1/auth/logout").status_code, 204)
        self.assertEqual(other.get("/api/v1/me").status_code, 401)
        self.assertEqual(self.team.owner("SELECT count(*) AS n FROM sessions WHERE user_id = %s",
                                         (client.user_id,))[0]["n"], 0)

    def test_writes_with_a_cookie_need_the_csrf_header(self):
        client = self.team.member("gina", "acme", "admin")
        token = client.headers.pop("X-CSRF-Token")
        refused = client.post("/api/v1/api-keys", json={"name": "x", "role": "viewer"})
        self.assertEqual((refused.status_code, refused.json()["code"]), (403, "forbidden"))
        client.headers["X-CSRF-Token"] = token
        self.assertEqual(client.post("/api/v1/api-keys",
                                     json={"name": "x", "role": "viewer"}).status_code, 201)

    def test_a_person_in_two_tenants_picks_one_and_sees_only_it(self):
        client = self.team.sign_in("hana")
        for tenant, role in (("acme", "viewer"), ("globex", "author")):
            self.team.owner("INSERT INTO memberships VALUES (%s, %s, %s)",
                            (tenant, client.user_id, role))
        self.assertEqual(self.team.sign_in("hana").get("/api/v1/evaluations").json()["error"],
                         "choose a tenant first")
        me = client.put("/api/v1/me/tenant", json={"tenant_id": "globex"}).json()
        self.assertEqual((me["tenant_id"], me["role"]), ("globex", "author"))
        self.assertEqual([t["tenant_id"] for t in me["tenants"]], ["acme", "globex"])
        self.assertIn("evaluation.start", me["actions"])
        self.assertEqual(client.put("/api/v1/me/tenant", json={"tenant_id": "local"}).status_code,
                         404)

    def test_pl2_t1_every_route_by_every_role(self):
        """Each route, called by each role through a session and through an API key, is
        refused with 403 exactly when the permission table says so."""
        from evalservice.auth import permissions
        callers = {}
        for role in permissions.ROLES:
            callers[(role, "session")] = self.team.member(f"t1-{role}", "acme", role)
            callers[(role, "key")] = self.team.key(self.admin, role, f"t1-{role}")[0]
        routes = [r for r in self.team.app.routes if getattr(r, "openapi_extra", None)
                  and r.openapi_extra["x-action"] in permissions.ACTIONS]
        self.assertGreaterEqual(len(routes), 19)
        for route in routes:
            wanted = route.openapi_extra["x-action"]
            path, body = sample_request(route)
            for method in route.methods:
                for (role, via), client in callers.items():
                    with self.subTest(route=f"{method} {route.path}", role=role, via=via):
                        status = client.request(method, path, json=body).status_code
                        if permissions.allows(role, wanted):
                            self.assertNotIn(status, (401, 403))
                        else:
                            self.assertEqual(status, 403)

    def test_pl2_r2_keys_are_shown_once_stored_hashed_and_expire(self):
        client, made = self.team.key(self.admin, "viewer", "shown-once")
        self.assertRegex(made["key"], r"^evk_[0-9a-f]{12}_[A-Za-z0-9_-]{43}$")
        self.assertEqual(client.get("/api/v1/evaluations").status_code, 200)
        listed = {k["key_id"]: k for k in self.admin.get("/api/v1/api-keys").json()}
        self.assertNotIn("key", listed[made["key_id"]])
        stored = self.team.owner("SELECT key_sha256 FROM api_keys WHERE key_id = %s",
                                 (made["key_id"],))[0]["key_sha256"]
        self.assertNotIn(made["key"], stored)
        self.team.owner("UPDATE api_keys SET expires_at = now() - interval '1 second' "
                        "WHERE key_id = %s", (made["key_id"],))
        self.assertEqual(client.get("/api/v1/evaluations").status_code, 401)
        wrong = self.team.client()
        wrong.headers["Authorization"] = "Bearer " + made["key"][:-1] + "x"
        self.assertEqual(wrong.get("/api/v1/evaluations").status_code, 401)

    def test_sr4_a_refused_request_is_logged_without_its_secret(self):
        client, made = self.team.key(self.admin, "viewer", "logged")
        self.admin.delete(f"/api/v1/api-keys/{made['key_id']}")
        with self.assertLogs("evalservice.security", "WARNING") as logged:
            self.assertEqual(client.get("/api/v1/evaluations").status_code, 401)
            self.assertEqual(self.team.client().get("/api/v1/me").status_code, 401)
            viewer = self.team.member("sr4-viewer", "acme", "viewer")
            self.assertEqual(viewer.get("/api/v1/audit").status_code, 403)
        lines = [json.loads(r.getMessage()) for r in logged.records]
        self.assertEqual([(l["status"], l["credential"]) for l in lines],
                         [(401, f"key:{made['key_id']}"), (401, "none"), (403, "session cookie")])
        self.assertEqual(lines[2]["path"], "/api/v1/audit")
        # The secret is everything after "evk_<key_id>_"; it can itself contain "_".
        secret = made["key"].removeprefix(f"evk_{made['key_id']}_")
        self.assertEqual(len(secret), 43)
        self.assertNotIn(secret, "".join(logged.output))

    def test_pl2_t2_a_revoked_key_stops_on_the_next_request(self):
        client, made = self.team.key(self.admin, "author", "revoked")
        self.assertEqual(client.get("/api/v1/evaluations").status_code, 200)
        self.assertEqual(self.admin.delete(f"/api/v1/api-keys/{made['key_id']}").status_code, 204)
        self.assertEqual(client.get("/api/v1/evaluations").status_code, 401)
        self.assertEqual(self.admin.delete(f"/api/v1/api-keys/{made['key_id']}").status_code, 404)

    def test_a_key_has_one_tenant_and_no_service_powers(self):
        client, _ = self.team.key(self.admin, "admin", "tenant-bound")
        self.assertEqual(client.put("/api/v1/me/tenant", json={"tenant_id": "globex"}).status_code,
                         400)
        me = client.get("/api/v1/me").json()
        self.assertEqual((me["tenant_id"], me["service_admin"], me["user"]), ("acme", False, None))

    def test_pl2_t3_no_route_can_change_a_stored_result(self):
        results = ("evaluations", "manifests", "run_results", "check_results", "judge_results",
                   "comparisons")
        grants = self.team.owner(
            "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
            "WHERE grantee = 'evals_app' AND privilege_type IN ('UPDATE', 'DELETE', 'TRUNCATE') "
            "AND table_name = ANY(%s)", (list(results),))
        self.assertEqual(grants, [])
        writes = re.compile(r"(UPDATE|DELETE FROM|TRUNCATE)\s+(" + "|".join(results) + r")\b")
        for path in SERVICE.rglob("*.py"):
            # tenants.py deletes a whole tenant (PL1.R6, as evals_platform); retention.py is the
            # D6 command, whose role may delete only expired rows. Neither is reachable by a
            # route that edits a result.
            if path.name not in ("tenants.py", "retention.py"):
                self.assertIsNone(writes.search(path.read_text(encoding="utf-8")), path.name)
        importers = [p.name for p in SERVICE.rglob("*.py")
                     if re.search(r"\bretention\b", p.read_text(encoding="utf-8").split('"""', 2)[-1])
                     and re.search(r"import .*\bretention\b", p.read_text(encoding="utf-8"))]
        self.assertEqual(importers, ["__main__.py"], "retention is a command, not a route")

    def test_b10_members_show_when_they_were_last_seen(self):
        seen = self.team.member("seen", "acme", "viewer")
        def last_seen():
            return {m["user_id"]: m["last_seen_at"] for m in
                    self.admin.get("/api/v1/members").json()}[seen.user_id]
        self.assertIsNotNone(last_seen(), "the tenant switch counts")
        self.team.owner("UPDATE memberships SET last_seen_at = NULL WHERE user_id = %s",
                        (seen.user_id,))
        seen.get("/api/v1/me")
        self.assertIsNone(last_seen(), "written at most once a minute")
        self.team.owner("UPDATE sessions SET last_seen = now() - interval '2 minutes' "
                        "WHERE user_id = %s", (seen.user_id,))
        seen.get("/api/v1/me")
        first = last_seen()
        self.assertIsNotNone(first)
        self.team.owner("SELECT evals_member_seen(%s, 'acme', now() - interval '1 day')",
                        (seen.user_id,))
        self.assertEqual(last_seen(), first, "never moves back")
        columns = {r["column_name"] for r in self.team.owner(
            "SELECT column_name FROM information_schema.column_privileges WHERE grantee = "
            "'evals_app' AND table_name = 'memberships' AND privilege_type = 'UPDATE'")}
        self.assertEqual(columns, {"role"}, "a person cannot write their own membership")

    def test_members_are_added_by_email_and_one_admin_always_stays(self):
        newcomer = self.team.sign_in("ivan", "ivan@example.com")
        self.assertEqual(self.admin.post("/api/v1/members", json={
            "email": "nobody@example.com", "role": "viewer"}).status_code, 404)
        added = self.admin.post("/api/v1/members", json={"email": "IVAN@example.com",
                                                         "role": "viewer"})
        self.assertEqual((added.status_code, added.json()["role"]), (201, "viewer"))
        self.assertEqual(newcomer.put("/api/v1/me/tenant",
                                      json={"tenant_id": "acme"}).status_code, 200)
        self.assertEqual(newcomer.post("/api/v1/evaluations", json={
            "cases": inline_cases()}).status_code, 403)
        promoted = self.admin.post("/api/v1/members", json={"email": "ivan@example.com",
                                                            "role": "author"})
        self.assertEqual((promoted.status_code, promoted.json()["role"]), (200, "author"))
        self.assertEqual(self.admin.delete(f"/api/v1/members/{newcomer.user_id}").status_code, 204)
        self.assertEqual(newcomer.get("/api/v1/evaluations").status_code, 403,
                         "removal applies on the next request")
        lone = self.team.member("lone", "globex", "admin")
        demote = lone.post("/api/v1/members", json={"email": "lone@example.com", "role": "viewer"})
        self.assertEqual((demote.status_code, demote.json()["code"]), (409, "conflict"))
        self.assertEqual(lone.delete(f"/api/v1/members/{lone.user_id}").status_code, 409)

    def test_sign_in_routes_are_off_in_local_mode(self):
        client = local_client(self.team.database.url)
        self.addCleanup(client.close)
        self.assertEqual(client.get("/api/v1/auth/login").status_code, 404)
        me = client.get("/api/v1/me").json()
        self.assertEqual((me["via"], me["tenant_id"], me["role"]), ("local", "local", "admin"))



# -- M2.4 audit log -------------------------------------------------------------------------

def one_case():
    return [c for c in inline_cases() if c["case_id"] == "savings"]


def savings_item():
    """The borderline savings run of the evaluation of one_case(), which must be stored.
    Its id is the content hash, so the same in every tenant; nothing is posted here."""
    from evalservice import ingest
    eid = ingest.evaluation_id(ingest.from_cases(one_case())["manifest"])
    return {"evaluation_id": eid, "case_id": "savings", "version": "examples",
            "run_id": "no-next-step"}


@NEEDS_DB
class AuditLog(unittest.TestCase):
    """M2.4: every write is in a per-tenant hash chain that detects changes (PL3)."""

    @classmethod
    def setUpClass(cls):
        cls.team = Team(cls)
        cls.admin = cls.team.member("audit-admin", "acme", "admin")

    def count(self, tenant="acme"):
        return self.team.owner("SELECT count(*) AS n FROM audit_events WHERE tenant_id = %s",
                               (tenant,))[0]["n"]

    def write_calls(self):
        """A valid call for every write route, in an order that works, and the tenant whose
        chain it writes to."""
        pem = self.team.github.pem    # the fake GitHub checks the App's signature
        newcomer = self.team.sign_in("audit-newcomer", "newcomer@example.com")
        root = self.team.sign_in("audit-root", "audit-root@example.com")
        self.team.owner("UPDATE users SET service_admin = true WHERE user_id = %s",
                        (root.user_id,))
        key = {}
        from .test_trace_import import seed_drafts
        drafts = [d["draft_id"] for d in seed_drafts(self.team.database.url, "acme")]
        fill = {"request_type": "read_only", "expectations": {}, "labels": {"trace": "good"},
                "confirm": ["inventory"]}

        def merged_then_sync():
            self.team.github.pull_states[len(self.team.github.pulls)] = {
                "state": "closed", "merged": True}
            return admin.post(f"/api/v1/drafts/{drafts[0]}/sync")

        def make_key():
            response = self.admin.post("/api/v1/api-keys", json={"name": "a", "role": "viewer"})
            key["id"] = response.json()["key_id"]
            return response

        def start():
            response = admin.post("/api/v1/evaluations", json={"cases": one_case()})
            key["eid"] = response.json()["evaluation_id"]
            return response

        def judge():
            response = admin.post(f"/api/v1/evaluations/{key['eid']}/judge")
            key["job"] = response.json()["jobs"][0]
            return response
        admin = self.admin

        def scim_create():
            made = admin.post("/api/v1/scim/v2/Users", json={
                "userName": "scim-audit@example.com", "roles": [{"value": "author"}]})
            key["scim"] = made.json().get("id")
            return made

        def make_rule():
            made = admin.post("/api/v1/alert-rules", json={
                "name": "Audited", "metric": "regression", "channel": "email",
                "target": "ops@example.com"})
            key["rule"] = made.json().get("rule_id")
            return made
        return [
            ("POST", "/api/v1/evaluations", "acme", start),
            ("POST", "/api/v1/members", "acme", lambda: admin.post(
                "/api/v1/members", json={"email": "newcomer@example.com", "role": "viewer"})),
            ("DELETE", "/api/v1/members/{user_id}", "acme",
             lambda: admin.delete(f"/api/v1/members/{newcomer.user_id}")),
            ("POST", "/api/v1/scim/v2/Users", "acme", scim_create),
            ("PUT", "/api/v1/scim/v2/Users/{scim_id}", "acme", lambda: admin.put(
                f"/api/v1/scim/v2/Users/{key['scim']}", json={
                    "userName": "scim-audit@example.com", "displayName": "Audited"})),
            ("PATCH", "/api/v1/scim/v2/Users/{scim_id}", "acme", lambda: admin.patch(
                f"/api/v1/scim/v2/Users/{key['scim']}", json={
                    "Operations": [{"op": "replace", "path": "active", "value": False}]})),
            ("DELETE", "/api/v1/scim/v2/Users/{scim_id}", "acme",
             lambda: admin.delete(f"/api/v1/scim/v2/Users/{key['scim']}")),
            ("POST", "/api/v1/api-keys", "acme", make_key),
            ("DELETE", "/api/v1/api-keys/{key_id}", "acme",
             lambda: admin.delete(f"/api/v1/api-keys/{key['id']}")),
            ("PUT", "/api/v1/integrations/langfuse", "acme", lambda: admin.put(
                "/api/v1/integrations/langfuse",
                json={"host": "https://lf.test", "public_key": "pk", "secret_key": "sk"})),
            ("PUT", "/api/v1/integrations/github", "acme", lambda: admin.put(
                "/api/v1/integrations/github",
                json={"app_id": "11", "installation_id": "22", "repository": "o/cases",
                      "private_key": pem})),
            ("PUT", "/api/v1/integrations/model", "acme", lambda: admin.put(
                "/api/v1/integrations/model",
                json={"provider": "anthropic", "api_key": "sk-probe-" + "x" * 20})),
            ("POST", "/api/v1/drafts/generate", "acme", lambda: admin.post(
                "/api/v1/drafts/generate", json={"request_type": "read_only"})),
            ("PUT", "/api/v1/drafts/{draft_id}", "acme",
             lambda: admin.put(f"/api/v1/drafts/{drafts[0]}", json=fill)),
            ("POST", "/api/v1/drafts/{draft_id}/approve", "acme",
             lambda: admin.post(f"/api/v1/drafts/{drafts[0]}/approve")),
            ("POST", "/api/v1/drafts/{draft_id}/sync", "acme", merged_then_sync),
            ("POST", "/api/v1/drafts/{draft_id}/reject", "acme", lambda: admin.post(
                f"/api/v1/drafts/{drafts[1]}/reject", json={"reason": "not a real request"})),
            ("DELETE", "/api/v1/integrations/{name}", "acme",
             lambda: admin.delete("/api/v1/integrations/github")),
            ("POST", "/api/v1/reviews", "acme", lambda: admin.post("/api/v1/reviews", json={
                **savings_item(), "decision": "agree", "note": "fine as it is"})),
            ("PUT", "/api/v1/redaction", "acme", lambda: admin.put(
                "/api/v1/redaction", json={"allow_terms": ["acme-prod"]})),
            ("POST", "/api/v1/imports", "acme", lambda: admin.post(
                "/api/v1/imports", json={"tag": "eval"})),
            ("POST", "/api/v1/evaluations/{eid}/judge", "acme", judge),
            ("POST", "/api/v1/evaluations/{eid}/export", "acme",
             lambda: admin.post(f"/api/v1/evaluations/{key['eid']}/export")),
            ("POST", "/api/v1/evaluations/{eid}/review-queue/mirror", "acme",
             lambda: admin.post(f"/api/v1/evaluations/{key['eid']}/review-queue/mirror",
                                json={"queue": "evals-review"})),
            ("POST", "/api/v1/judge/criteria", "acme", lambda: admin.post(
                "/api/v1/judge/criteria", json={"name": "Audited", "steps": ["Check facts."]})),
            ("POST", "/api/v1/judge/alignments", "acme", lambda: admin.post(
                "/api/v1/judge/alignments",
                json={"evaluation_id": key["eid"], "criteria_versions": ["1"]})),
            ("POST", "/api/v1/alert-rules", "acme", make_rule),
            ("POST", "/api/v1/alert-rules/{rule_id}/mute", "acme", lambda: admin.post(
                f"/api/v1/alert-rules/{key['rule']}/mute", json={"minutes": 5})),
            ("DELETE", "/api/v1/alert-rules/{rule_id}", "acme",
             lambda: admin.delete(f"/api/v1/alert-rules/{key['rule']}")),
            ("PUT", "/api/v1/online/settings", "acme", lambda: admin.put(
                "/api/v1/online/settings", json={"enabled": True, "tag": "prod"})),
            ("POST", "/api/v1/online/traces", "acme", lambda: admin.post(
                "/api/v1/online/traces", json=otlp_document(["audited-1"], ["prod"]))),
            ("POST", "/api/v1/jobs/{job_id}/discard", "acme",
             lambda: admin.post(f"/api/v1/jobs/{key['job']}/discard")),
            ("POST", "/api/v1/jobs/{job_id}/retry", "acme",
             lambda: admin.post(f"/api/v1/jobs/{key['job']}/retry")),
            ("POST", "/api/v1/tenants", "audited", lambda: root.post(
                "/api/v1/tenants", json={"tenant_id": "audited", "name": "Audited",
                                         "admin_email": "audit-root@example.com"})),
            ("PUT", "/api/v1/tenants/{tenant_id}/limits", "audited", lambda: root.put(
                "/api/v1/tenants/audited/limits", json={"evaluations_per_hour": 10})),
            ("DELETE", "/api/v1/tenants/{tenant_id}", "audited", lambda: root.delete(
                "/api/v1/tenants/audited", params={"confirm": "audited"})),
        ]

    def test_pl3_t1_each_write_route_adds_exactly_one_row(self):
        from evalservice.auth import permissions
        calls = self.write_calls()
        writes = {(m, r.path) for r in self.team.app.routes
                  if getattr(r, "openapi_extra", None)
                  and r.openapi_extra["x-action"] not in (permissions.PUBLIC,
                                                          permissions.SIGNED_IN, "audit.read")
                  for m in r.methods if m != "GET"}
        self.assertEqual(writes, {(m, p) for m, p, _, _ in calls},
                         "a new write route needs a call here, and an audit row")
        for method, path, tenant, call in calls:
            with self.subTest(route=f"{method} {path}"):
                before = self.count(tenant)
                response = call()
                self.assertLess(response.status_code, 300, response.text)
                self.assertEqual(self.count(tenant), before + 1)
        actions = [e["action"] for e in self.admin.get("/api/v1/audit").json()][:20]
        self.assertEqual(actions, ["job.retry", "job.discard", "online.receive",
                                   "online.settings", "alert.rule_delete", "alert.mute",
                                   "alert.rule_create", "judge.align", "judge.criteria",
                                   "review.mirror", "export.queue", "judge.queue",
                                   "import.queue", "redaction.set", "review.record",
                                   "integration.remove", "draft.reject", "draft.merge",
                                   "draft.approve", "draft.edit"])
        audited = [r["action"] for r in self.team.owner(
            "SELECT action FROM audit_events WHERE tenant_id = 'audited' ORDER BY seq")]
        self.assertEqual(audited, ["tenant.create", "tenant.limits", "tenant.delete"])

    def test_a_refused_write_adds_no_row(self):
        before = self.count()
        self.assertEqual(self.admin.delete("/api/v1/api-keys/000000000000").status_code, 404)
        self.assertEqual(self.admin.post("/api/v1/evaluations",
                                         json={"cases": [{"case_id": "x"}]}).status_code, 400)
        self.assertEqual(self.count(), before)

    def test_rows_record_who_what_and_a_masked_input_hash(self):
        from evalservice import audit
        self.admin.post("/api/v1/api-keys", json={"name": "rows", "role": "author"})
        [event] = self.admin.get("/api/v1/audit", params={"action": "api_key.create",
                                                          "limit": 1}).json()
        self.assertEqual(event["actor"], f"user:{self.admin.user_id}")
        self.assertTrue(event["target"].startswith("key:"))
        self.assertEqual(event["input_hash"],
                         audit.input_hash({"name": "rows", "role": "author",
                                           "expires_in_days": None}))
        self.assertEqual(audit.input_hash({"secret_key": "a"}), audit.input_hash({"secret_key": "b"}))

    def test_pl3_t2_a_changed_row_breaks_the_chain_at_that_row(self):
        for _ in range(4):
            self.admin.post("/api/v1/api-keys", json={"name": "chain", "role": "viewer"})
        verify = lambda: self.admin.post("/api/v1/audit/verify").json()  # noqa: E731
        self.assertTrue(verify()["valid"])
        self.team.owner("UPDATE audit_events SET target = 'key:forged' "
                        "WHERE tenant_id = 'acme' AND seq = 3")
        broken = verify()
        self.assertEqual((broken["valid"], broken["broken"]["seq"]), (False, 3))
        self.assertIn("changed", broken["broken"]["reason"])

    def test_removed_rows_are_detected_in_the_middle_and_at_the_end(self):
        from evalservice import audit, db
        ctx = scoped.TenantContext("globex", "admin", "cli")
        with db.connect(self.team.database.url) as conn:
            for n in range(6):
                with scoped.tx(conn, ctx):
                    audit.record(conn, ctx, "test.write", f"thing:{n}")
        self.team.owner("DELETE FROM audit_events WHERE tenant_id = 'globex' AND seq = 6")
        with db.connect(self.team.database.url) as conn:
            end = audit.verify(conn, ctx)
        self.assertEqual((end["valid"], end["broken"]["seq"]), (False, 6))
        self.team.owner("DELETE FROM audit_events WHERE tenant_id = 'globex' AND seq = 3")
        with db.connect(self.team.database.url) as conn:
            middle = audit.verify(conn, ctx)
        self.assertEqual((middle["valid"], middle["broken"]["seq"]), (False, 4))
        self.assertIn("missing", middle["broken"]["reason"])

    def test_pl3_t3_viewers_and_authors_cannot_read_the_audit_log(self):
        for role in ("viewer", "author"):
            client = self.team.member(f"audit-{role}", "acme", role)
            self.assertEqual(client.get("/api/v1/audit").status_code, 403)
            self.assertEqual(client.post("/api/v1/audit/verify").status_code, 403)
        maintainer = self.team.member("audit-maintainer", "acme", "maintainer")
        self.assertEqual(maintainer.get("/api/v1/audit").status_code, 200)

    def test_pl3_r3_the_service_cannot_change_or_delete_audit_rows(self):
        import psycopg
        from evalservice import db
        self.admin.post("/api/v1/api-keys", json={"name": "r3", "role": "viewer"})
        ctx = scoped.TenantContext("acme", "admin", "cli")
        for sql in ("UPDATE audit_events SET target = 'x'", "DELETE FROM audit_events"):
            with self.subTest(sql=sql), db.connect(self.team.database.url) as conn, \
                    self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with scoped.tx(conn, ctx):
                    conn.execute(sql)

    def test_50_parallel_writers_leave_a_valid_chain(self):
        from concurrent.futures import ThreadPoolExecutor
        from evalservice import audit, db
        self.team.owner("INSERT INTO tenants VALUES ('busy', 'Busy') ON CONFLICT DO NOTHING")
        ctx = scoped.TenantContext("busy", "admin", "cli")

        def write(n):
            with db.connect(self.team.database.url) as conn, scoped.tx(conn, ctx):
                audit.record(conn, ctx, "test.parallel", f"thing:{n}")
        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(write, range(50)))
        with db.connect(self.team.database.url) as conn:
            result = audit.verify(conn, ctx)
        self.assertEqual((result["valid"], result["checked"], result["head_seq"]), (True, 50, 50))

    def test_d6_retention_deletes_only_rows_past_their_limit(self):
        from evalservice import db, retention
        made = self.admin.post("/api/v1/evaluations", json={"cases": one_case()})
        eid = made.json()["evaluation_id"]
        with db.connect(self.team.database.url) as conn:
            self.assertEqual(sum(retention.run(conn, dry_run=True).values()), 0)
            self.assertEqual(sum(retention.run(conn).values()), 0)
        self.team.owner("UPDATE evaluations SET ingested_at = now() - interval '400 days' "
                        "WHERE evaluation_id = %s", (eid,))
        with db.connect(self.team.database.url) as conn:
            deleted = retention.run(conn)
        self.assertEqual(deleted["evaluations"], 1)
        self.assertGreater(deleted["run_results"], 0)
        self.assertEqual(deleted["audit_events"], 0, "audit rows are kept for 7 years")
        self.assertEqual(self.admin.get(f"/api/v1/evaluations/{eid}").status_code, 404)

    def test_sr5_retention_sweeps_dead_sessions_and_sign_in_attempts(self):
        from evalservice import db, retention
        user = self.admin.user_id
        self.team.owner(
            "INSERT INTO sessions (token_sha256, user_id, csrf_token, created_at, last_seen) "
            "VALUES ('sr5-old', %s, 'c', now() - interval '8 days', now()), "
            "('sr5-idle', %s, 'c', now() - interval '1 day', now() - interval '9 hours'), "
            "('sr5-live', %s, 'c', now() - interval '1 day', now())", (user, user, user))
        self.team.owner(
            "INSERT INTO oidc_logins (state_sha256, code_verifier, nonce, return_to, created_at) "
            "VALUES ('sr5-stale', 'v', 'n', '/', now() - interval '11 minutes'), "
            "('sr5-fresh', 'v', 'n', '/', now())")
        with db.connect(self.team.database.url) as conn:
            swept = retention.run(conn)
        left = {r["token_sha256"] for r in self.team.owner(
            "SELECT token_sha256 FROM sessions WHERE token_sha256 LIKE 'sr5-%%'")}
        logins = {r["state_sha256"] for r in self.team.owner(
            "SELECT state_sha256 FROM oidc_logins WHERE state_sha256 LIKE 'sr5-%%'")}
        self.assertEqual((left, logins), ({"sr5-live"}, {"sr5-fresh"}))
        self.assertGreaterEqual(swept["sessions"], 2)
        self.assertEqual(self.admin.get("/api/v1/me").status_code, 200, "live sessions stay")

    def test_a_chain_trimmed_by_retention_still_verifies(self):
        from evalservice import audit, db
        self.team.owner("INSERT INTO tenants VALUES ('old', 'Old') ON CONFLICT DO NOTHING")
        ctx = scoped.TenantContext("old", "admin", "cli")
        with db.connect(self.team.database.url) as conn:
            for n in range(5):
                with scoped.tx(conn, ctx):
                    audit.record(conn, ctx, "test.old", f"thing:{n}")
        self.team.owner("DELETE FROM audit_events WHERE tenant_id = 'old' AND seq <= 2")
        with db.connect(self.team.database.url) as conn:
            result = audit.verify(conn, ctx)
        self.assertEqual((result["valid"], result["first_seq"], result["checked"]), (True, 3, 3))



# -- M2.2 tenants ---------------------------------------------------------------------------

def tar_files(data):
    import io
    import tarfile
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read().decode("utf-8") for m in tar.getmembers()}


@NEEDS_DB
class Tenants(unittest.TestCase):
    """M2.2: tenant admin, export, delete, encrypted secrets and limits (PL1)."""

    @classmethod
    def setUpClass(cls):
        cls.team = Team(cls)
        cls.root = cls.team.sign_in("root", "root@example.com")
        cls.team.owner("UPDATE users SET service_admin = true WHERE user_id = %s",
                       (cls.root.user_id,))
        cls.acme = cls.team.member("acme-admin", "acme", "admin")
        cls.globex = cls.team.member("globex-admin", "globex", "admin")

    def test_a_service_admin_creates_and_lists_tenants(self):
        future = self.team.sign_in("founder", "founder@example.com")
        refused = self.acme.post("/api/v1/tenants", json={
            "tenant_id": "initech", "name": "Initech", "admin_email": "founder@example.com"})
        self.assertEqual(refused.status_code, 403)
        key, _ = self.team.key(self.acme, "admin", "no-service-powers")
        self.assertEqual(key.get("/api/v1/tenants").status_code, 403)
        missing = self.root.post("/api/v1/tenants", json={
            "tenant_id": "initech", "name": "Initech", "admin_email": "nobody@example.com"})
        self.assertEqual(missing.status_code, 404)
        made = self.root.post("/api/v1/tenants", json={
            "tenant_id": "initech", "name": "Initech", "admin_email": "founder@example.com"})
        self.assertEqual(made.status_code, 201, made.text)
        again = self.root.post("/api/v1/tenants", json={
            "tenant_id": "initech", "name": "Again", "admin_email": "founder@example.com"})
        self.assertEqual(again.status_code, 409)
        listed = {t["tenant_id"]: t for t in self.root.get("/api/v1/tenants").json()}
        self.assertEqual(listed["initech"]["members"], 1)
        me = future.put("/api/v1/me/tenant", json={"tenant_id": "initech"}).json()
        self.assertEqual(me["role"], "admin")
        [event] = future.get("/api/v1/audit").json()
        self.assertEqual((event["action"], event["actor"]),
                         ("tenant.create", f"user:{self.root.user_id}"))

    def test_pl1_t1_no_route_shows_another_tenants_rows(self):
        """Tenant 'theirs' has an evaluation, dataset, key, member and integration that exist
        nowhere else (ids are content hashes, so its case is unique to it). The admin of
        tenant 'ours' calls every route with those ids: 404 each time, and none appears in
        any list."""
        self.team.owner("INSERT INTO tenants VALUES ('ours', 'Ours'), ('theirs', 'Theirs')")
        ours = self.team.member("t1-ours", "ours", "admin")
        theirs = self.team.member("t1-theirs", "theirs", "admin")
        unique = dict(one_case()[0], case_id="theirs_only")
        made = theirs.post("/api/v1/evaluations", json={"cases": [unique],
                                                        "dataset_id": "theirs-set"})
        eid = made.json()["evaluation_id"]
        run = theirs.get(f"/api/v1/evaluations/{eid}/runs").json()[0]
        _, key = self.team.key(theirs, "viewer", "theirs-key")
        member = self.team.member("t1-theirs-viewer", "theirs", "viewer")
        self.assertEqual(theirs.put("/api/v1/integrations/langfuse", json={
            "host": "https://langfuse.theirs.test", "public_key": "pk-t",
            "secret_key": "sk-t"}).status_code, 200)
        review = theirs.post("/api/v1/reviews", json={
            "evaluation_id": eid, "case_id": run["case_id"], "version": run["version"],
            "run_id": run["run_id"], "decision": "agree", "note": "theirs"})
        self.assertEqual(review.status_code, 201, review.text)
        job = theirs.post("/api/v1/imports", json={"tag": "theirs"})
        self.assertEqual(job.status_code, 202, job.text)
        rule = theirs.post("/api/v1/alert-rules", json={
            "name": "Theirs", "metric": "regression", "channel": "email",
            "target": "ops@theirs.test"})
        self.assertEqual(rule.status_code, 201, rule.text)
        self.assertEqual(theirs.put("/api/v1/online/settings", json={
            "enabled": True, "tag": "theirs-online-tag"}).status_code, 200)
        scim = theirs.post("/api/v1/scim/v2/Users", json={"userName": "pat@theirs.test"})
        self.assertEqual(scim.status_code, 201, scim.text)
        from .test_trace_import import seed_drafts
        draft = seed_drafts(self.team.database.url, "theirs")[0]["draft_id"]
        ids = {"eid": eid, "case_id": run["case_id"], "version": run["version"],
               "run_id": run["run_id"], "dataset_id": "theirs-set", "key_id": key["key_id"],
               "user_id": member.user_id, "tenant_id": "theirs", "name": "langfuse",
               "review_id": review.json()["review_id"], "job_id": job.json()["job"]["job_id"],
               "draft_id": draft, "aid": "al_000000000000", "rule_id": rule.json()["rule_id"],
               "scim_id": scim.json()["id"]}
        query = {"compare": {"base": run["version"], "new": run["version"]},
                 "bisect": {"versions": f"{run['version']},{run['version']}"},
                 "diff": {"from": "x", "to": "y"}}
        tried = []
        for route in self.team.app.routes:
            extra = getattr(route, "openapi_extra", None) or {}
            if "{" not in getattr(route, "path", "") or extra.get("x-action") == "tenants.manage":
                continue
            path = route.path.format(**ids)
            params = next((q for k, q in query.items() if path.endswith(k)), {})
            for method in route.methods:
                with self.subTest(route=f"{method} {route.path}"):
                    response = ours.request(method, path, params=params,
                                            json=sample_request(route)[1])
                    self.assertEqual(response.status_code, 404, response.text)
                    tried.append(f"{method} {route.path}")
        self.assertGreaterEqual(len(tried), 14, tried)
        self.assertEqual(ours.post("/api/v1/reviews", json={
            "evaluation_id": eid, "case_id": run["case_id"], "version": run["version"],
            "run_id": run["run_id"], "decision": "agree", "note": "probe"}).status_code, 404)
        for path in ("/api/v1/evaluations", "/api/v1/datasets", "/api/v1/api-keys",
                     "/api/v1/members", "/api/v1/audit", "/api/v1/integrations",
                     "/api/v1/alert-rules", "/api/v1/alerts", "/api/v1/alert-mutes",
                     "/api/v1/online/settings", "/api/v1/online/summary",
                     "/api/v1/scim/v2/Users", "/api/v1/review-inbox?status=all"):
            with self.subTest(list=path):
                body = ours.get(path)
                self.assertEqual(body.status_code, 200)
                for theirs_id in (eid, "theirs-set", key["key_id"], member.user_id,
                                  '"tenant_id":"theirs"', "langfuse.theirs.test",
                                  "ops@theirs.test", "theirs-online-tag",
                                  scim.json()["id"], "pat@theirs.test"):
                    self.assertNotIn(theirs_id, body.text)
        self.assertEqual(theirs.get(f"/api/v1/evaluations/{eid}").status_code, 200)

    def test_pl1_t2_deleting_a_tenant_keeps_only_its_audit_rows(self):
        from evalservice import audit, db, tenants
        self.team.owner("INSERT INTO tenants VALUES ('doomed', 'Doomed')")
        admin = self.team.member("doomed-admin", "doomed", "admin")
        admin.post("/api/v1/evaluations", json={"cases": one_case()})
        self.team.key(admin, "viewer", "doomed-key")
        admin.put("/api/v1/integrations/langfuse", json={
            "host": "https://lf.test", "public_key": "pk", "secret_key": "sk"})
        admin.put("/api/v1/online/settings", json={"enabled": True, "tag": "doomed"})
        self.root.put("/api/v1/tenants/doomed/limits", json={"evaluations_per_hour": 50})
        self.assertEqual(self.root.delete("/api/v1/tenants/doomed").status_code, 400)
        deleted = self.root.delete("/api/v1/tenants/doomed", params={"confirm": "doomed"})
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertGreater(deleted.json()["run_results"], 0)
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(self.team.database.url, row_factory=dict_row) as conn:
            tables = tenant_tables(conn)
            left = {t: conn.execute(f"SELECT count(*) AS n FROM {t} WHERE tenant_id = 'doomed'")
                    .fetchone()["n"] for t in tables}
        self.assertEqual({t for t, n in left.items() if n}, {"audit_events", "audit_heads"})
        self.assertEqual(set(tables), set(tenants.DELETE_ORDER) | set(tenants.KEPT_ON_DELETE))
        self.assertEqual(set(tables), set(tenants.EXPORT))
        with db.connect(self.team.database.url) as conn:
            chain = audit.verify(conn, scoped.cli("doomed"))
        last = self.team.owner("SELECT action FROM audit_events WHERE tenant_id = 'doomed' "
                               "ORDER BY seq DESC LIMIT 1")[0]["action"]
        self.assertTrue(chain["valid"])
        self.assertEqual(last, "tenant.delete")
        self.assertEqual(admin.get("/api/v1/evaluations").status_code, 403)

    def test_pl1_r6_an_admin_exports_their_tenant_without_secrets(self):
        self.acme.post("/api/v1/evaluations", json={"cases": one_case()})
        self.acme.put("/api/v1/integrations/langfuse", json={
            "host": "https://lf.acme.test", "public_key": "pk-a", "secret_key": "sk-never"})
        response = self.acme.get("/api/v1/tenants/acme/export")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('filename="acme-export.tar.gz"', response.headers["content-disposition"])
        files = tar_files(response.content)
        index = json.loads(files["acme/index.json"])
        self.assertGreater(index["files"]["run_results.jsonl"], 0)
        everything = "".join(files.values())
        for secret in ("sk-never", "key_sha256", "ciphertext", "token_sha256"):
            self.assertNotIn(secret, everything)
        last = json.loads(files["acme/audit_events.jsonl"].splitlines()[-1])
        self.assertEqual(last["action"], "tenant.export")
        self.assertTrue(all('"tenant_id": "acme"' in line or "tenant_id" not in line
                            for name, text in files.items() if name.endswith(".jsonl")
                            for line in text.splitlines()))
        maintainer = self.team.member("acme-maintainer", "acme", "maintainer")
        self.assertEqual(maintainer.get("/api/v1/tenants/acme/export").status_code, 403)
        self.assertEqual(self.acme.get("/api/v1/tenants/globex/export").status_code, 404)
        self.assertEqual(self.root.get("/api/v1/tenants/globex/export").status_code, 200)

    def test_pl1_t3_the_same_cases_give_the_same_verdicts_in_two_tenants(self):
        cases = [c for c in inline_cases() if c["case_id"].startswith("cleanup")]
        stored = {}
        for name, client in (("acme", self.acme), ("globex", self.globex)):
            eid = client.post("/api/v1/evaluations", json={"cases": cases}).json()["evaluation_id"]
            stored[name] = self.team.owner("SELECT report FROM evaluations WHERE tenant_id = %s "
                                           "AND evaluation_id = %s", (name, eid))[0]["report"]
        self.assertEqual(canonical(stored["acme"]), canonical(stored["globex"]))

    def test_pl1_r3_secrets_are_encrypted_bound_to_their_row_and_rotatable(self):
        from cryptography.fernet import Fernet
        from evalservice import config, db, tenants, vault
        put = self.globex.put("/api/v1/integrations/langfuse", json={
            "host": "https://lf.secret.test", "public_key": "pk-s", "secret_key": "sk-top"})
        self.assertEqual(put.json()["summary"], {"host": "https://lf.secret.test",
                                                 "public_key": "pk-s"})
        row = self.team.owner("SELECT ciphertext FROM tenant_secrets WHERE tenant_id = 'globex' "
                              "AND name = 'langfuse'")[0]
        self.assertNotIn("sk-top", row["ciphertext"])
        ctx = scoped.TenantContext("globex", "admin", "cli")
        with db.connect(self.team.database.url) as conn:
            self.assertEqual(vault.read(conn, ctx, self.team.settings, "langfuse")["secret_key"],
                             "sk-top")
        with self.assertRaises(vault.SecretUnreadable):
            vault.decrypt(self.team.settings, "acme", "langfuse", row["ciphertext"])
        rotated = config.Settings(secret_key=f"{Fernet.generate_key().decode()},"
                                             f"{self.team.settings.secret_key}")
        with db.connect(self.team.database.url) as conn:
            self.assertGreaterEqual(tenants.rotate_secrets(conn, rotated), 1)
            only_new = config.Settings(secret_key=rotated.secret_key.split(",")[0])
            self.assertEqual(vault.read(conn, ctx, only_new, "langfuse")["secret_key"], "sk-top")
        off = self.team.settings.with_(secret_key=None)
        from evalservice import app as service
        from fastapi.testclient import TestClient
        client = TestClient(service.create_app(self.team.database.url, migrate_on_start=False,
                                               settings=off, http=self.team.idp.http()),
                            base_url=PUBLIC_URL)
        self.addCleanup(client.close)
        client.cookies = self.globex.cookies
        client.headers["X-CSRF-Token"] = self.globex.headers["X-CSRF-Token"]
        self.assertEqual(client.put("/api/v1/integrations/langfuse", json={
            "host": "https://x.test", "public_key": "p", "secret_key": "s"}).status_code, 503)

    def test_pl1_r5_an_hourly_limit_stops_new_evaluations(self):
        self.team.owner("INSERT INTO tenants VALUES ('capped', 'Capped')")
        admin = self.team.member("capped-admin", "capped", "admin")
        limit = self.root.put("/api/v1/tenants/capped/limits", json={"evaluations_per_hour": 2})
        self.assertEqual(limit.status_code, 200)
        for _ in range(2):
            self.assertLess(admin.post("/api/v1/evaluations",
                                       json={"cases": one_case()}).status_code, 300)
        third = admin.post("/api/v1/evaluations", json={"cases": one_case()})
        self.assertEqual((third.status_code, third.json()["code"]), (429, "rate_limited"))
        self.assertEqual(third.headers["retry-after"], "3600")
        self.root.put("/api/v1/tenants/capped/limits", json={"evaluations_per_hour": None})
        self.assertLess(admin.post("/api/v1/evaluations",
                                   json={"cases": one_case()}).status_code, 300)

    def test_pl15_r3_a_judge_limit_and_time_zone_are_set_with_the_other_limits(self):
        self.team.owner("INSERT INTO tenants VALUES ('spender', 'Spender')")
        set_ = self.root.put("/api/v1/tenants/spender/limits", json={
            "evaluations_per_hour": 3, "judge_usd_per_day": 2.5, "time_zone": "Asia/Kolkata"})
        self.assertEqual(set_.status_code, 200, set_.text)
        self.assertEqual(set_.json(), {"tenant_id": "spender", "evaluations_per_hour": 3,
                                       "judge_usd_per_day": 2.5, "time_zone": "Asia/Kolkata",
                                       "storage_mb": None})
        [row] = [r for r in self.root.get("/api/v1/tenants").json()
                 if r["tenant_id"] == "spender"]
        self.assertEqual((row["judge_usd_per_day"], row["time_zone"],
                          row["judge_spent_today_usd"]), (2.5, "Asia/Kolkata", 0.0))
        bad = self.root.put("/api/v1/tenants/spender/limits",
                            json={"judge_usd_per_day": 1, "time_zone": "Mars/Olympus"})
        self.assertEqual((bad.status_code, bad.json()["code"]), (400, "invalid"))
        self.assertIn("unknown time zone", bad.json()["error"])
        self.assertEqual(self.acme.put("/api/v1/tenants/acme/limits",
                                       json={"judge_usd_per_day": 1000}).status_code, 403)

    def measure(self, force=True):
        from evalservice import db, tenants
        with db.connect(self.team.database.url) as conn:
            return tenants.measure_storage(conn, force=force)

    def test_pl1_r5_storage_is_measured_per_tenant_once_an_hour(self):
        self.team.owner("INSERT INTO tenants VALUES ('measured', 'Measured')")
        admin = self.team.member("measured-admin", "measured", "admin")
        before = self.measure()["measured"]
        self.assertLess(admin.post("/api/v1/evaluations",
                                   json={"cases": one_case()}).status_code, 300)
        sizes = self.measure()
        self.assertGreater(sizes["measured"], before, "an evaluation adds bytes")
        self.assertEqual(set(sizes), {r["tenant_id"] for r in
                                      self.team.owner("SELECT tenant_id FROM tenants")})
        self.assertIsNone(self.measure(force=False), "measured less than an hour ago")
        self.team.owner("INSERT INTO tenants VALUES ('newcomer', 'Newcomer')")
        self.assertIn("newcomer", self.measure(force=False), "a new tenant is measured at once")
        [row] = [r for r in self.root.get("/api/v1/tenants").json()
                 if r["tenant_id"] == "measured"]
        self.assertEqual(row["storage_bytes"], sizes["measured"])
        self.assertIsNotNone(row["storage_measured_at"])
        self.assertIsNone(row["storage_mb"])

    def test_pl1_r5_a_storage_limit_stops_writes_at_the_last_measurement(self):
        from evalservice import tenants
        self.team.owner("INSERT INTO tenants VALUES ('stored', 'Stored')")
        admin = self.team.member("stored-admin", "stored", "admin")
        set_ = self.root.put("/api/v1/tenants/stored/limits", json={"storage_mb": 2})
        self.assertEqual((set_.status_code, set_.json()["storage_mb"]), (200, 2))
        self.assertLess(admin.post("/api/v1/evaluations", json={"cases": one_case()})
                        .status_code, 300, "not measured yet: the write goes through")
        self.measure()
        self.assertLess(admin.post("/api/v1/evaluations", json={"cases": one_case()})
                        .status_code, 300, "under the limit")
        self.team.owner("UPDATE tenant_storage SET bytes = %s WHERE tenant_id = 'stored'",
                        (2 * tenants.MIB,))
        full = admin.post("/api/v1/evaluations", json={"cases": one_case()})
        self.assertEqual((full.status_code, full.json()["code"]), (507, "storage_full"))
        self.assertIn("limit of 2 MiB", full.json()["error"])
        imports = admin.post("/api/v1/imports", json={"tag": "prod"})
        self.assertEqual((imports.status_code, imports.json()["code"]), (507, "storage_full"))
        self.assertEqual(self.team.owner("SELECT count(*) AS n FROM jobs WHERE tenant_id = "
                                         "'stored'")[0]["n"], 0)
        self.assertLess(self.acme.post("/api/v1/evaluations", json={"cases": one_case()})
                        .status_code, 300, "another tenant is not affected")
        self.assertEqual(self.root.put("/api/v1/tenants/stored/limits",
                                       json={"storage_mb": 0}).status_code, 400)
        self.root.put("/api/v1/tenants/stored/limits", json={"storage_mb": None})
        self.assertLess(admin.post("/api/v1/evaluations", json={"cases": one_case()})
                        .status_code, 300, "lifted")

    def test_sr3_a_default_limit_covers_tenants_without_their_own(self):
        from evalservice import app as service
        from fastapi.testclient import TestClient
        self.team.owner("INSERT INTO tenants VALUES ('defaulted', 'Defaulted')")
        admin = self.team.member("defaulted-admin", "defaulted", "admin")
        capped = TestClient(service.create_app(
            self.team.database.url, migrate_on_start=False, http=self.team.idp.http(),
            settings=self.team.settings.with_(default_evaluations_per_hour=1)),
            base_url=PUBLIC_URL)
        self.addCleanup(capped.close)
        capped.cookies = admin.cookies
        capped.headers["X-CSRF-Token"] = admin.headers["X-CSRF-Token"]
        post = lambda: capped.post("/api/v1/evaluations", json={"cases": one_case()})
        self.assertLess(post().status_code, 300)
        self.assertEqual(post().status_code, 429)
        lifted = self.root.put("/api/v1/tenants/defaulted/limits",
                               json={"evaluations_per_hour": None})
        self.assertEqual(lifted.status_code, 200)
        self.assertLess(post().status_code, 300, "a lifted limit beats the default")

    def test_granting_service_admin_is_an_owner_command(self):
        import psycopg
        from evalservice import tenants
        person = self.team.sign_in("ops", "ops@example.com")
        self.assertEqual(person.get("/api/v1/tenants").status_code, 403)
        with psycopg.connect(self.team.database.url) as owner:
            self.assertEqual(tenants.grant_service_admin(owner, "OPS@example.com"), 1)
        self.assertEqual(person.get("/api/v1/tenants").status_code, 200)


@NEEDS_DB
class Reviews(unittest.TestCase):
    """M2.5: the review queue, reviews and draft pull requests (PL11)."""

    @classmethod
    def setUpClass(cls):
        cls.team = Team(cls)
        cls.admin = cls.team.member("review-admin", "acme", "admin")
        cls.author = cls.team.member("review-author", "acme", "author")
        cls.eid = cls.admin.post("/api/v1/evaluations", json={"cases": inline_cases()}).json()[
            "evaluation_id"]
        cls.github = cls.team.github
        cls.github.files["cases/savings.json"] = (ROOT / "cases" / "savings.json").read_text(
            encoding="utf-8")
        set_up = cls.admin.put("/api/v1/integrations/github", json={
            "app_id": "11", "installation_id": "22", "repository": "o/cases",
            "private_key": cls.github.pem})
        assert set_up.status_code == 200, set_up.text

    def item(self, run_id="no-next-step", case_id="savings", version="examples"):
        return {"evaluation_id": self.eid, "case_id": case_id, "version": version,
                "run_id": run_id}

    def stored(self):
        """Everything the evaluation stored, as text, to compare before and after."""
        return canonical(self.team.owner(
            "SELECT e.report::text AS report, e.report_sha256, (SELECT json_agg(r ORDER BY "
            "r.case_id, r.version, r.run_id)::text FROM run_results r WHERE r.tenant_id = "
            "e.tenant_id AND r.evaluation_id = e.evaluation_id) AS runs FROM evaluations e "
            "WHERE e.tenant_id = 'acme' AND e.evaluation_id = %s", (self.eid,)))

    def audit_rows(self):
        return self.team.owner("SELECT count(*) AS n FROM audit_events WHERE tenant_id = 'acme' "
                               "AND action = 'review.record'")[0]["n"]

    def test_pl11_t1_the_sample_evaluation_has_10_items_in_three_groups(self):
        queue = self.author.get(f"/api/v1/evaluations/{self.eid}/review-queue")
        self.assertEqual(queue.status_code, 200, queue.text)
        body = queue.json()
        self.assertEqual(body["total"], 10)
        self.assertEqual(body["counts"], {"borderline": 7, "non_deterministic": 3,
                                          "judge_flags": 0})
        self.assertEqual([g["kind"] for g in body["groups"]],
                         ["borderline", "non_deterministic", "judge_flags"])
        report = self.admin.get(f"/api/v1/evaluations/{self.eid}").json()["human_review_queue"]
        listed = [{k: i[k] for k in ("case_id", "version", "run_id", "verdict", "review_reason")}
                  for g in body["groups"] for i in g["items"]]
        key = lambda q: (q["case_id"], q["version"], q["run_id"] or "")
        self.assertEqual(sorted(listed, key=key), sorted(report, key=key))
        groups = [i for i in body["groups"][1]["items"]]
        self.assertTrue(all(i["run_id"] is None for i in groups))
        viewer = self.team.member("review-viewer", "acme", "viewer")
        self.assertEqual(viewer.get(f"/api/v1/evaluations/{self.eid}/review-queue").status_code,
                         200)
        self.assertEqual(self.author.get("/api/v1/evaluations/nope/review-queue").status_code,
                         404)

    def test_pl11_t2_disagree_opens_one_draft_pull_request_and_changes_no_result(self):
        before, pulls = self.stored(), len(self.github.pulls)
        response = self.author.post("/api/v1/reviews", json={
            **self.item(), "decision": "disagree", "proposed_label": "bad",
            "note": "No next step is a miss for a savings question."})
        self.assertEqual(response.status_code, 201, response.text)
        review = response.json()
        self.assertEqual(self.stored(), before)
        self.assertEqual(len(self.github.pulls), pulls + 1)
        draft = review["draft"]
        self.assertEqual((draft["status"], draft["error"]), ("opened", None))
        self.assertEqual(draft["pr_url"], f"https://github.com/o/cases/pull/{pulls + 1}")
        pull = self.github.pulls[-1]
        self.assertEqual((pull["draft"], pull["base"], pull["head"]),
                         (True, "main", f"review/{review['review_id']}"))
        self.assertIn("No next step is a miss", pull["body"])
        commit = self.github.commits[-1]
        self.assertEqual((commit["path"], commit["branch"], commit["sha"]),
                         ("cases/savings.json", pull["head"], "blob-sha"))
        changed = {(r["version"], r["run_id"]): r["expected_label"]
                   for r in json.loads(commit["text"])["runs"]}
        original = {(r["version"], r["run_id"]): r["expected_label"]
                    for r in json.loads(self.github.files["cases/savings.json"])["runs"]}
        self.assertEqual(changed, {**original, ("examples", "no-next-step"): "bad"})
        self.assertEqual(self.author.get(f"/api/v1/reviews/{review['review_id']}").json(),
                         review)

    def test_needs_case_change_on_a_trial_group_proposes_a_note_file(self):
        response = self.author.post("/api/v1/reviews", json={
            **self.item(None, "underused_flaky", "v1"), "decision": "needs_case_change",
            "note": "t3 is a fair answer; accept one disk too."})
        self.assertEqual(response.status_code, 201, response.text)
        review = response.json()
        self.assertEqual((review["run_id"], review["draft"]["status"]), (None, "opened"))
        commit = self.github.commits[-1]
        self.assertEqual(commit["path"],
                         f"review-notes/underused_flaky-{review['review_id']}.md")
        self.assertNotIn("sha", commit)
        self.assertIn("(all runs)", commit["text"])

    def test_pl11_t3_one_audit_row_per_review(self):
        for decision in ("agree", "agree", "needs_case_change"):
            before = self.audit_rows()
            response = self.author.post("/api/v1/reviews", json={
                **self.item("t1", "underused_prompt_fix", "v1"), "decision": decision,
                "note": f"{decision} note"})
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(self.audit_rows(), before + 1)
            target = self.team.owner("SELECT actor, target FROM audit_events WHERE tenant_id = "
                                     "'acme' ORDER BY seq DESC LIMIT 1")[0]
            self.assertEqual(target, {"actor": f"user:{self.author.user_id}",
                                      "target": f"review:{response.json()['review_id']}"})

    def test_pl11_r5_two_reviewers_and_their_disagreement_show_in_the_queue(self):
        item = self.item("missed-disk", "underused_disks")
        self.author.post("/api/v1/reviews", json={**item, "decision": "agree", "note": "ok"})
        self.admin.post("/api/v1/reviews", json={**item, "decision": "disagree", "note": "no"})
        queue = self.author.get(f"/api/v1/evaluations/{self.eid}/review-queue").json()
        [found] = [i for g in queue["groups"] for i in g["items"]
                   if (i["case_id"], i["run_id"]) == ("underused_disks", "missed-disk")]
        self.assertEqual((found["reviewers"], found["disagreement"]), (2, True))
        self.assertEqual([r["decision"] for r in found["reviews"]], ["agree", "disagree"])
        self.author.post("/api/v1/reviews", json={**item, "decision": "disagree",
                                                  "note": "changed my mind"})
        queue = self.author.get(f"/api/v1/evaluations/{self.eid}/review-queue").json()
        [found] = [i for g in queue["groups"] for i in g["items"]
                   if (i["case_id"], i["run_id"]) == ("underused_disks", "missed-disk")]
        self.assertEqual((found["reviewers"], found["disagreement"]), (2, False))

    def test_a_failing_github_keeps_the_review_and_says_why(self):
        self.github.refuse = "/pulls"
        self.addCleanup(setattr, self.github, "refuse", None)
        response = self.author.post("/api/v1/reviews", json={
            **self.item("t2", "underused_prompt_fix", "v1"), "decision": "disagree",
            "note": "flaky"})
        self.assertEqual(response.status_code, 201, response.text)
        draft = response.json()["draft"]
        self.assertEqual((draft["status"], draft["pr_url"]), ("failed", None))
        self.assertEqual(draft["error"], "pull request: GitHub answered 422")
        self.assertNotIn(self.github.pem[40:80], response.text)

    def test_without_a_github_app_the_draft_is_kept_as_not_configured(self):
        globex = self.team.member("review-globex", "globex", "admin")
        eid = globex.post("/api/v1/evaluations", json={"cases": one_case()}).json()[
            "evaluation_id"]
        calls = len(self.github.calls)
        response = globex.post("/api/v1/reviews", json={
            **self.item(), "evaluation_id": eid, "decision": "disagree", "note": "x"})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["draft"]["status"], "not_configured")
        self.assertEqual(len(self.github.calls), calls)

    def test_reviews_are_checked_before_they_are_stored(self):
        viewer = self.team.member("review-viewer-2", "acme", "viewer")
        note = {"decision": "agree", "note": "x"}
        self.assertEqual(viewer.post("/api/v1/reviews", json={**self.item(), **note})
                         .status_code, 403)
        for item, status in ((self.item("no-such-run"), 404),
                             (self.item(None), 404),   # savings has no trials
                             ({**self.item(), "evaluation_id": "nope"}, 404),
                             ({**self.item(), "proposed_label": "bad"}, 400),
                             ({**self.item(None, "underused_flaky", "v1"),
                               "decision": "disagree", "proposed_label": "bad"}, 400),
                             ({**self.item(), "verdict": "PASS"}, 400)):
            with self.subTest(item=item):
                before = self.audit_rows()
                response = self.author.post("/api/v1/reviews", json={**note, **item})
                self.assertEqual(response.status_code, status, response.text)
                self.assertEqual(self.audit_rows(), before)
        self.assertEqual(self.author.post("/api/v1/reviews", json={**self.item(), **note,
                                                                   "note": ""}).status_code, 400)

    def test_b10_the_inbox_gathers_open_items_of_each_datasets_newest_evaluation(self):
        self.team.owner("INSERT INTO tenants VALUES ('inbox', 'Inbox')")
        ann, bo = (self.team.member(f"inbox-{n}", "inbox", "author") for n in ("ann", "bo"))
        viewer = self.team.member("inbox-viewer", "inbox", "viewer")

        def post(cases, dataset):
            made = ann.post("/api/v1/evaluations", json={"cases": cases, "dataset_id": dataset})
            self.assertEqual(made.status_code, 201, made.text)
            return made.json()["evaluation_id"]
        older = post(inline_cases(), "set-a")
        newer_a = post(one_case(), "set-a")
        newest = post(inline_cases()[1:], "set-b")   # ids hash the cases, not the dataset
        sizes = {e: ann.get(f"/api/v1/evaluations/{e}/review-queue").json()["total"]
                 for e in (newer_a, newest)}
        n = sum(sizes.values())
        self.assertGreater(sizes[newest], 2)

        def inbox(client, status="open"):
            found = client.get("/api/v1/review-inbox", params={"status": status})
            self.assertEqual(found.status_code, 200, found.text)
            return found.json()
        first = inbox(ann)
        self.assertEqual((first["evaluations"], first["wanted"], first["total"]), (2, 2, n))
        self.assertEqual({i["evaluation_id"] for i in first["items"]}, {newer_a, newest},
                         "an older evaluation of a dataset is left out")
        self.assertEqual(first["items"][0]["evaluation_id"], newest, "newest first")

        def review(client, item, decision):
            keys = ("evaluation_id", "case_id", "version", "run_id")
            made = client.post("/api/v1/reviews", json={**{k: item[k] for k in keys},
                                                        "decision": decision, "note": "x"})
            self.assertEqual(made.status_code, 201, made.text)
        one, two = first["items"][0], first["items"][1]
        review(ann, one, "agree")
        self.assertEqual(inbox(ann)["total"], n - 1, "reviewed by me")
        self.assertEqual(inbox(bo)["total"], n, "one reviewer of two")
        review(bo, one, "agree")
        review(ann, two, "agree")
        review(bo, two, "disagree")
        self.assertEqual(inbox(bo)["total"], n - 2)
        def key(i):
            return i["evaluation_id"], i["case_id"], i["version"], i["run_id"]
        open_for_viewer = {key(i): i for i in inbox(viewer)["items"]}
        self.assertNotIn(key(one), open_for_viewer, "two agree: done")
        self.assertTrue(open_for_viewer[key(two)]["disagreement"], "two disagree: still open")
        everything = inbox(ann, "all")
        self.assertEqual(everything["total"], n)
        self.assertEqual(sum(i["reviewed_by_me"] for i in everything["items"]), 2)
        self.assertNotIn(older, {i["evaluation_id"] for i in everything["items"]})
        self.assertEqual(ann.get("/api/v1/review-inbox", params={"status": "x"}).status_code,
                         400)

    def test_the_service_cannot_change_or_delete_a_review(self):
        grants = {(r["table_name"], r["privilege_type"]) for r in self.team.owner(
            "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
            "WHERE grantee = 'evals_app' AND table_name IN ('reviews', 'draft_changes')")}
        self.assertEqual(grants, {("reviews", "SELECT"), ("reviews", "INSERT"),
                                  ("draft_changes", "SELECT"), ("draft_changes", "INSERT")})
        columns = {r["column_name"] for r in self.team.owner(
            "SELECT column_name FROM information_schema.column_privileges WHERE grantee = "
            "'evals_app' AND table_name = 'draft_changes' AND privilege_type = 'UPDATE'")}
        self.assertEqual(columns, {"status", "pr_url", "error", "updated_at"})


@NEEDS_DB
class ServiceLogin(unittest.TestCase):
    """M2.6 SR-1: the service logs in as evals_service, which owns nothing and can only
    become evals_app or evals_platform. RESET ROLE leaves it with no privilege at all."""

    @classmethod
    def setUpClass(cls):
        import secrets
        from psycopg.conninfo import make_conninfo
        from evalservice import db
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        password = secrets.token_urlsafe(24)
        db.set_service_password(cls.database.url, password)
        cls.addClassCleanup(cls.lock)
        cls.url = make_conninfo(cls.database.url, user="evals_service", password=password)

    @classmethod
    def lock(cls):
        import psycopg
        with psycopg.connect(cls.database.url, autocommit=True) as conn:
            conn.execute("ALTER ROLE evals_service NOLOGIN PASSWORD NULL")

    def refused(self, *statements):
        import psycopg
        with psycopg.connect(self.url, autocommit=True) as conn:
            for statement in statements:
                with self.subTest(statement=statement), self.assertRaises(
                        psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)

    def test_the_service_starts_and_serves_as_evals_service(self):
        from evalservice import db
        self.assertFalse(db.owns_schema(self.url))
        self.assertEqual(db.start(self.url), [])
        with local_client(self.url) as client:
            made = client.post("/api/v1/evaluations", json={"cases": one_case()})
            self.assertEqual(made.status_code, 201, made.text)
            self.assertEqual(len(client.get("/api/v1/evaluations").json()), 1)

    def test_reset_role_leaves_no_privilege(self):
        self.refused("RESET ROLE; SELECT 1 FROM run_results",
                     "RESET ROLE; SELECT 1 FROM audit_events",
                     "RESET ROLE; CREATE TABLE stolen (x int)",
                     "RESET ROLE; INSERT INTO schema_migrations (name, sha256) VALUES ('x', 'y')",
                     "SET ROLE evals_retention",
                     "SET ROLE evals_app; UPDATE run_results SET verdict = 'PASS'",
                     "SET ROLE evals_platform; UPDATE audit_events SET actor = 'x'",
                     "SET ROLE evals_platform; DROP TABLE tenants",
                     "ALTER ROLE evals_service SUPERUSER")

    def test_it_refuses_to_start_on_an_old_schema(self):
        from evalservice import db
        import psycopg
        def owner(sql):
            with psycopg.connect(self.database.url, autocommit=True) as conn:
                conn.execute(sql)
        owner("CREATE TABLE kept AS SELECT * FROM schema_migrations WHERE name = '0007_reviews'")
        owner("DELETE FROM schema_migrations WHERE name = '0007_reviews'")
        self.addCleanup(owner, "INSERT INTO schema_migrations SELECT * FROM kept; DROP TABLE kept")
        with self.assertRaisesRegex(db.MigrationError, "0007_reviews are not applied"):
            db.start(self.url)

    def test_a_short_password_is_refused(self):
        from evalservice import db
        with self.assertRaises(db.MigrationError):
            db.set_service_password(self.database.url, "short")


if __name__ == "__main__":
    unittest.main()
