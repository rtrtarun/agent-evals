"""M2 Team: tenant scoping, sign-in and roles, audit, tenants and review, against Postgres.

Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set. Each class works in its own new database.
"""
import json
import re
import unittest
from pathlib import Path

from evalsuite import api

from .helpers import ROOT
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
    for path in sorted((ROOT / "cases").glob("*.json")):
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
        remote = TestClient(self.client.app, client=("10.1.2.3", 50000))
        self.addCleanup(remote.close)
        self.assertEqual(remote.get("/api/v1/evaluations").status_code, 401)
        bare = TestClient(self.client.app, client=("127.0.0.1", 50000))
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
        client = TestClient(limited, client=("127.0.0.1", 50000))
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


class Team:
    """An OIDC-mode service on a fresh database with tenants acme and globex."""

    def __init__(self, test):
        import psycopg
        from evalservice import app, config, db
        self.database = TempDatabase()
        test.addClassCleanup(self.database.drop)
        db.migrate(self.database.url)
        self.idp = MockIdP()
        self.settings = config.Settings(
            database_url=self.database.url, auth="oidc", oidc_issuer=ISSUER,
            oidc_client_id=CLIENT_ID, oidc_client_secret=CLIENT_SECRET, public_url=PUBLIC_URL)
        self.app = app.create_app(self.database.url, migrate_on_start=False,
                                  settings=self.settings, http=self.idp.http())
        with psycopg.connect(self.database.url, autocommit=True) as conn:
            conn.execute("INSERT INTO tenants (tenant_id, name) VALUES ('acme', 'Acme'), "
                         "('globex', 'Globex')")
        self.test = test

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
              "/api/v1/me/tenant": {"tenant_id": "acme"}}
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
            if path.name != "tenants.py":   # deleting a whole tenant (PL1.R6), as evals_platform
                self.assertIsNone(writes.search(path.read_text(encoding="utf-8")), path.name)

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


if __name__ == "__main__":
    unittest.main()
