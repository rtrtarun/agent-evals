"""Pull-request comments (PL24): rendering, escaping, create-then-update, forks and 403."""
import io
import json
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from evalsuite import ci, pr_comment

from .helpers import ROOT

RESULT = {"summary": {"verdicts": {"PASS": 3, "BORDERLINE": 1, "FAIL": 2}},
          "label_mismatches": []}


class FakeGitHub:
    """Enough of the issue-comments API for upsert; records every request."""

    def __init__(self, status=None, comments=None):
        self.status, self.comments, self.calls, self.next_id = status, list(comments or []), [], 100

    def __call__(self, request, timeout=None):
        method, url = request.get_method(), request.full_url
        self.calls.append((method, url, request.headers.get("Authorization")))
        if self.status:
            raise urllib.error.HTTPError(url, self.status, "denied", {}, io.BytesIO(b"{}"))
        body = json.loads(request.data) if request.data else None
        if method == "GET":
            page = int(url.rsplit("page=", 1)[1])
            reply = self.comments[(page - 1) * 100:page * 100]
        elif method == "POST":
            self.next_id += 1
            reply = {"id": self.next_id, "body": body["body"]}
            self.comments.append(reply)
        else:  # PATCH
            target = int(url.rsplit("/", 1)[1])
            reply = next(c for c in self.comments if c["id"] == target)
            reply["body"] = body["body"]
        return io.BytesIO(json.dumps(reply).encode())


class Render(unittest.TestCase):
    def test_counts_marker_and_link(self):
        body = pr_comment.render(RESULT, None, "https://example.test/run/1")
        self.assertTrue(body.startswith(pr_comment.MARKER))
        self.assertIn("| 3 | 1 | 2 | 0 |", body)
        self.assertIn("(https://example.test/run/1)", body)

    def test_comparison_classes(self):
        comparison = {"base": "v1", "new": "v2", "regressions": [{"case_id": "a_b"}],
                      "improvements": [], "acceptable_variations": [{"case_id": "c"}]}
        body = pr_comment.render(RESULT, comparison)
        self.assertIn("Regressions: a\\_b", body)
        self.assertIn("Improvements: none", body)
        self.assertIn("Acceptable variations: c", body)

    def test_hostile_text_is_escaped(self):  # PL24.R5
        hostile = "<img src=x onerror=alert(1)> `code` [x](javascript:y) @team #1 | **b**\nline"
        result = dict(RESULT, label_mismatches=[{"case_id": hostile, "version": "v1",
                                                 "run_id": "r", "label": "PASS",
                                                 "verdict": "FAIL"}])
        body = pr_comment.render(result)
        for raw in ("<img", "`code`", "[x](", "@team", "#1", "**b**", "\nline"):
            self.assertNotIn(raw, body)
        self.assertIn("&lt;img", body)
        self.assertEqual(body.count(pr_comment.MARKER), 1)

    def test_cut_below_the_limit(self):
        many = [{"case_id": "c" * 50, "version": "v", "run_id": str(i), "label": "PASS",
                 "verdict": "FAIL"} for i in range(2000)]
        body = pr_comment.render(dict(RESULT, label_mismatches=many))
        self.assertLessEqual(len(body), pr_comment.LIMIT)
        self.assertIn("Cut to fit", body)
        self.assertTrue(body.startswith(pr_comment.MARKER))


class Upsert(unittest.TestCase):
    def test_create_then_update_never_two(self):  # PL24.R2
        github = FakeGitHub(comments=[{"id": 7, "body": "someone else"}])
        self.assertEqual(pr_comment.upsert(f"{pr_comment.MARKER}\nfirst", "o/r", 5, "t",
                                           opener=github), ("created", 101))
        self.assertEqual(pr_comment.upsert(f"{pr_comment.MARKER}\nsecond", "o/r", 5, "t",
                                           opener=github), ("updated", 101))
        ours = [c for c in github.comments if pr_comment.MARKER in c["body"]]
        self.assertEqual(len(ours), 1)
        self.assertIn("second", ours[0]["body"])
        self.assertEqual(github.calls[0][2], "Bearer t")

    def test_finds_marker_past_the_first_page(self):
        old = [{"id": i, "body": "x"} for i in range(150)] + [{"id": 999, "body": pr_comment.MARKER}]
        github = FakeGitHub(comments=old)
        self.assertEqual(pr_comment.upsert(pr_comment.MARKER, "o/r", 5, "t", opener=github)[0],
                         "updated")

    def test_http_error_raises_comment_error(self):
        with self.assertRaises(pr_comment.CommentError):
            pr_comment.upsert("b", "o/r", 5, "t", opener=FakeGitHub(status=403))


class FromTheAction(unittest.TestCase):
    def run_ci(self, github, head="o/r", event_name="pull_request", **extra):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        tmp = Path(holder.name)
        event = tmp / "event.json"
        event.write_text(json.dumps({"pull_request": {
            "number": 12, "head": {"repo": {"full_name": head}},
            "base": {"repo": {"full_name": "o/r"}}}}), encoding="utf-8")
        env = {"EVALS_CASES": str(ROOT / "cases"), "EVALS_OUT": str(tmp / "out"),
               "GITHUB_OUTPUT": str(tmp / "output"), "EVALS_COMMENT": "true",
               "GITHUB_EVENT_NAME": event_name, "GITHUB_EVENT_PATH": str(event),
               "GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "GITHUB_RUN_ID": "9", **extra}
        with redirect_stdout(StringIO()) as printed:
            code = ci.main(env, opener=github)
        return code, printed.getvalue(), (tmp / "output").read_text(encoding="utf-8")

    def test_posts_once_and_updates(self):
        github = FakeGitHub()
        code, printed, _ = self.run_ci(github)
        self.assertEqual(code, 0)
        self.assertIn("comment created", printed)
        self.assertIn("comment updated", self.run_ci(github)[1])
        self.assertEqual(len(github.comments), 1)
        self.assertIn("https://github.com/o/r/actions/runs/9", github.comments[0]["body"])

    def test_403_warns_and_keeps_the_result(self):  # PL24.R3, PL24.T2
        _, _, plain_output = self.run_ci(FakeGitHub(), EVALS_COMMENT="false")
        code, printed, output = self.run_ci(FakeGitHub(status=403))
        self.assertEqual(code, 0)
        self.assertIn("::warning::", printed)
        self.assertIn("pull-requests: write", printed)
        self.assertEqual(output, plain_output)

    def test_fork_skips(self):  # PL24.R4
        github = FakeGitHub()
        code, printed, _ = self.run_ci(github, head="someone/fork")
        self.assertEqual(code, 0)
        self.assertIn("fork", printed)
        self.assertEqual(github.calls, [])

    def test_not_a_pull_request_skips(self):
        github = FakeGitHub()
        self.assertIn("not a pull request", self.run_ci(github, event_name="push")[1])
        self.assertEqual(github.calls, [])

    def test_off_by_default(self):
        github = FakeGitHub()
        self.run_ci(github, EVALS_COMMENT="")
        self.assertEqual(github.calls, [])


if __name__ == "__main__":
    unittest.main()
