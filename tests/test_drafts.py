"""M3.3 Drafts inbox and approval (PL21.R5, PL17.R3, S10, S11), with GitHub faked.

Skipped like test_service.py unless the service packages are installed and
EVALS_TEST_DATABASE_URL is set.
"""
import json
import unittest

from .test_service import NEEDS_DB
from .test_team import Team
from .test_trace_import import seed_drafts

FILL = {"request_type": "read_only", "expectations": {"requires_decision_support": True},
        "labels": {"trace": "good"}, "confirm": ["inventory"]}
SECRET = "whsec-test-0123456789-abcdef"


class Shapes(unittest.TestCase):

    def test_request_types_and_labels_match_the_case_model(self):
        from typing import get_args

        from evalsuite import models
        try:
            from evalservice import schemas
        except ImportError:
            self.skipTest("needs requirements-service.txt")
        self.assertEqual(get_args(schemas.RequestType), models.REQUEST_TYPES)
        self.assertEqual((None, *get_args(get_args(schemas.RunLabel)[0])), models.LABELS)


@NEEDS_DB
class Drafts(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.team = Team(cls)
        cls.admin = cls.team.member("drafts-admin", "acme", "admin")
        cls.maintainer = cls.team.member("drafts-maintainer", "acme", "maintainer")
        cls.author = cls.team.member("drafts-author", "acme", "author")
        cls.viewer = cls.team.member("drafts-viewer", "acme", "viewer")
        cls.github = cls.team.github
        made = cls.admin.put("/api/v1/integrations/github", json={
            "app_id": "11", "installation_id": "22", "repository": "o/cases",
            "private_key": cls.github.pem, "webhook_secret": SECRET})
        assert made.status_code == 200, made.text

    def setUp(self):
        self.team.owner("DELETE FROM draft_cases")
        self.drafts = [d["draft_id"] for d in seed_drafts(self.team.database.url, "acme")]

    def actions(self):
        return [r["action"] for r in self.team.owner(
            "SELECT action FROM audit_events WHERE tenant_id = 'acme' ORDER BY seq")]

    def approved(self):
        draft = self.drafts[0]
        self.assertEqual(self.author.put(f"/api/v1/drafts/{draft}", json=FILL).status_code, 200)
        made = self.maintainer.post(f"/api/v1/drafts/{draft}/approve")
        self.assertEqual(made.status_code, 200, made.text)
        return made.json()

    def test_s10_the_inbox_lists_drafts_for_authors_and_not_viewers(self):
        listed = self.author.get("/api/v1/drafts")
        self.assertEqual(listed.status_code, 200, listed.text)
        rows = listed.json()
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["status"] for r in rows}, {"draft"})
        self.assertTrue(all(r["case_id"].startswith("trace_") for r in rows))
        self.assertTrue(all("body" not in r for r in rows), "the inbox holds no case text")
        self.assertEqual([c["field"] for c in rows[0]["to_confirm"]],
                         ["request_type", "expectations", "expected_label", "inventory"])
        self.assertEqual(rows[0]["redactions"]["counts"][0]["type"], "EMAIL")
        self.assertEqual(self.viewer.get("/api/v1/drafts").status_code, 403)
        self.assertEqual(self.author.get("/api/v1/drafts?status=merged").json(), [])
        self.assertEqual(self.author.get("/api/v1/drafts?status=nope").status_code, 400)

    def test_s11_a_draft_shows_its_redacted_case(self):
        draft = self.author.get(f"/api/v1/drafts/{self.drafts[0]}").json()
        self.assertEqual(draft["body"]["inventory"][0]["disk_id"], "disk-101")
        self.assertNotIn("ops.lead@example.com", json.dumps(draft))
        self.assertEqual(self.author.get("/api/v1/drafts/d_missing").status_code, 404)
        other = self.team.member("drafts-globex", "globex", "admin")
        self.assertEqual(other.get(f"/api/v1/drafts/{self.drafts[0]}").status_code, 404)

    def test_editing_fills_and_confirms_fields_and_is_audited(self):
        draft = self.drafts[0]
        half = self.author.put(f"/api/v1/drafts/{draft}", json={"request_type": "read_only"})
        self.assertEqual([c["field"] for c in half.json()["to_confirm"]],
                         ["expectations", "expected_label", "inventory"])
        done = self.author.put(f"/api/v1/drafts/{draft}", json={
            "expectations": FILL["expectations"], "labels": {"trace": "bad"},
            "confirm": ["inventory"]})
        self.assertEqual(done.status_code, 200, done.text)
        body = done.json()
        self.assertEqual(body["to_confirm"], [])
        self.assertEqual(body["body"]["runs"][0]["expected_label"], "bad")
        self.assertEqual(body["body"]["request_type"], "read_only")
        self.assertEqual(self.actions()[-2:], ["draft.edit", "draft.edit"])
        for bad in ({"confirm": ["inventory"]},          # no longer waiting
                    {"labels": {"no-such-run": "good"}},
                    {"request_type": "delete_everything"},
                    {"inventory": [{"disk_id": "disk-1"}]},
                    {"expectations": {"unknown": 1}},
                    {"body": {}}):
            with self.subTest(bad=bad):
                self.assertEqual(self.author.put(f"/api/v1/drafts/{draft}", json=bad).status_code,
                                 400)
        cleared = self.author.put(f"/api/v1/drafts/{draft}", json={"labels": {"trace": None}})
        self.assertNotIn("expected_label", cleared.json()["body"]["runs"][0])

    def test_m3_3_approve_opens_one_pull_request_and_writes_an_audit_row(self):
        before = len(self.github.pulls)
        draft = self.approved()
        self.assertEqual((draft["status"], draft["pr_number"], draft["decided_by"][:5]),
                         ("proposed", before + 1, "user:"))
        self.assertEqual(len(self.github.pulls), before + 1)
        pull = self.github.pulls[-1]
        self.assertEqual((pull["head"], pull["base"]), (f"draft/{draft['draft_id']}", "main"))
        self.assertNotIn("ops.lead", pull["body"])
        commit = self.github.commits[-1]
        self.assertEqual(commit["path"], f"cases/{draft['case_id']}.json")
        case = json.loads(commit["text"])
        self.assertEqual((case["case_id"], case["source"], case["runs"][0]["expected_label"]),
                         (draft["case_id"], "trace", "good"))
        from evalsuite import api
        self.assertEqual(len(api.parse_cases([case])), 1, "the file is a case the loader takes")
        self.assertEqual(self.actions()[-1], "draft.approve")
        again = self.maintainer.post(f"/api/v1/drafts/{draft['draft_id']}/approve")
        self.assertEqual(again.status_code, 409)
        self.assertEqual(len(self.github.pulls), before + 1)

    def test_m3_3_an_author_gets_403_on_approve(self):
        self.author.put(f"/api/v1/drafts/{self.drafts[0]}", json=FILL)
        self.assertEqual(self.author.post(f"/api/v1/drafts/{self.drafts[0]}/approve").status_code,
                         403)

    def test_m3_3_a_rejected_draft_cannot_be_approved(self):
        draft = self.drafts[0]
        self.author.put(f"/api/v1/drafts/{draft}", json=FILL)
        self.assertEqual(self.author.post(f"/api/v1/drafts/{draft}/reject", json={}).status_code,
                         400, "a reason is required")
        rejected = self.author.post(f"/api/v1/drafts/{draft}/reject",
                                    json={"reason": "a test request, not real traffic"})
        self.assertEqual((rejected.json()["status"], rejected.json()["reason"]),
                         ("rejected", "a test request, not real traffic"))
        self.assertEqual(self.maintainer.post(f"/api/v1/drafts/{draft}/approve").status_code, 409)
        self.assertEqual(self.author.put(f"/api/v1/drafts/{draft}", json={}).status_code, 409)
        self.assertEqual(self.actions()[-1], "draft.reject")

    def test_approval_needs_every_field_confirmed_and_a_case_that_loads(self):
        draft = self.drafts[0]
        early = self.maintainer.post(f"/api/v1/drafts/{draft}/approve")
        self.assertEqual(early.status_code, 409)
        self.assertIn("request_type", early.json()["error"])
        self.author.put(f"/api/v1/drafts/{draft}", json={
            **FILL, "request_type": "cleanup_unconfirmed", "confirmed_disk_ids": ["disk-101"]})
        broken = self.maintainer.post(f"/api/v1/drafts/{draft}/approve")
        self.assertEqual(broken.status_code, 409)
        self.assertIn("does not load", broken.json()["error"])

    def test_approval_never_replaces_a_case_file(self):
        draft = self.author.get(f"/api/v1/drafts/{self.drafts[0]}").json()
        self.github.files[f"cases/{draft['case_id']}.json"] = "{}"
        self.addCleanup(self.github.files.pop, f"cases/{draft['case_id']}.json")
        self.author.put(f"/api/v1/drafts/{self.drafts[0]}", json=FILL)
        refused = self.maintainer.post(f"/api/v1/drafts/{self.drafts[0]}/approve")
        self.assertEqual(refused.status_code, 502)
        self.assertIn("already exists", refused.json()["error"])
        self.assertEqual(self.author.get(f"/api/v1/drafts/{self.drafts[0]}").json()["status"],
                         "draft")

    def test_a_held_draft_can_be_rejected_but_not_edited(self):
        self.team.owner("UPDATE draft_cases SET status = 'redaction_pending', body = NULL "
                        "WHERE draft_id = %s", (self.drafts[1],))
        self.assertEqual(self.author.put(f"/api/v1/drafts/{self.drafts[1]}", json=FILL)
                         .status_code, 409)
        self.assertEqual(self.author.post(f"/api/v1/drafts/{self.drafts[1]}/reject",
                                          json={"reason": "held too long"}).status_code, 200)

    def webhook(self, payload, secret=SECRET, event="pull_request"):
        from evalservice.drafts import signature
        raw = json.dumps(payload).encode()
        headers = {"X-GitHub-Event": event, "Content-Type": "application/json"}
        if secret:
            headers["X-Hub-Signature-256"] = signature(secret, raw)
        return self.team.client().post("/api/v1/github/webhook", content=raw, headers=headers)

    def closed(self, draft, merged=True, repository="o/cases", installation=22):
        return {"action": "closed", "installation": {"id": installation},
                "repository": {"full_name": repository},
                "pull_request": {"number": draft["pr_number"], "merged": merged,
                                 "head": {"ref": f"draft/{draft['draft_id']}"}}}

    def status(self, draft):
        return self.author.get(f"/api/v1/drafts/{draft['draft_id']}").json()["status"]

    def test_the_signed_webhook_marks_a_merged_draft(self):
        draft = self.approved()
        for refused in (self.webhook(self.closed(draft), secret=None),
                        self.webhook(self.closed(draft), secret="wrong-secret-0123456789"),
                        self.webhook(self.closed(draft, installation=99))):
            self.assertEqual(refused.status_code, 401)
        self.assertEqual(self.status(draft), "proposed", "nothing changes before a valid signature")
        self.assertEqual(self.webhook(self.closed(draft, repository="o/other")).status_code, 204)
        self.assertEqual(self.webhook({"zen": "hi"}, event="ping").status_code, 204)
        self.assertEqual(self.status(draft), "proposed")
        merges = self.actions().count("draft.merge")
        self.assertEqual(self.webhook(self.closed(draft)).status_code, 204)
        self.assertEqual(self.status(draft), "merged")
        row = self.team.owner("SELECT actor, action FROM audit_events WHERE tenant_id = 'acme' "
                              "ORDER BY seq DESC LIMIT 1")[0]
        self.assertEqual((row["actor"], row["action"]), ("github:webhook", "draft.merge"))
        self.assertEqual(self.webhook(self.closed(draft)).status_code, 204, "a repeat is ignored")
        self.assertEqual(self.actions().count("draft.merge"), merges + 1)

    def test_sync_asks_github_and_a_closed_pull_request_rejects_the_draft(self):
        draft = self.approved()
        still = self.author.post(f"/api/v1/drafts/{draft['draft_id']}/sync")
        self.assertEqual(still.json()["status"], "proposed", "still open")
        self.github.pull_states[draft["pr_number"]] = {"state": "closed", "merged": False}
        closed = self.author.post(f"/api/v1/drafts/{draft['draft_id']}/sync").json()
        self.assertEqual((closed["status"], closed["reason"]),
                         ("rejected", "the pull request was closed without merging"))
        self.assertEqual(self.actions()[-1], "draft.close")
        self.assertEqual(self.author.post(f"/api/v1/drafts/{self.drafts[1]}/sync").status_code,
                         409, "only a proposed draft has a pull request")

    def test_pl21_r5_a_merged_draft_is_still_not_graded_by_the_service(self):
        """Merging adds the case to the repository; the service grades it only when an
        evaluation is posted with it, like any other case."""
        draft = self.approved()
        self.webhook(self.closed(draft))
        self.assertEqual(self.team.owner("SELECT count(*) AS n FROM run_results WHERE "
                                         "case_id = %s", (draft["case_id"],))[0]["n"], 0)
