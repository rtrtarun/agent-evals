"""Backlog B8.3: SCIM 2.0 provisioning of members (PL2.R5).

Parsing needs the service packages only; the Service class also needs Postgres and runs an
OIDC-mode service with the mock identity provider of test_team.py. The provider's SCIM
client is played by an admin API key, as an identity provider would hold one.
"""
import json
import unittest

from .test_service import HAS_SERVICE, NEEDS_DB

SCIM = {"Content-Type": "application/scim+json"}
PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"


def op(op, path, value=None):
    found = {"op": op, "path": path}
    if value is not None:
        found["value"] = value
    return {"schemas": [PATCH], "Operations": [found]}


@unittest.skipUnless(HAS_SERVICE, "needs requirements-service.txt")
class Parsing(unittest.TestCase):

    def row(self, **changes):
        return {"user_name": "a@example.com", "email": "a@example.com", "external_id": None,
                "display_name": None, "role": "viewer", "active": True, **changes}

    def test_pl2_r5_a_bare_user_is_an_active_viewer_with_userName_as_email(self):
        from evalservice import scim
        self.assertEqual(scim.from_body({"userName": " a@example.com "}), self.row())

    def test_the_primary_email_and_role_win(self):
        from evalservice import scim
        found = scim.from_body({
            "userName": "A.Person", "name": {"formatted": "A Person"}, "externalId": "x1",
            "emails": [{"value": "home@example.com"},
                       {"value": "work@example.com", "primary": True}],
            "roles": [{"value": "Maintainer", "primary": "True"}], "active": "false"})
        self.assertEqual(found, self.row(user_name="A.Person", email="work@example.com",
                                         external_id="x1", display_name="A Person",
                                         role="maintainer", active=False))

    def test_bad_values_are_refused_with_a_scim_type(self):
        from evalservice import scim
        for body, kind in (({"userName": ""}, "invalidValue"),
                           ({"userName": "no-at-sign"}, "invalidValue"),
                           ({"userName": "a@example.com", "roles": ["owner"]}, "invalidValue"),
                           ({"userName": "a@example.com", "active": "yes"}, "invalidValue"),
                           ({"userName": "a@example.com", "schemas": ["urn:x"]},
                            "invalidSyntax")):
            with self.subTest(body=body), self.assertRaises(scim.ScimError) as raised:
                scim.from_body(body)
            self.assertEqual((raised.exception.status, raised.exception.scim_type), (400, kind))

    def test_patch_as_providers_send_it(self):
        from evalservice import scim
        row = self.row(role="author", display_name="Old")
        cases = [
            (op("Replace", "active", "False"), {"active": False}),
            (op("replace", 'roles[primary eq "True"].value', "admin"), {"role": "admin"}),
            (op("remove", "roles"), {"role": "viewer"}),
            (op("remove", "displayName"), {"display_name": None}),
            (op("replace", 'emails[type eq "work"].value', "b@example.com"),
             {"email": "b@example.com"}),
            (op("add", "name.givenName", "Ann"), {}),   # not kept, not refused
            ({"Operations": [{"op": "replace", "value": {"active": False, "userName":
                                                         "c@example.com"}}]},
             {"active": False, "user_name": "c@example.com"}),
        ]
        for body, change in cases:
            with self.subTest(body=body):
                self.assertEqual(scim.patched(row, body), {**row, **change})

    def test_patch_refuses_what_it_cannot_do(self):
        from evalservice import scim
        for body, kind in ((op("move", "active", True), "invalidSyntax"),
                           ({"Operations": []}, "invalidSyntax"),
                           (op("remove", "userName"), "mutability"),
                           ({"Operations": [{"op": "replace", "value": "x"}]}, "noTarget")):
            with self.subTest(body=body), self.assertRaises(scim.ScimError) as raised:
                scim.patched(self.row(), body)
            self.assertEqual(raised.exception.scim_type, kind)


@NEEDS_DB
class Service(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from .test_team import Team
        cls.team = Team(cls)
        cls.admin = cls.team.member("scim-admin", "acme", "admin")
        cls.idp, made = cls.team.key(cls.admin, "admin", "scim")
        cls.idp.headers.update(SCIM)

    def push(self, **body):
        made = self.idp.post("/api/v1/scim/v2/Users", content=json.dumps(body))
        self.assertEqual(made.status_code, 201, made.text)
        return made

    def roles(self, client=None):
        return {m["email"]: m["role"] for m in (client or self.admin).get(
            "/api/v1/members").json()}

    def test_pl2_r5_a_pushed_user_waits_for_their_first_sign_in(self):
        made = self.push(userName="dana@example.com", roles=[{"value": "maintainer"}])
        self.assertTrue(made.headers["content-type"].startswith("application/scim+json"))
        self.assertEqual(made.headers["location"], f"/api/v1/scim/v2/Users/{made.json()['id']}")
        self.assertEqual(made.json()["roles"], [{"value": "maintainer", "primary": True}])
        self.assertNotIn("dana@example.com", self.roles())
        dana = self.team.sign_in("dana", "DANA@example.com")
        me = dana.get("/api/v1/me").json()
        self.assertEqual([(t["tenant_id"], t["role"]) for t in me["tenants"]],
                         [("acme", "maintainer")])
        [event] = self.admin.get("/api/v1/audit", params={"action": "scim.claim"}).json()
        self.assertEqual(event["target"], f"user:{dana.user_id}")
        bound = self.team.owner("SELECT user_id FROM scim_users WHERE scim_id = %s",
                                (made.json()["id"],))
        self.assertEqual(bound, [{"user_id": dana.user_id}])

    def test_pl2_r5_someone_who_signed_in_before_is_a_member_at_once(self):
        self.team.sign_in("erin", "erin@example.com")
        self.push(userName="Erin.Example", emails=[{"value": "erin@example.com",
                                                    "primary": True}],
                  roles=[{"value": "author"}])
        self.assertEqual(self.roles()["erin@example.com"], "author")

    def test_pl2_r5_deactivating_or_deleting_removes_the_member(self):
        self.team.sign_in("finn", "finn@example.com")
        sid = self.push(userName="finn@example.com", roles=["author"]).json()["id"]
        url = f"/api/v1/scim/v2/Users/{sid}"
        off = self.idp.patch(url, content=json.dumps(op("Replace", "active", "False")))
        self.assertEqual((off.status_code, off.json()["active"]), (200, False))
        self.assertNotIn("finn@example.com", self.roles())
        back = self.idp.patch(url, content=json.dumps(op("replace", "active", True)))
        self.assertEqual(back.status_code, 200, back.text)
        self.assertEqual(self.roles()["finn@example.com"], "author")
        self.idp.put(url, content=json.dumps({"userName": "finn@example.com",
                                              "roles": [{"value": "maintainer"}]}))
        self.assertEqual(self.roles()["finn@example.com"], "maintainer")
        self.assertEqual(self.idp.delete(url).status_code, 204)
        self.assertNotIn("finn@example.com", self.roles())
        gone = self.idp.get(url)
        self.assertEqual((gone.status_code, gone.json()["status"]), (404, "404"))
        self.assertIn("urn:ietf:params:scim:api:messages:2.0:Error", gone.json()["schemas"])
        actions = [e["action"] for e in self.admin.get("/api/v1/audit").json()][:5]
        self.assertEqual(actions, ["scim.user_delete", "scim.user_replace", "scim.user_patch",
                                   "scim.user_patch", "scim.user_create"])

    def test_pl2_r5_filter_and_pages(self):
        for n in range(3):
            self.push(userName=f"page{n}@example.com", externalId=f"ext-{n}")
        found = self.idp.get("/api/v1/scim/v2/Users",
                             params={"filter": 'userName eq "PAGE1@example.com"'}).json()
        self.assertEqual((found["totalResults"], found["Resources"][0]["externalId"]),
                         (1, "ext-1"))
        by_external = self.idp.get("/api/v1/scim/v2/Users",
                                   params={"filter": 'externalId eq "ext-2"'}).json()
        self.assertEqual(by_external["Resources"][0]["userName"], "page2@example.com")
        page = self.idp.get("/api/v1/scim/v2/Users", params={"startIndex": 2, "count": 1}).json()
        self.assertEqual((page["startIndex"], page["itemsPerPage"]), (2, 1))
        self.assertGreaterEqual(page["totalResults"], 3)
        bad = self.idp.get("/api/v1/scim/v2/Users", params={"filter": 'emails co "x"'})
        self.assertEqual((bad.status_code, bad.json()["scimType"]), (400, "invalidFilter"))

    def test_pl2_r5_a_taken_userName_and_a_bad_role_are_refused(self):
        self.push(userName="gail@example.com")
        again = self.idp.post("/api/v1/scim/v2/Users",
                              content=json.dumps({"userName": "GAIL@example.com"}))
        self.assertEqual((again.status_code, again.json()["scimType"]), (409, "uniqueness"))
        bad = self.idp.post("/api/v1/scim/v2/Users", content=json.dumps(
            {"userName": "hal@example.com", "roles": ["owner"]}))
        self.assertEqual((bad.status_code, bad.json()["scimType"]), (400, "invalidValue"))

    def test_pl2_t1_only_an_admin_credential_may_provision(self):
        viewer, _ = self.team.key(self.admin, "maintainer", "not-scim")
        self.assertEqual(viewer.get("/api/v1/scim/v2/Users").status_code, 403)
        for path in ("ServiceProviderConfig", "ResourceTypes", "Schemas"):
            with self.subTest(path=path):
                found = self.idp.get(f"/api/v1/scim/v2/{path}")
                self.assertEqual(found.status_code, 200)
                self.assertTrue(found.json()["schemas"][0].startswith("urn:ietf:params:scim"))

    def test_pl2_r5_the_last_admin_cannot_be_deprovisioned(self):
        self.team.owner("INSERT INTO tenants VALUES ('solo', 'Solo')")
        only = self.team.member("solo-admin", "solo", "admin")
        idp, _ = self.team.key(only, "admin", "solo-scim")
        sid = idp.post("/api/v1/scim/v2/Users", json={
            "userName": "solo-admin@example.com", "roles": ["admin"]}).json()["id"]
        for call in (lambda: idp.patch(f"/api/v1/scim/v2/Users/{sid}",
                                       json=op("replace", "active", False)),
                     lambda: idp.patch(f"/api/v1/scim/v2/Users/{sid}",
                                       json=op("replace", "roles", "viewer")),
                     lambda: idp.delete(f"/api/v1/scim/v2/Users/{sid}")):
            refused = call()
            self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(self.roles(only), {"solo-admin@example.com": "admin"})
        kept = idp.get(f"/api/v1/scim/v2/Users/{sid}").json()
        self.assertEqual((kept["active"], kept["roles"][0]["value"]), (True, "admin"))
