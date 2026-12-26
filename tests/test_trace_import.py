"""M3.2 Trace import (PL21): sources, the mapper, redaction before storage, and the job.

The sources and the mapper are standard library only, so their tests always run. The
Langfuse client tests need httpx (requirements-service.txt); the storage and job tests
also need EVALS_TEST_DATABASE_URL.
"""
import json
import socket
import unittest
from dataclasses import replace
from importlib.util import find_spec

from evalservice.traces import mapper
from evalservice.traces import redact as r
from evalservice.traces.record import Message, SourceError, ToolSpan, TraceRecord
from evalservice.traces.sources import otlp, run_export
from evalservice.traces.sources import langfuse as lf

from .helpers import ROOT
from .test_redaction import NAMES, NEEDS_MODEL, PLANTED, FakeModel, planted_text, value
from .test_service import NEEDS_DB, TempDatabase

FIXTURES = ROOT / "tests" / "fixtures" / "traces"
EXPECTED = json.loads((FIXTURES / "one_trace.expected.json").read_text(encoding="utf-8"))
NEEDS_HTTPX = unittest.skipUnless(find_spec("httpx"), "needs requirements-service.txt (httpx)")
PATTERNS_ONLY = r.Rules(patterns_only=True)


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def langfuse_record():
    observations = fixture("one_trace.langfuse.json")["observations"]
    return lf.to_record(observations[0]["traceId"], observations)


PRICES = {"model-x": {"input": 2.0, "output": 10.0}}   # USD per million tokens (PL15)


def every_source():
    """(source kind, record) for the same trace in every format."""
    return ([("run_export", x) for x in run_export.parse(fixture("one_trace.run_export.json"))]
            + [("otlp", x) for x in otlp.parse(fixture("one_trace.otlp.json"))]
            + [("langfuse", langfuse_record())])


def distinct():
    """Every source's record, with distinct ids: the run export and Langfuse fixtures share
    one trace id, which import_records would rightly store once per source kind."""
    return [replace(x, trace_id=f"{kind}-{x.trace_id}") for kind, x in every_source()]


def seed_drafts(url, tenant):
    """Import the one-trace fixtures into a tenant as four drafts (the fake model), and
    return them as {draft_id, case_id, trace_ref}, in trace_ref order."""
    from evalservice import db, scoped
    from evalservice.imports import import_records
    with db.connect(url) as conn:
        ctx = scoped.cli(tenant)
        import_records(conn, ctx, "otlp", distinct(), load_model=fake_model)
        return scoped.rows(conn, ctx, "SELECT draft_id, body->>'case_id' AS case_id, trace_ref "
                           "FROM draft_cases WHERE tenant_id = %s ORDER BY trace_ref", (tenant,))


def strings(value):
    """Every string in a nested value, keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from strings(item)


class Mapping(unittest.TestCase):

    def test_pl21_r8_every_source_maps_to_the_same_draft(self):
        seen = set()
        for kind, record in every_source():
            with self.subTest(kind=kind, trace=record.trace_id):
                draft, confirm = mapper.to_draft(record, kind, PRICES)
                self.assertRegex(draft.pop("case_id"), r"^trace_[0-9a-f]{16}$")
                tags = draft.pop("tags", None)
                self.assertEqual(draft, EXPECTED["draft"])
                self.assertEqual([c["field"] for c in confirm], EXPECTED["to_confirm"])
                # GenAI has no tag attribute; the others carry the trace's tags
                self.assertIn(tags, (None, ["eval", "version:agent-v7"]))
                seen.add(kind)
        self.assertEqual(seen, {"run_export", "otlp", "langfuse"})

    def test_pl21_r2_mapping_rules(self):
        record = TraceRecord("t1", (Message("system", "rules"), Message("user", "first"),
                                    Message("assistant", "middle"), Message("user", "second"),
                                    Message("assistant", "last")),
                             (ToolSpan("b_tool", {"x": 1}), ToolSpan("a_tool", "raw text")),
                             ("version:v9",), "v1")
        draft, _ = mapper.to_draft(record, "run_export")
        run = draft["runs"][0]
        self.assertEqual((draft["request"], run["response_text"], run["version"]),
                         ("first", "last", "v9"), "a version: tag wins over the field")
        self.assertEqual([c["name"] for c in run["tool_calls"]], ["b_tool", "a_tool"])
        self.assertEqual(run["tool_calls"][1]["arguments"], {"input": "raw text"})

    def test_pl21_r4_a_draft_is_unlabelled_and_says_what_to_confirm(self):
        draft, confirm = mapper.to_draft(TraceRecord("t2"), "otlp")
        self.assertNotIn("expected_label", draft["runs"][0])
        self.assertIsNone(draft["request_type"])
        self.assertEqual(draft["runs"][0]["version"], "unknown")
        self.assertEqual([c["field"] for c in confirm],
                         ["request", "request_type", "expectations", "expected_label",
                          "inventory", "response_text", "version"])
        for item in confirm:
            self.assertEqual(item["reason"], mapper.REASONS[item["field"]])

    def test_pl21_t1_an_unknown_tool_name_is_kept_exactly(self):
        for name in ("notify_owner_v2", "Delete-Disk ", "rm -rf", "ツール"):
            record = TraceRecord("t3", (Message("user", "go"),), (ToolSpan(name, {}),))
            draft, _ = mapper.to_draft(record, "run_export")
            body, _ = r.redact_draft(draft, PATTERNS_ONLY)
            self.assertEqual(body["runs"][0]["tool_calls"][0]["name"], name)
        _, confirm = mapper.to_draft(TraceRecord("t4", tool_spans=(ToolSpan(None),)), "otlp")
        self.assertIn("tool_name", [c["field"] for c in confirm])

    def test_inventory_comes_from_tool_results_first_seen_wins(self):
        spans = (ToolSpan("list_disks", result={"page": {"disks": [
                     {"disk_id": "disk-1", "state": "unattached", "secret": "dropped"}]}}),
                 ToolSpan("describe", result={"disk_id": "disk-1", "state": "attached"}),
                 ToolSpan("failed", status="error", result={"disk_id": "disk-9"}))
        self.assertEqual(mapper.inventory(spans), [{"disk_id": "disk-1", "state": "unattached"}])

    def test_disk_fields_match_the_case_model(self):
        from evalsuite.models import Disk
        self.assertEqual(mapper.DISK_FIELDS, tuple(Disk.__dataclass_fields__))

    def test_review_point_1_cloud_resource_ids_keep_their_shape(self):
        """Checks read disk ids in text only as disk-N (evalsuite/text.py). A draft keeps a
        cloud volume id as it is, and asks the reviewer to confirm the inventory ids."""
        record = TraceRecord("t5", (Message("user", "delete vol-0abc123def4567890"),), (
            ToolSpan("list_disks", result=[{"disk_id": "vol-0abc123def4567890"},
                                           {"disk_id": "disk-101"}]),))
        draft, confirm = mapper.to_draft(record, "run_export")
        body, _ = r.redact_draft(draft, PATTERNS_ONLY)
        self.assertEqual([d["disk_id"] for d in body["inventory"]],
                         ["vol-0abc123def4567890", "disk-101"])
        self.assertEqual(body["request"], "delete vol-0abc123def4567890")
        self.assertIn("inventory_ids", [c["field"] for c in confirm])
        _, plain = mapper.to_draft(TraceRecord("t6", tool_spans=(
            ToolSpan("list_disks", result=[{"disk_id": "disk-101"}]),)), "run_export")
        self.assertNotIn("inventory_ids", [c["field"] for c in plain])

    def test_review_point_3_one_placeholder_for_a_value_everywhere_in_the_draft(self):
        mail = "ops.lead@example.com"
        record = TraceRecord("t7", (Message("user", f"mail {mail}"),
                                    Message("assistant", f"sent to {mail}")),
                             (ToolSpan("notify", {"to": mail}, result={"ok": mail},
                                       status="error", error=f"bounced {mail}"),),
                             (f"owner:{mail}",))
        draft, _ = mapper.to_draft(record, "run_export")
        body, report = r.redact_draft(draft, PATTERNS_ONLY)
        text = json.dumps(body)
        self.assertNotIn(mail, text)
        self.assertEqual(text.count("<EMAIL_1>"), 6)
        self.assertNotIn("<EMAIL_2>", text)
        self.assertEqual([(c["pass"], c["type"], c["count"]) for c in report["counts"]],
                         [("pattern", "EMAIL", 6)])

    @NEEDS_MODEL
    def test_review_point_3_the_real_model_changes_only_the_personal_data(self):
        """Both passes on the shared fixture: only the email changes. Tool names, disk ids,
        the region, error names and amounts are left as they were."""
        from evalservice.traces import model
        mail = "ops.lead@example.com"
        want = json.loads(json.dumps(EXPECTED["draft"]).replace(mail, "<EMAIL_1>"))
        for kind, record in every_source():
            with self.subTest(kind=kind):
                draft, _ = mapper.to_draft(record, kind, PRICES)
                body, report = r.redact_draft(draft, r.Rules(), model.load())
                body.pop("case_id")
                body.pop("tags", None)
                self.assertEqual(body, want)
                self.assertEqual([(c["pass"], c["type"]) for c in report["counts"]],
                                 [("pattern", "EMAIL")])

    def test_case_ids_and_trace_refs_name_no_trace_text(self):
        from evalservice.imports import trace_ref
        self.assertEqual(trace_ref("4bf92f3577b34da6a3ce929d0e0e4736"),
                         "4bf92f3577b34da6a3ce929d0e0e4736")
        for unsafe in ("ann@example.com", "a b", "x" * 129, "", "sha256:abc", "-lead"):
            self.assertRegex(trace_ref(unsafe), r"^sha256:[0-9a-f]{64}$")
        self.assertNotIn("ann", mapper.case_id("otlp", "ann@example.com"))


class Sources(unittest.TestCase):

    def test_otlp_genai_conventions(self):
        self.assertEqual(otlp.GENAI_VERSION, "semantic-conventions-genai v0.1.0")
        genai = otlp.parse(fixture("one_trace.otlp.json"))[0]
        self.assertEqual(genai.trace_id, "0af7651916cd43dd8448eb211c80319c")
        self.assertEqual([s.name for s in genai.tool_spans],
                         ["list_disks", "delete_disk", "notify_owner_v2"], "start-time order")
        self.assertEqual(genai.tool_spans[1].result, {"deleted": "disk-101"}, "value unwrapped")
        self.assertEqual((genai.tool_spans[2].status, genai.tool_spans[2].error),
                         ("error", "PermissionDenied"))
        self.assertEqual(genai.version, "agent-v7", "gen_ai.agent.version before service.version")

    def test_otlp_openinference_conventions(self):
        self.assertEqual(otlp.OPENINFERENCE_VERSION, "openinference-semantic-conventions 0.1.48")
        oi = otlp.parse(fixture("one_trace.otlp.json"))[1]
        self.assertEqual(oi.tags, ("eval", "version:agent-v7"))
        self.assertEqual([m.role for m in oi.messages], ["system", "user", "assistant"])
        self.assertEqual(oi.tool_spans[0].arguments, {"region": "eu-west-1"})
        self.assertEqual(oi.tool_spans[2].error, "PermissionDenied")

    def test_otlp_without_content_gives_an_empty_draft_to_confirm(self):
        document = {"resourceSpans": [{"resource": {"attributes": [
            {"key": "service.version", "value": {"stringValue": "1.4.0"}}]},
            "scopeSpans": [{"spans": [{"traceId": "ab", "startTimeUnixNano": "1",
                                       "attributes": [{"key": "gen_ai.operation.name",
                                                       "value": {"stringValue": "chat"}}]}]}]}]}
        record = otlp.parse(document)[0]
        self.assertEqual((record.messages, record.version), ((), "1.4.0"))
        _, confirm = mapper.to_draft(record, "otlp")
        self.assertIn("request", [c["field"] for c in confirm])

    def test_source_errors_never_quote_the_input(self):
        secret = value(PLANTED["planted"][2])
        bad = [{"format": "agent-evals.run-export/1", "traces": [
                   {"id": "t", "messages": [{"role": secret, "content": "x"}]}]},
               {"format": "agent-evals.run-export/1", "traces": [
                   {"id": "t", "tool_calls": [{"name": "x", "status": secret}]}]},
               {"format": secret},
               {"format": "agent-evals.run-export/1", "traces": [{"id": 1}]}]
        for document in bad:
            with self.assertRaises(SourceError) as caught:
                run_export.parse(document)
            self.assertNotIn(secret, str(caught.exception))
        with self.assertRaises(SourceError) as caught:
            otlp.parse({"resourceSpans": [{"scopeSpans": [{"spans": [{"name": secret}]}]}]})
        self.assertNotIn(secret, str(caught.exception))

    def test_langfuse_observations_map_tools_messages_and_tags(self):
        record = langfuse_record()
        self.assertEqual([s.name for s in record.tool_spans],
                         ["list_disks", "delete_disk", "notify_owner_v2"])
        self.assertEqual(record.tags, ("eval", "version:agent-v7"))
        fallback = lf.to_record("t", [{"type": "SPAN", "isRootObservation": True,
                                       "input": '"hello"', "output": "bye", "release": "r1"}])
        self.assertEqual([(m.role, m.text) for m in fallback.messages],
                         [("user", "hello"), ("assistant", "bye")])
        self.assertEqual(fallback.version, "r1")


def resolver(*addresses):
    def resolve(host, port, family=0, kind=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
    return resolve


PUBLIC = resolver("8.8.8.8")   # any routable address; documentation ranges are not public


class FakeLangfuse:
    """The Langfuse public API over httpx.MockTransport: two traces, paged."""

    def __init__(self, status=200):
        self.requests, self.status = [], status
        trace = fixture("one_trace.langfuse.json")["observations"]
        other = [dict(o, traceId="tr-2", id=f"x-{o['id']}") for o in trace]
        self.traces = {"4bf92f3577b34da6a3ce929d0e0e4736": trace, "tr-2": other}

    def __call__(self, request):
        import httpx
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, text="internal detail ann@example.com")
        query = dict(request.url.params)
        if request.url.path == "/api/public/v3/scores":
            return httpx.Response(200, json={"data": [
                {"name": "user-feedback", "value": 0, "subject": {"kind": "trace", "id": "tr-2"}},
                {"name": "user-feedback", "value": 0,
                 "subject": {"kind": "observation", "id": "o", "traceId": "tr-2"}}],
                "meta": {}})
        if query.get("isRootObservation") == "true":
            roots = [obs for obs in (t[0] for t in self.traces.values())]
            ids = None
            for condition in json.loads(query["filter"]):
                if condition["column"] == "traceId":
                    ids = condition["value"]
            roots = [o for o in roots if ids is None or o["traceId"] in ids]
            first = query.get("cursor") is None
            page = roots[:1] if first else roots[1:]
            return httpx.Response(200, json={"data": page,
                                             "meta": {"cursor": "next"} if first else {}})
        observations = self.traces[query["traceId"]]
        if query.get("cursor") is None:
            return httpx.Response(200, json={"data": observations[:2], "meta": {"cursor": "p2"}})
        return httpx.Response(200, json={"data": observations[2:], "meta": {}})


@NEEDS_HTTPX
class LangfuseClient(unittest.TestCase):

    def source(self, fake, **options):
        import httpx
        http = httpx.Client(transport=httpx.MockTransport(fake))
        self.addCleanup(http.close)
        return lf.LangfuseSource("https://langfuse.example.com", "pk-lf-1", "sk-lf-2", http=http,
                                 resolve=options.pop("resolve", PUBLIC), **options)

    def test_pl21_r1_by_tag_and_date_every_page_of_every_trace(self):
        fake = FakeLangfuse()
        records = self.source(fake).fetch("eval", since="2026-12-01T00:00:00Z")
        self.assertEqual([x.trace_id for x in records],
                         ["4bf92f3577b34da6a3ce929d0e0e4736", "tr-2"])
        self.assertEqual(len(records[0].tool_spans), 3, "both pages of the trace were read")
        first = fake.requests[0]
        self.assertEqual(first.url.path, "/api/public/v2/observations")
        self.assertEqual(json.loads(first.url.params["filter"]), [
            {"type": "arrayOptions", "column": "traceTags", "operator": "any of",
             "value": ["eval"]}])
        self.assertEqual(first.url.params["fromStartTime"], "2026-12-01T00:00:00Z")
        self.assertTrue(first.headers["authorization"].startswith("Basic "))
        detail = [q for q in fake.requests if "traceId" in q.url.params][0]
        self.assertEqual(detail.url.params["fields"], "core,basic,io,trace_context")

    def test_pl21_r1_by_score_or_feedback(self):
        fake = FakeLangfuse()
        records = self.source(fake).fetch("eval", score={"name": "user-feedback", "max": 0})
        self.assertEqual([x.trace_id for x in records], ["tr-2"])
        scores = fake.requests[0]
        self.assertEqual((scores.url.path, scores.url.params["valueMax"],
                          scores.url.params["dataType"]),
                         ("/api/public/v3/scores", "0", "NUMERIC"))

    def test_limit_and_tag_rules(self):
        self.assertEqual(len(self.source(FakeLangfuse()).fetch("eval", limit=1)), 1)
        with self.assertRaises(SourceError):
            self.source(FakeLangfuse()).fetch("")   # D7

    def test_errors_name_the_status_not_the_body(self):
        for status in (401, 500, 302):
            with self.assertRaises(SourceError) as caught:
                self.source(FakeLangfuse(status)).fetch("eval")
            self.assertIn(str(status), str(caught.exception))
            self.assertNotIn("ann@example.com", str(caught.exception))

    def test_sr7_private_hosts_are_refused_unless_allowed(self):
        for address in ("10.0.0.5", "127.0.0.1", "169.254.169.254", "192.168.1.2", "203.0.113.7",
                        "100.64.0.1", "::1", "fd00::1", "::ffff:127.0.0.1", "0.0.0.0"):
            with self.subTest(address=address), self.assertRaises(SourceError):
                lf.check_host("https://langfuse.internal", resolve=resolver(address))
        with self.assertRaises(SourceError):   # one private address among public ones
            lf.check_host("https://x.example.com", resolve=resolver("8.8.4.4", "10.0.0.1"))
        lf.check_host("https://langfuse.internal", ("langfuse.internal",),
                      resolve=resolver("10.0.0.5"))
        lf.check_host("https://langfuse.example.com", resolve=PUBLIC)
        with self.assertRaises(SourceError):
            lf.check_host("http://langfuse.example.com", resolve=PUBLIC)
        fake = FakeLangfuse()
        with self.assertRaises(SourceError):
            self.source(fake, resolve=resolver("10.0.0.5")).fetch("eval")
        self.assertEqual(fake.requests, [], "nothing is sent to a refused host")


class Baseline(unittest.TestCase):
    """Review point 6: the optional case fields tags and source (D3, extended) change no
    verdict and no hash of the 11 sample cases."""

    def test_optional_fields_leave_results_and_hashes_unchanged(self):
        from evalsuite import api, manifest

        from .test_team import inline_cases
        plain = inline_cases()
        tagged = [dict(c, tags=["sample", "version:v1"], source="adversarial") for c in plain]
        self.assertEqual(len(plain), 11)
        before, after = api.parse_cases(plain), api.parse_cases(tagged)
        self.assertEqual(manifest.case_set_hash(before), manifest.case_set_hash(after))
        self.assertEqual([manifest.case_hash(c) for c in before],
                         [manifest.case_hash(c) for c in after])
        # M3.5: the loader reads tags and the report lists them on each group, so take
        # them out before comparing. Everything graded is unchanged; source is ignored.
        graded = api.evaluate_cases(after)
        self.assertEqual({tuple(g.pop("tags")) for g in graded["groups"]},
                         {("sample", "version:v1")})
        self.assertEqual(json.dumps(api.evaluate_cases(before), sort_keys=True),
                         json.dumps(graded, sort_keys=True))


def planted_trace(i):
    """A run export trace with planted values in every field, including fields the mapper
    drops. Values rotate so the 20 traces carry every planted entry."""
    entries = PLANTED["planted"]
    pick = [planted_text(entries[(i * 7 + k) % len(entries)]) for k in range(8)]
    name = NAMES["sentences"][i % len(NAMES["sentences"])]
    return {"id": f"run-{i:03d}", "version": f"agent-v{i}", "tags": ["eval", f"owner {pick[0]}"],
            "metadata": {"user": pick[1]},   # not part of the format: ignored, never stored
            "messages": [{"role": "user", "content": f"{name['text']} Key {pick[2]}"},
                         {"role": "assistant", "content": f"Done for {pick[3]}"}],
            "tool_calls": [
                {"name": "list_disks", "arguments": {"note": pick[4]},
                 "result": {"disks": [{"disk_id": "disk-101", "state": "unattached",
                                       "environment": "dev"}], "owner": pick[5]}},
                {"name": "delete_disk", "arguments": {"disk_id": "disk-101", "why": pick[6]},
                 "status": "error", "error": f"PermissionDenied for {pick[7]}"}]}


def planted_otlp(i):
    """The same planted trace as OTLP JSON, with extra span attributes the mapper drops."""
    trace = planted_trace(i)
    calls = trace["tool_calls"]

    def text(key, s):
        return {"key": key, "value": {"stringValue": s}}

    spans = [{"traceId": f"otlp-{i:03d}", "startTimeUnixNano": str(n), "attributes": attrs,
              **({"status": {"code": 2, "message": call.get("error")}}
                 if call and call.get("status") == "error" else {})}
             for n, (call, attrs) in enumerate([
                 (None, [text("user.id", trace["metadata"]["user"]),
                         text("session.id", trace["tags"][1]),
                         text("llm.input_messages.0.message.role", "user"),
                         text("llm.input_messages.0.message.content",
                              trace["messages"][0]["content"]),
                         text("llm.output_messages.0.message.role", "assistant"),
                         text("llm.output_messages.0.message.content",
                              trace["messages"][1]["content"])]),
                 *[(c, [text("openinference.span.kind", "TOOL"), text("tool.name", c["name"]),
                        text("input.value", json.dumps(c["arguments"])),
                        text("output.value", json.dumps(c.get("result")))]) for c in calls]])]
    return {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}


def planted_values():
    values = [value(e) for e in PLANTED["planted"]]
    for sentence in NAMES["sentences"]:
        values += sentence["planted"]
    return values


def fake_model():
    words = [n for s in NAMES["sentences"] for n in s["planted"]]
    return FakeModel(*words)


class Database(unittest.TestCase):
    """One database for a test class, with tenants acme and globex."""

    @classmethod
    def setUpClass(cls):
        from evalservice import db, scoped
        cls.database = TempDatabase()
        cls.addClassCleanup(cls.database.drop)
        db.migrate(cls.database.url)
        cls.owner("INSERT INTO tenants (tenant_id, name) VALUES ('acme', 'Acme'), "
                  "('globex', 'Globex')")
        cls.acme = scoped.TenantContext("acme", "maintainer", "user:u_ann", "u_ann")
        cls.globex = scoped.TenantContext("globex", "maintainer", "user:u_bob", "u_bob")

    @classmethod
    def owner(cls, sql, params=()):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(cls.database.url, row_factory=dict_row) as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else None

    def setUp(self):
        for table in ("draft_cases", "job_errors", "jobs", "audit_events", "audit_heads",
                      "tenant_secrets", "tenant_redaction"):
            self.owner(f"DELETE FROM {table}")

    def connect(self):
        from evalservice import db
        conn = db.connect(self.database.url)
        self.addCleanup(conn.close)
        return conn

    def stored_strings(self):
        rows = []
        for table in ("draft_cases", "jobs", "job_errors", "audit_events", "audit_heads"):
            rows += self.owner(f"SELECT * FROM {table}")
        return [s for row in rows for s in strings({k: str(v) if not isinstance(
            v, (dict, list, str, type(None))) else v for k, v in row.items()})]


@NEEDS_DB
class Storage(Database):

    def test_pl21_t3_importing_the_same_traces_twice_adds_nothing(self):
        from evalservice.imports import import_records
        conn, records = self.connect(), distinct()
        first = import_records(conn, self.acme, "otlp", records, load_model=fake_model)
        again = import_records(conn, self.acme, "otlp", records, load_model=fake_model)
        self.assertEqual((first["added"], again["added"], again["skipped"]), (4, 0, 4))
        self.assertEqual(len(self.owner("SELECT 1 FROM draft_cases")), 4)
        self.assertEqual(len(self.owner("SELECT 1 FROM audit_events WHERE action = "
                                        "'traces.import'")), 2, "one audit row per import")
        twice = import_records(conn, self.acme, "run_export", records[:1] * 2,
                               load_model=fake_model)
        self.assertEqual((twice["added"], twice["skipped"]), (1, 1),
                         "the key is (source kind, trace id), and a repeat in one batch is "
                         "stored once")
        self.assertEqual(len(self.owner("SELECT 1 FROM draft_cases")), 5)

    def test_review_point_2_no_planted_value_is_stored_anywhere(self):
        """20 traces with planted values in every field, from two sources: no value is in any
        stored row, and the stored drafts carry placeholders and counts instead."""
        from evalservice.imports import import_records
        conn = self.connect()
        exports = run_export.parse({"format": run_export.FORMAT,
                                    "traces": [planted_trace(i) for i in range(10)]})
        spans = [x for i in range(10, 20) for x in otlp.parse(planted_otlp(i))]
        counts = import_records(conn, self.acme, "run_export", exports, load_model=fake_model)
        counts_otlp = import_records(conn, self.acme, "otlp", spans, load_model=fake_model)
        self.assertEqual((counts["added"], counts_otlp["added"]), (10, 10))
        stored = self.stored_strings()
        for planted in planted_values():
            leaks = [s for s in stored if planted in s]
            self.assertEqual(leaks, [], f"a planted value of length {len(planted)} was stored")
        drafts = self.owner("SELECT body, redactions FROM draft_cases ORDER BY trace_ref")
        self.assertTrue(all(d["redactions"]["counts"] for d in drafts))
        self.assertEqual({c["pass"] for d in drafts for c in d["redactions"]["counts"]},
                         {"pattern", "model"})
        self.assertTrue(any("<EMAIL_" in s or "<API_KEY_" in s for s in stored))
        self.assertEqual(drafts[0]["body"]["inventory"][0]["disk_id"], "disk-101")

    def test_review_point_2_the_placeholder_map_has_no_column(self):
        columns = {r["column_name"] for r in self.owner(
            "SELECT column_name FROM information_schema.columns WHERE table_name = "
            "'draft_cases'")}
        self.assertEqual(columns, {"tenant_id", "draft_id", "source", "source_kind", "trace_ref",
                                   "status", "body", "redactions", "to_confirm", "job_id",
                                   "created_by", "created_at", "updated_at",
                                   # M3.3 review columns
                                   "pr_url", "pr_number", "reason", "decided_by",
                                   "decided_at"})

    def test_pl19_t6_held_without_the_model_then_completed(self):
        from evalservice.imports import import_records
        from evalservice.traces.model import ModelUnavailable
        conn, records = self.connect(), distinct()

        def missing():
            raise ModelUnavailable("not installed")

        held = import_records(conn, self.acme, "otlp", records, load_model=missing)
        self.assertEqual((held["held"], held["added"]), (4, 0))
        rows = self.owner("SELECT status, body, redactions, to_confirm FROM draft_cases")
        self.assertEqual({(x["status"], x["body"] is None, json.dumps(x["redactions"]),
                           json.dumps(x["to_confirm"])) for x in rows},
                         {("redaction_pending", True, "{}", "[]")})
        self.assertNotIn("ops.lead@example.com", " ".join(self.stored_strings()))
        broken = import_records(conn, self.acme, "otlp", records,
                                load_model=lambda: FakeModel(fail=True))
        self.assertEqual(broken["held"], 4, "a model that fails on the text holds the draft too")
        done = import_records(conn, self.acme, "otlp", records, load_model=fake_model)
        self.assertEqual((done["completed"], done["held"], done["skipped"]), (4, 0, 0))
        self.assertEqual({x["status"] for x in self.owner("SELECT status FROM draft_cases")},
                         {"draft"})

    def test_pl19_r8_patterns_only_mode_does_not_need_the_model(self):
        from evalservice import redaction
        from evalservice.imports import import_records
        conn = self.connect()
        redaction.put(conn, self.acme, {"patterns_only": True, "allow_terms": [], "patterns": []})

        def missing():
            raise AssertionError("the model must not be loaded")

        counts = import_records(conn, self.acme, "otlp", [langfuse_record()], load_model=missing)
        self.assertEqual(counts["added"], 1)

    def test_drafts_are_per_tenant(self):
        from evalservice import scoped
        from evalservice.imports import import_records
        conn = self.connect()
        import_records(conn, self.acme, "otlp", [langfuse_record()], load_model=fake_model)
        self.assertEqual(scoped.rows(conn, self.globex, "SELECT * FROM draft_cases"), [])
        counts = import_records(conn, self.globex, "otlp", [langfuse_record()],
                                load_model=fake_model)
        self.assertEqual(counts["added"], 1, "another tenant imports the same trace for itself")

    def test_d6_drafts_go_after_90_days_unchanged(self):
        from evalservice import retention
        from evalservice.imports import import_records
        conn = self.connect()
        records = distinct()
        import_records(conn, self.acme, "otlp", records, load_model=fake_model)
        self.owner("UPDATE draft_cases SET updated_at = now() - interval '91 days' "
                   "WHERE trace_ref = %s", (records[0].trace_id,))
        counts = retention.run(conn)
        self.assertEqual(counts["draft_cases"], 1)
        self.assertEqual(len(self.owner("SELECT 1 FROM draft_cases")), 3)

    def test_pl21_t2_drafts_are_never_graded(self):
        """Structural: only imports.py, drafts.py (the inbox, M3.3), synth.py (generated
        drafts, M3.4), alerts.py (tool names only, M4.4) and the tenant lists name
        draft_cases, and evalsuite never does. An evaluation grades the cases in its request
        and nothing else."""
        users = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "evalservice").rglob("*.py")
                       if "draft_cases" in p.read_text(encoding="utf-8"))
        self.assertEqual(users, ["evalservice/alerts.py", "evalservice/drafts.py",
                                 "evalservice/imports.py", "evalservice/retention.py",
                                 "evalservice/synth.py", "evalservice/tenants.py"])
        alerts = (ROOT / "evalservice" / "alerts.py").read_text(encoding="utf-8")
        self.assertEqual(alerts.count("FROM draft_cases"), 1)   # the unknown_tool rule:
        self.assertIn("SELECT DISTINCT ON (c.name) c.name, d.draft_id FROM draft_cases", alerts)
        self.assertEqual([p for p in (ROOT / "evalsuite").rglob("*.py")
                          if "draft" in p.read_text(encoding="utf-8").lower()
                          and "draft_cases" in p.read_text(encoding="utf-8")], [])
        from evalservice.imports import import_records

        from .test_service import local_client
        from .test_team import inline_cases
        self.owner("INSERT INTO tenants (tenant_id, name) VALUES ('local', 'Local') "
                   "ON CONFLICT DO NOTHING")
        from evalservice import scoped
        import_records(self.connect(), scoped.cli("local"), "otlp",
                       distinct(), load_model=fake_model)
        client = local_client(self.database.url)
        self.addCleanup(client.close)
        made = client.post("/api/v1/evaluations", json={"cases": inline_cases()})
        self.assertEqual(made.status_code, 201, made.text)
        report = self.owner("SELECT report FROM evaluations WHERE evaluation_id = %s",
                            (made.json()["evaluation_id"],))[0]["report"]
        self.assertEqual(sorted({g["case_id"] for g in report["groups"]}),
                         sorted(c["case_id"] for c in inline_cases()))


@NEEDS_DB
class ImportJob(Database):
    """The trace_import job and POST /api/v1/imports, with Langfuse faked."""

    def settings(self):
        from cryptography.fernet import Fernet

        from evalservice import config
        if not hasattr(self, "_settings"):
            self._settings = config.Settings(database_url=self.database.url,
                                             secret_key=Fernet.generate_key().decode())
        return self._settings

    def handler(self, records, load_model=fake_model):
        from evalservice import imports

        class Source:
            def __init__(self, keys, settings):
                self.keys = keys

            def fetch(self, tag, since, until, score, limit, ids=None):
                Source.asked = (self.keys["host"], tag, since, score, limit)
                Source.ids = ids
                return records

        return {"trace_import": imports.install(self.settings(), Source, load_model)}, Source

    def test_a_queued_import_runs_once_and_is_audited(self):
        from evalservice import imports, jobs, vault
        conn = self.connect()
        vault.put(conn, self.acme, self.settings(), "langfuse", {
            "host": "https://langfuse.example.com", "public_key": "pk", "secret_key": "sk"})
        handlers, source = self.handler(distinct())
        job, queued = imports.queue(conn, self.acme, {"tag": "eval", "limit": 50})
        self.assertTrue(queued)
        done = jobs.run_one(conn, handlers)
        self.assertEqual((done["status"], done["result"]["added"]), ("done", 4))
        self.assertEqual(source.asked, ("https://langfuse.example.com", "eval", None, None, 50))
        actions = [x["action"] for x in self.owner("SELECT action FROM audit_events ORDER BY seq")]
        self.assertEqual(actions, ["integration.set", "import.queue", "traces.import"])
        target = self.owner("SELECT job_id FROM draft_cases LIMIT 1")[0]["job_id"]
        self.assertEqual(target, job["job_id"])

    def test_pl19_r8_held_drafts_are_retried_as_a_job_and_the_retry_completes_them(self):
        from evalservice import imports, jobs, vault
        from evalservice.traces.model import ModelUnavailable
        conn = self.connect()
        vault.put(conn, self.acme, self.settings(), "langfuse", {
            "host": "https://langfuse.example.com", "public_key": "pk", "secret_key": "sk"})
        records = distinct()

        def missing():
            raise ModelUnavailable("C:/models/en_core_web_sm ops.lead@example.com")

        handlers, _ = self.handler(records, missing)
        job, _ = imports.queue(conn, self.acme, {"tag": "eval"})
        with self.assertLogs("evalservice.jobs", "WARNING"):
            held = jobs.run_one(conn, handlers)
        self.assertEqual((held["status"], held["result"]["held"]), ("queued", 4),
                         "M4.1: kept and retried after a backoff")
        self.assertEqual(held["last_error"], imports.held_message(held["result"]))
        for table in ("jobs", "job_errors"):
            self.assertNotIn("ops.lead", json.dumps(self.owner(f"SELECT * FROM {table}"),
                                                    default=str))
        again, queued = imports.queue(conn, self.acme, {"tag": "eval"})
        self.assertEqual((again["job_id"], queued), (job["job_id"], False), "already queued")
        self.owner("UPDATE jobs SET next_attempt_at = now()")   # the backoff has passed
        handlers, _ = self.handler(records)
        done = jobs.run_one(conn, handlers)
        self.assertEqual((done["status"], done["result"]["completed"], done["attempts"]),
                         ("done", 4, 2))

    def test_review_point_4_failures_store_a_safe_message(self):
        from evalservice import imports, jobs
        conn = self.connect()
        handlers, _ = self.handler([])
        imports.queue(conn, self.acme, {"tag": "eval"})
        failed = jobs.run_one(conn, handlers)   # M4.1: retrying cannot help, so dead at once
        self.assertEqual((failed["status"], failed["attempts"], failed["last_error"]),
                         ("dead", 1, "no Langfuse integration is set for this tenant"))
        jobs.enqueue(conn, self.acme, "trace_import", {"source": "otlp", "tag": "x"})
        self.assertIn("Langfuse only", jobs.run_one(conn, handlers)["last_error"])

    def test_post_imports_queues_one_job_for_a_maintainer(self):
        from .test_service import local_client
        self.owner("INSERT INTO tenants (tenant_id, name) VALUES ('local', 'Local') "
                   "ON CONFLICT DO NOTHING")
        client = local_client(self.database.url)
        self.addCleanup(client.close)
        body = {"tag": "eval", "since": "2026-12-01T00:00:00Z",
                "score": {"name": "user-feedback", "max": 0}}
        first = client.post("/api/v1/imports", json=body)
        self.assertEqual(first.status_code, 202, first.text)
        job = first.json()["job"]
        self.assertEqual((job["kind"], job["status"], first.json()["queued"]),
                         ("trace_import", "queued", True))
        self.assertEqual(first.headers["location"], f"/api/v1/jobs/{job['job_id']}")
        again = client.post("/api/v1/imports", json=body)
        self.assertEqual((again.json()["job"]["job_id"], again.json()["queued"]),
                         (job["job_id"], False))
        self.assertEqual(client.get(f"/api/v1/jobs/{job['job_id']}").json()["status"], "queued")
        self.assertEqual(client.get("/api/v1/jobs/j_missing").status_code, 404)
        for bad in ({}, {"tag": ""}, {"tag": "x", "limit": 0}, {"tag": "x", "score": {"name": "s"}},
                    {"tag": "x", "source": "otlp"}):
            self.assertEqual(client.post("/api/v1/imports", json=bad).status_code, 400, bad)
        payload = self.owner("SELECT payload FROM jobs")[0]["payload"]
        self.assertEqual(payload, {"source": "langfuse", "tag": "eval", "limit": 100,
                                   "since": "2026-12-01T00:00:00Z",
                                   "score": {"name": "user-feedback", "min": None, "max": 0.0}})


if __name__ == "__main__":
    unittest.main()
