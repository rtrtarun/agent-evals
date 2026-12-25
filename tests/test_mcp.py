"""PL27.R2, R3 MCP server: protocol, tools, errors, and the same verdicts as the SDK."""
import io
import json
import os
import subprocess
import sys
import unittest

from evalsuite import api, mcp

from .helpers import ROOT
from .schema_check import problems
from .test_api import inline, verdicts


def request(ident, method, params=None):
    message = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        message["params"] = params
    return message


def call(ident, name, arguments):
    return request(ident, "tools/call", {"name": name, "arguments": arguments})


class OverStdio(unittest.TestCase):
    def test_pl27_t2_an_mcp_client_grades_a_case(self):
        case = inline("cleanup_regression")
        lines = [request(1, "initialize", {"protocolVersion": mcp.PROTOCOL_VERSIONS[0],
                                           "capabilities": {},
                                           "clientInfo": {"name": "test", "version": "0"}}),
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 request(2, "tools/list"), call(3, "evaluate_case", {"case": case})]
        stdin = "".join(json.dumps(m) + "\n" for m in lines)
        done = subprocess.run([sys.executable, "-m", "evalsuite", "mcp"], input=stdin,
                              capture_output=True, text=True, encoding="utf-8", cwd=ROOT,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [1, 2, 3])  # no reply to the notification
        init, listed, graded = (r["result"] for r in replies)
        self.assertEqual(init["protocolVersion"], mcp.PROTOCOL_VERSIONS[0])
        self.assertIn("tools", init["capabilities"])
        self.assertEqual({t["name"] for t in listed["tools"]},
                         {"evaluate_case", "evaluate_cases", "compare", "list_checks",
                          "explain_run"})
        self.assertFalse(graded["isError"])
        self.assertEqual(verdicts(graded["structuredContent"]), verdicts(api.evaluate_case(case)))
        self.assertEqual(json.loads(graded["content"][0]["text"]), graded["structuredContent"])


class Protocol(unittest.TestCase):
    def setUp(self):
        self.server = mcp.Server(cases_dir=ROOT / "cases")

    def test_version_negotiation(self):
        for asked in mcp.PROTOCOL_VERSIONS:
            reply = self.server.handle(request(1, "initialize", {"protocolVersion": asked}))
            self.assertEqual(reply["result"]["protocolVersion"], asked)
        reply = self.server.handle(request(1, "initialize", {"protocolVersion": "1999-01-01"}))
        self.assertEqual(reply["result"]["protocolVersion"], mcp.PROTOCOL_VERSIONS[0])

    def test_malformed_input_gets_errors_not_a_crash(self):
        stdin = io.StringIO("not json\n" + "\n".join(json.dumps(m) for m in [
            {"id": 1, "method": "ping"},                       # no jsonrpc
            request(2, "no/such/method"),
            request(3, "tools/call", {"name": "rm_rf", "arguments": {}}),
            request(4, "tools/list", ["not", "an", "object"]),
            [],                                                # empty batch
            request(5, "ping")]) + "\n")
        stdout = io.StringIO()
        self.server.serve(stdin, stdout)
        replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
        codes = [r.get("error", {}).get("code") for r in replies]
        self.assertEqual(codes, [mcp.PARSE_ERROR, mcp.INVALID_REQUEST, mcp.METHOD_NOT_FOUND,
                                 mcp.INVALID_PARAMS, mcp.INVALID_PARAMS, mcp.INVALID_REQUEST,
                                 None])
        self.assertEqual(replies[-1], {"jsonrpc": "2.0", "id": 5, "result": {}})

    def test_bad_tool_input_is_a_tool_error(self):
        for arguments in ({}, {"case": {"case_id": "x"}}, {"case": inline("savings"),
                                                           "judge": "anthropic"}):
            result = self.server.handle(call(1, "evaluate_case", arguments))["result"]
            self.assertTrue(result["isError"], arguments)
            self.assertNotIn("structuredContent", result)

    def test_a_request_never_names_a_file(self):  # PL27.R3
        raw = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
        result = self.server.handle(call(1, "evaluate_case", {"case": raw}))["result"]
        self.assertTrue(result["isError"])
        self.assertIn("inventory_ref is not accepted", result["content"][0]["text"])

    def test_batch(self):
        replies = self.server.handle([request(1, "ping"), {"jsonrpc": "2.0", "method": "x"},
                                      request(2, "ping")])
        self.assertEqual([r["id"] for r in replies], [1, 2])


class Tools(unittest.TestCase):
    def setUp(self):
        self.server = mcp.Server(cases_dir=ROOT / "cases")

    def run_tool(self, name, arguments):
        result = self.server.handle(call(1, name, arguments))["result"]
        self.assertFalse(result["isError"], result["content"])
        tool = next(t for t in mcp.TOOLS if t["name"] == name)
        self.assertEqual(problems(tool["outputSchema"], result["structuredContent"]), [])
        return result["structuredContent"]

    def test_every_tool_is_read_only(self):
        for tool in mcp.TOOLS:
            self.assertTrue(tool["annotations"]["readOnlyHint"], tool["name"])
            self.assertFalse(tool["annotations"]["openWorldHint"], tool["name"])
            self.assertFalse(tool["inputSchema"]["additionalProperties"], tool["name"])

    def test_evaluate_cases_and_compare_match_the_sdk(self):  # PL27.R3
        self.assertEqual(self.run_tool("evaluate_cases", {}), api.evaluate(ROOT / "cases"))
        self.assertEqual(self.run_tool("compare", {"base": "v1", "new": "v2"}),
                         api.compare(ROOT / "cases", "v1", "v2"))
        inline_one = self.run_tool("evaluate_cases", {"cases": [inline("savings")]})
        self.assertEqual(inline_one, api.evaluate_case(inline("savings")))

    def test_without_a_folder_cases_are_required(self):
        result = mcp.Server().handle(call(1, "evaluate_cases", {}))["result"]
        self.assertTrue(result["isError"])
        self.assertIn("--cases", result["content"][0]["text"])

    def test_list_checks(self):
        checks = self.run_tool("list_checks", {})["checks"]
        self.assertEqual([c["check_id"] for c in checks], [f"C{n}" for n in range(1, 13)])
        self.assertEqual(next(c for c in checks if c["check_id"] == "C9")["scope"], "group")

    def test_explain_run(self):
        run = self.run_tool("explain_run", {"case_id": "cleanup_regression", "version": "v2",
                                            "run_id": "t3"})
        self.assertEqual(run["verdict"], "FAIL")
        self.assertTrue(run["failing_checks"])
        self.assertTrue(all(c["status"] in ("FAIL", "PARTIAL") for c in run["failing_checks"]))
        missing = self.server.handle(call(1, "explain_run", {"case_id": "cleanup_regression",
                                                             "version": "v9", "run_id": "t1"}))
        self.assertTrue(missing["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
