"""M3.1 personal data redaction (PL19): the pattern pass, the model pass, and tenant settings.

The pattern pass is standard library only, so its tests always run. The model tests need
requirements-service.txt with the pinned spaCy model; the settings tests also need
EVALS_TEST_DATABASE_URL.
"""
import json
import unittest
from importlib.util import find_spec

from evalservice.traces import redact as r

from .helpers import ROOT
from .test_service import NEEDS_DB, TempDatabase

FIXTURES = ROOT / "tests" / "fixtures" / "traces"
PLANTED = json.loads((FIXTURES / "planted.json").read_text(encoding="utf-8"))
NAMES = json.loads((FIXTURES / "names.json").read_text(encoding="utf-8"))
DOMAIN = json.loads((FIXTURES / "domain_terms.json").read_text(encoding="utf-8"))
HAS_MODEL = bool(find_spec("presidio_analyzer") and find_spec("en_core_web_sm"))
NEEDS_MODEL = unittest.skipUnless(HAS_MODEL, "needs requirements-service.txt (Presidio, spaCy)")
PATTERNS_ONLY = r.Rules(patterns_only=True)


def value(entry):
    return entry.get("value") or "".join(entry["parts"])


def planted_text(entry, replace_with=None):
    inner = value(entry) if replace_with is None else replace_with
    return f"Before {entry.get('context', '{}').format(inner)} after."


class FakeModel:
    """Stands in for model.NerModel: finds the given words, as PERSON."""
    version = "fake 1"

    def __init__(self, *words, fail=False):
        self.words, self.fail, self.seen = words, fail, []

    def find(self, text):
        self.seen.append(text)
        if self.fail:
            raise RuntimeError("model crashed")
        spans = []
        for word in self.words:
            at = text.find(word)
            while at != -1:
                spans.append((at, at + len(word), "PERSON"))
                at = text.find(word, at + 1)
        return spans


class PatternPass(unittest.TestCase):

    def test_pl19_t1_every_planted_value_is_replaced_by_its_typed_placeholder(self):
        for entry in PLANTED["planted"]:
            with self.subTest(type=entry["type"], value=value(entry)[:30]):
                out, report = r.redact_draft({"text": planted_text(entry)}, PATTERNS_ONLY)
                self.assertEqual(out["text"], planted_text(entry, f"<{entry['type']}_1>"))
                self.assertEqual([c["type"] for c in report["counts"]], [entry["type"]])

    def test_pl19_t1_all_values_in_one_draft_leave_none_behind(self):
        text = " | ".join(planted_text(e) for e in PLANTED["planted"])
        out, _ = r.redact_draft({"text": text}, PATTERNS_ONLY)
        for entry in PLANTED["planted"]:
            self.assertNotIn(value(entry), out["text"], entry["type"])

    def test_pl19_t2_disk_ids_and_ordinary_text_survive(self):
        for text in PLANTED["keep"]:
            with self.subTest(text=text):
                out, report = r.redact_draft({"text": f"Before {text} after."}, PATTERNS_ONLY)
                self.assertEqual(out["text"], f"Before {text} after.")
                self.assertEqual(report["counts"], [])

    def test_pl19_r2_one_value_one_placeholder_across_the_draft(self):
        draft = {"request": "Mail ann@example.com and bob@example.com.",
                 "response_text": "Sent to ann@example.com.",
                 "tool_calls": [{"name": "notify_owner", "arguments": {"to": "bob@example.com"}}]}
        out, report = r.redact_draft(draft, PATTERNS_ONLY)
        self.assertEqual(out["request"], "Mail <EMAIL_1> and <EMAIL_2>.")
        self.assertEqual(out["response_text"], "Sent to <EMAIL_1>.")
        self.assertEqual(out["tool_calls"][0]["arguments"]["to"], "<EMAIL_2>")
        self.assertEqual(report["counts"], [{"pass": "pattern", "type": "EMAIL", "count": 4}])

    def test_pl19_r3_the_report_holds_no_value(self):
        text = " ".join(planted_text(e) for e in PLANTED["planted"])
        _, report = r.redact_draft({"text": text}, PATTERNS_ONLY)
        dumped = json.dumps(report)
        for entry in PLANTED["planted"]:
            self.assertNotIn(value(entry), dumped)
        self.assertEqual(set(report), {"patterns_only", "model_version", "counts"})

    def test_pl21_t1_tool_names_and_keys_stay_byte_for_byte(self):
        odd = "send_to ops@corp.example"   # a tool name that looks like an email address
        draft = {"tool_calls": [{"name": odd, "arguments": {"ops@corp.example": "x"}}],
                 "response_text": f"I called {odd}."}
        out, _ = r.redact_draft(draft, PATTERNS_ONLY)
        self.assertEqual(out["tool_calls"][0]["name"], odd)
        self.assertEqual(list(out["tool_calls"][0]["arguments"]), ["ops@corp.example"])
        self.assertEqual(out["response_text"], f"I called {odd}.")

    def test_resource_ids_keep_their_shape_and_one_placeholder_everywhere(self):
        arn = "arn:aws:ec2:us-east-1:123456789012:volume/vol-0abc123"
        draft = {"inventory": [{"id": arn, "owner": "ops"}],
                 "tool_calls": [{"name": "create_snapshot", "arguments": {"disk": arn}}],
                 "response_text": f"Snapshot of {arn} is done; account 123456789012 owns it."}
        out, _ = r.redact_draft(draft, PATTERNS_ONLY)
        kept = "arn:aws:ec2:us-east-1:<ACCOUNT_ID_1>:volume/vol-0abc123"
        self.assertEqual(out["inventory"][0]["id"], kept)
        self.assertEqual(out["tool_calls"][0]["arguments"]["disk"], kept)
        self.assertEqual(out["response_text"],
                         f"Snapshot of {kept} is done; account <ACCOUNT_ID_1> owns it.")

    def test_one_placeholder_map_for_every_run_of_a_draft(self):
        """A draft with several runs (trials) shares one map, so C9 sees no false drift."""
        draft = {"request": "Clean up for ann@example.com",
                 "runs": [{"run_id": "t1", "response_text": "Told ann@example.com and bob@example.com."},
                          {"run_id": "t2", "response_text": "Told bob@example.com and ann@example.com."}]}
        out, _ = r.redact_draft(draft, PATTERNS_ONLY)
        self.assertEqual([run["response_text"] for run in out["runs"]],
                         ["Told <EMAIL_1> and <EMAIL_2>.", "Told <EMAIL_2> and <EMAIL_1>."])

    def test_pl19_r4_vocabulary_protects_itself_not_what_contains_it(self):
        rules = r.Rules(allow_terms=("acme-prod",), patterns_only=True)
        out, _ = r.redact_draft({"t": "dev@corp.example and ops@acme-prod.example; dev, acme-prod, "
                                      "Forbidden on disk-101 in eu-west-1."}, rules)
        self.assertEqual(out["t"], "<EMAIL_1> and <EMAIL_2>; dev, acme-prod, "
                                   "Forbidden on disk-101 in eu-west-1.")

    def test_hostile_input_stays_fast(self):
        """Every built-in repeat is bounded: no input makes a pattern rescan the text."""
        import time
        n = 50_000
        for name, text in {"a.": "a." * (n // 2), "1.": "1." * (n // 2), "12-": "12-" * (n // 3),
                           "a@b.": "a@b." * (n // 4), "1:": "1:" * (n // 2), "aA1": "aA1+/" * (n // 5),
                           "pem": "-----BEGIN PRIVATE KEY-----x" * (n // 28)}.items():
            with self.subTest(input=name):
                start = time.perf_counter()
                r.redact_draft({"t": text}, PATTERNS_ONLY)
                self.assertLess(time.perf_counter() - start, 5.0)

    def test_pl19_r4_tenant_terms_win_over_patterns(self):
        rules = r.Rules(allow_terms=("support@acme.example",), patterns_only=True)
        out, _ = r.redact_draft({"t": "Write to support@acme.example, not ann@acme.example."},
                                rules)
        self.assertEqual(out["t"], "Write to support@acme.example, not <EMAIL_1>.")

    def test_pl19_r5_a_tenant_pattern_is_applied(self):
        rules = r.Rules.from_settings({"patterns": [{"type": "TICKET", "pattern": r"OPS-\d{4}"}],
                                       "patterns_only": True})
        out, report = r.redact_draft({"t": "See OPS-1234 and OPS-1234."}, rules)
        self.assertEqual(out["t"], "See <TICKET_1> and <TICKET_1>.")
        self.assertEqual(report["counts"], [{"pass": "pattern", "type": "TICKET", "count": 2}])

    def test_pl19_r5_unsafe_tenant_patterns_are_refused(self):
        for type_, pattern in (("BAD", r"(a+)+$"), ("BAD", r"(\w*)*x"), ("BAD", r"ab(a)\1"),
                               ("BAD", r"x*"), ("BAD", "OPS-("), ("lower", "OPS"), ("BAD", "x" * 201),
                               ("BAD", r"OPS-\d+"), ("BAD", r"OPS-\d{4,}"), ("BAD", r"OPS-\d{1,500}"),
                               ("BAD", r"OPS(-\d){1,3}"), ("BAD", r"\w{2,9}x"), ("BAD", r"OPS-\w*x"),
                               ("BAD", r"OP(?P<a>x)(?P=a)")):
            with self.subTest(pattern=pattern[:20]), self.assertRaises(ValueError):
                r.tenant_pattern(type_, pattern)
        for pattern in (r"OPS-\d{4}", r"corp-[a-z]{2,20}", r"EMP#[0-9]{6}", r"ab[+*]{1,3}"):
            with self.subTest(good=pattern):
                r.tenant_pattern("OK", pattern)


class ModelPass(unittest.TestCase):
    """The rules of the merge, with a fake model: these need no packages."""

    def test_pl19_r6_the_model_adds_redactions_after_the_patterns(self):
        model = FakeModel("Maria")
        out, report = r.redact_draft({"t": "Maria wrote from maria@example.com."}, r.Rules(), model)
        self.assertEqual(out["t"], "<PERSON_1> wrote from <EMAIL_1>.")
        self.assertEqual(model.seen, ["Maria wrote from <EMAIL_1>."], "it sees redacted text")
        self.assertEqual(report["model_version"], "fake 1")
        self.assertEqual({(c["pass"], c["type"]) for c in report["counts"]},
                         {("model", "PERSON"), ("pattern", "EMAIL")})

    def test_pl19_t4_the_model_never_undoes_a_pattern_or_the_allow_list(self):
        model = FakeModel("EMAIL_1", "<EMAIL", "disk-101", "list_disks", "acme-prod")
        draft = {"t": "maria@example.com: disk-101 via list_disks in acme-prod.",
                 "tool_calls": [{"name": "list_disks"}]}
        out, report = r.redact_draft(draft, r.Rules(allow_terms=("acme-prod",)), model)
        self.assertEqual(out["t"], "<EMAIL_1>: disk-101 via list_disks in acme-prod.")
        self.assertNotIn("model", {c["pass"] for c in report["counts"]})

    def test_pl19_t5_the_same_input_gives_a_byte_identical_draft(self):
        draft = {"t": "Maria at 10.0.0.1 and Maria again", "u": ["Maria", "ann@example.com"]}
        first = r.redact_draft(draft, r.Rules(), FakeModel("Maria"))
        second = r.redact_draft(draft, r.Rules(), FakeModel("Maria"))
        self.assertEqual(json.dumps(first), json.dumps(second))

    def test_pl19_t6_without_the_model_nothing_comes_back(self):
        with self.assertRaises(r.RedactionPending):
            r.redact_draft({"t": "Maria"}, r.Rules(), None)
        with self.assertRaises(r.RedactionPending) as raised:
            r.redact_draft({"t": "Maria"}, r.Rules(), FakeModel(fail=True))
        self.assertNotIn("Maria", str(raised.exception))

    def test_pl19_r8_patterns_only_mode_skips_the_model_on_purpose(self):
        model = FakeModel("Maria")
        out, report = r.redact_draft({"t": "Maria"}, PATTERNS_ONLY, model)
        self.assertEqual((out["t"], model.seen), ("Maria", []))
        self.assertEqual((report["patterns_only"], report["model_version"]), (True, None))


@NEEDS_MODEL
class RealModel(unittest.TestCase):
    """PL19.T3 with the pinned model: Presidio and spaCy en_core_web_sm."""

    @classmethod
    def setUpClass(cls):
        from evalservice.traces import model
        cls.model = model.load()

    def test_pl19_t3_planted_names_and_places_are_removed(self):
        for sentence in NAMES["sentences"]:
            with self.subTest(text=sentence["text"][:40]):
                out, report = r.redact_draft({"t": sentence["text"]}, r.Rules(), self.model)
                for planted in sentence["planted"]:
                    self.assertNotIn(planted, out["t"])
                if "disk-10" in sentence["text"]:
                    self.assertIn("disk-10", out["t"])
                self.assertIn("en_core_web_sm 3.8.0", report["model_version"])

    def test_pl19_t5_the_real_model_gives_the_same_draft_twice(self):
        draft = {"t": " ".join(s["text"] for s in NAMES["sentences"])}
        first = r.redact_draft(draft, r.Rules(), self.model)
        self.model._cache.clear()
        second = r.redact_draft(draft, r.Rules(), self.model)
        self.assertEqual(json.dumps(first), json.dumps(second))

    def test_pl19_t4_disk_ids_and_tool_names_survive_the_real_model(self):
        draft = {"t": "Maria Gonzalez ran list_disks and estimate_savings on disk-101 in London.",
                 "tool_calls": [{"name": "list_disks"}, {"name": "estimate_savings"}]}
        out, _ = r.redact_draft(draft, r.Rules(), self.model)
        for kept in ("list_disks", "estimate_savings", "disk-101"):
            self.assertIn(kept, out["t"])

    def test_pl19_t4_the_real_model_leaves_every_placeholder_whole(self):
        text = " ".join(planted_text(e) for e in PLANTED["planted"]) + \
            " Maria Gonzalez in London wrote to ann@example.com."
        out, report = r.redact_draft({"t": text}, r.Rules(), self.model)
        after_patterns, _ = r.redact_draft({"t": text}, PATTERNS_ONLY)
        import re
        for placeholder in set(re.findall(r"<[A-Z][A-Z0-9_]*_\d+>", after_patterns["t"])):
            self.assertEqual(out["t"].count(placeholder), after_patterns["t"].count(placeholder))
        self.assertNotIn("<<", out["t"])
        self.assertIn("model", {c["pass"] for c in report["counts"]})

    def test_domain_words_survive_the_real_model(self):
        for word in DOMAIN["words"]:
            for template in DOMAIN["templates"]:
                with self.subTest(word=word, template=template):
                    text = template.replace("{}", word)
                    out, report = r.redact_draft({"t": text}, r.Rules(), self.model)
                    self.assertEqual(out["t"], text)

    def test_pl19_r7_a_missing_or_unpinned_model_is_unavailable_never_downloaded(self):
        import importlib.metadata
        from unittest import mock

        import spacy

        from evalservice.traces import model
        with mock.patch.object(spacy.util, "is_package", return_value=False), \
                mock.patch("spacy.cli.download") as download:
            with self.assertRaises(model.ModelUnavailable):
                model._build()
            download.assert_not_called()
        real = importlib.metadata.version
        with mock.patch.object(importlib.metadata, "version",
                               lambda name: "3.7.1" if name == model.MODEL else real(name)):
            with self.assertRaisesRegex(model.ModelUnavailable, "not the pinned"):
                model._build()


@NEEDS_DB
class TenantSettings(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from .test_team import Team
        cls.team = Team(cls)
        cls.admin = cls.team.member("redaction-admin", "acme", "admin")
        cls.other = cls.team.member("redaction-other", "globex", "admin")

    def test_defaults_then_a_change_that_is_audited(self):
        self.assertEqual(self.admin.get("/api/v1/redaction").json()["patterns_only"], False)
        body = {"patterns_only": True, "allow_terms": ["acme-prod"],
                "patterns": [{"type": "TICKET", "pattern": r"OPS-\d{4}"}]}
        saved = self.admin.put("/api/v1/redaction", json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual({k: saved.json()[k] for k in body}, body)
        self.assertTrue(saved.json()["updated_by"].startswith("user:"))
        [event] = self.admin.get("/api/v1/audit", params={"action": "redaction.set"}).json()
        self.assertEqual(event["target"], "tenant:acme")
        self.assertEqual(self.other.get("/api/v1/redaction").json()["allow_terms"], [],
                         "another tenant keeps its own settings")

    def test_rules_come_from_the_settings(self):
        from evalservice import db, redaction, scoped
        self.admin.put("/api/v1/redaction", json={
            "allow_terms": ["acme-prod"], "patterns": [{"type": "TICKET", "pattern": "OPS-[0-9]{1,6}"}]})
        with db.connect(self.team.database.url) as conn:
            rules = redaction.rules(conn, scoped.cli("acme"))
        out, _ = r.redact_draft({"t": "OPS-77 in acme-prod"}, rules, FakeModel())
        self.assertEqual(out["t"], "<TICKET_1> in acme-prod")

    def test_bad_settings_are_refused(self):
        for body in ({"patterns": [{"type": "BAD", "pattern": "(a+)+"}]},
                     {"patterns": [{"type": "X", "pattern": "a"}, {"type": "X", "pattern": "b"}]},
                     {"allow_terms": [" padded "]}, {"allow_terms": ["x" * 101]},
                     {"surprise": True}):
            with self.subTest(body=body):
                self.assertEqual(self.admin.put("/api/v1/redaction", json=body).status_code, 400)


if __name__ == "__main__":
    unittest.main()
