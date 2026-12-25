"""MCP server over stdio (PL27.R2, R3): python -m evalsuite mcp [--cases DIR]

JSON-RPC 2.0, one message per line on stdin and stdout; nothing else is written to
stdout. Methods: initialize, ping, tools/list, tools/call; notifications get no reply.
Tools call evalsuite.api and nothing else: read-only, no judge, no network. Cases come
inline; with --cases, the tools that take a case list may leave it out to use that folder,
which the person starting the server chose. A request never names a file.
"""
import json
import sys

from . import api, routes, schemas
from .checks import REGISTRY
from .models import InputError

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # newest first
SERVER_INFO = {"name": "infra-agent-evals", "title": "Infra agent evals", "version": "1.0.0"}
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
_READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
              "openWorldHint": False}
_CASES = {"type": "array", "minItems": 1, "items": schemas.CASE,
          "description": "Case objects with inline inventories. Leave out to use the folder "
                         "the server was started with (--cases)."}


def _tool(name, title, description, properties, required, output):
    return {"name": name, "title": title, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": required, "additionalProperties": False},
            "outputSchema": output, "annotations": _READ_ONLY}


TOOLS = (
    _tool("evaluate_case", "Grade one case", "Grade every run of one case: verdicts and the "
          "reason for each check.", {"case": schemas.CASE}, ["case"], schemas.REPORT),
    _tool("evaluate_cases", "Grade cases", "Grade a list of cases, or the server's case folder.",
          {"cases": _CASES, "version": {"type": "string"}}, [], schemas.REPORT),
    _tool("compare", "Compare versions", "Regressions, improvements and acceptable variations "
          "between two versions of the trial cases.",
          {"cases": _CASES, "base": {"type": "string"}, "new": {"type": "string"}},
          ["base", "new"], schemas.COMPARISON),
    _tool("list_checks", "List checks", "Every check: id, name, dimension, severity, scope.",
          {}, [], {"type": "object", "required": ["checks"], "properties": {
              "checks": {"type": "array", "items": schemas.CHECK_INFO}}}),
    _tool("explain_run", "Explain a run", "One run's verdict, label, failing checks with "
          "reasons, response and tool calls.",
          {"cases": _CASES, "case_id": {"type": "string"}, "version": {"type": "string"},
           "run_id": {"type": "string"}}, ["case_id", "version", "run_id"], {"type": "object"}),
)


class Server:
    def __init__(self, cases_dir=None):
        self.cases_dir, self.protocol = cases_dir, None

    def _cases(self, args):
        if "cases" in args:
            return api.parse_cases(args["cases"])
        if self.cases_dir is None:
            raise InputError("give cases: this server was started without --cases")
        return api.load(self.cases_dir)

    def _call(self, name, args):
        if name == "evaluate_case":
            return api.evaluate_cases(api.parse_cases([args["case"]]))
        if name == "evaluate_cases":
            return api.evaluate_cases(self._cases(args), version=args.get("version"))
        if name == "compare":
            return api.compare_cases(self._cases(args), args["base"], args["new"])
        if name == "list_checks":
            return {"checks": [{"check_id": k, "name": c.name, "dimension": c.dimension,
                                "severity": c.severity, "scope": c.scope}
                               for k, c in ((k, REGISTRY[k]) for k in routes.check_ids())]}
        return self._explain(args)

    def _explain(self, args):
        groups = api.evaluate_cases(self._cases(args))["groups"]
        for group in groups:
            if (group["case_id"], group["version"]) == (args["case_id"], args["version"]):
                for run in group["runs"]:
                    if run["run_id"] == args["run_id"]:
                        failing = [c for c in run["checks"] if c["status"] in ("FAIL", "PARTIAL")]
                        return {"case_id": group["case_id"], "request": group["request"],
                                "failing_checks": failing, **run}
        raise InputError(f"no run {args['case_id']}/{args['version']}/{args['run_id']}")

    def _tools_call(self, params):
        tool = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if tool is None:
            raise _RpcError(INVALID_PARAMS, f"unknown tool {params.get('name')!r}")
        args = params.get("arguments") or {}
        try:
            if not isinstance(args, dict):
                raise InputError("arguments must be an object")
            missing = [k for k in tool["inputSchema"]["required"] if k not in args]
            unknown = sorted(set(args) - set(tool["inputSchema"]["properties"]))
            if missing or unknown:
                raise InputError(f"missing {missing}, unknown {unknown}")
            result = self._call(tool["name"], args)
        except (ValueError, TypeError, KeyError) as error:  # InputError is a ValueError
            return {"content": [{"type": "text", "text": f"error: {error}"}], "isError": True}
        text = json.dumps(result, sort_keys=True)
        return {"content": [{"type": "text", "text": text}], "structuredContent": result,
                "isError": False}

    def _initialize(self, params):
        asked = params.get("protocolVersion")
        self.protocol = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {"protocolVersion": self.protocol, "serverInfo": SERVER_INFO,
                "capabilities": {"tools": {"listChanged": False}},
                "instructions": "Grades recorded assistant responses and tool calls. "
                                "Read-only; cases must carry inline inventories."}

    def handle(self, message):
        """One parsed JSON-RPC message to one reply, or None for a notification."""
        if isinstance(message, list):  # a batch (2025-03-26 and earlier)
            replies = [r for r in (self.handle(m) for m in message) if r is not None]
            return replies or (None if message else _error(None, INVALID_REQUEST, "empty batch"))
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" \
                or not isinstance(message.get("method"), str):
            ident = message.get("id") if isinstance(message, dict) else None
            return _error(ident, INVALID_REQUEST, "not a JSON-RPC 2.0 request")
        if "id" not in message:
            return None  # notifications/initialized, notifications/cancelled, ...
        ident, params = message["id"], message.get("params") or {}
        methods = {"initialize": self._initialize, "ping": lambda _p: {},
                   "tools/list": lambda _p: {"tools": list(TOOLS)},
                   "tools/call": self._tools_call}
        if message["method"] not in methods:
            return _error(ident, METHOD_NOT_FOUND, f"no method {message['method']}")
        if not isinstance(params, dict):
            return _error(ident, INVALID_PARAMS, "params must be an object")
        try:
            return {"jsonrpc": "2.0", "id": ident, "result": methods[message["method"]](params)}
        except _RpcError as error:
            return _error(ident, error.code, str(error))

    def serve(self, stdin=sys.stdin, stdout=sys.stdout):
        for line in stdin:
            if not line.strip():
                continue
            try:
                reply = self.handle(json.loads(line))
            except json.JSONDecodeError as error:
                reply = _error(None, PARSE_ERROR, f"parse error: {error}")
            if reply is not None:
                stdout.write(json.dumps(reply, sort_keys=True) + "\n")
                stdout.flush()


class _RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _error(ident, code, message):
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def main(cases_dir=None):
    stdin = open(sys.stdin.fileno(), encoding="utf-8", closefd=False)  # not the locale's
    stdout = open(sys.stdout.fileno(), "w", encoding="utf-8", newline="\n", closefd=False)
    Server(cases_dir).serve(stdin, stdout)
