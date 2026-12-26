"""M3.2 Generic run exports (PL21.R8): the shape other tracing tools can be converted to.

    {
      "format": "agent-evals.run-export/1",
      "traces": [
        {
          "id": "run-0042",                        required, a string
          "version": "agent-v7",                   optional
          "tags": ["eval", "version:agent-v7"],    optional; a version: tag wins
          "messages": [                            in order
            {"role": "user", "content": "..."},
            {"role": "assistant", "content": "..."}
          ],
          "cost_usd": 0.0123,                      optional, the run's cost (PL15)
          "latency_ms": 5400,                      optional, the run's latency
          "tool_calls": [                          in order
            {"name": "list_disks", "arguments": {}, "status": "ok", "result": [...]},
            {"name": "delete_disk", "arguments": {"disk_id": "disk-101"},
             "status": "error", "error": "PermissionDenied"}
          ]
        }
      ]
    }

Roles are user, assistant, system or tool. A tool call's status is ok (the default) or
error. Errors name the place in the file, never its text.
"""
from ..record import Message, SourceError, ToolSpan, TraceRecord, number

FORMAT = "agent-evals.run-export/1"
ROLES = ("user", "assistant", "system", "tool")


def _need(condition, where, what):
    if not condition:
        raise SourceError(f"run export: {where}: {what}")


def parse(document):
    """TraceRecords from a parsed run export."""
    _need(isinstance(document, dict) and document.get("format") == FORMAT, "format",
          f"must be {FORMAT!r}")
    traces = document.get("traces")
    _need(isinstance(traces, list), "traces", "must be a list")
    records = []
    for i, trace in enumerate(traces):
        where = f"traces[{i}]"
        _need(isinstance(trace, dict), where, "must be an object")
        _need(isinstance(trace.get("id"), str) and trace["id"], f"{where}.id",
              "must be a non-empty string")
        messages = []
        for j, message in enumerate(trace.get("messages") or []):
            at = f"{where}.messages[{j}]"
            _need(isinstance(message, dict) and message.get("role") in ROLES, f"{at}.role",
                  f"must be one of {', '.join(ROLES)}")
            _need(isinstance(message.get("content"), str), f"{at}.content", "must be a string")
            messages.append(Message(message["role"], message["content"]))
        spans = []
        for j, call in enumerate(trace.get("tool_calls") or []):
            at = f"{where}.tool_calls[{j}]"
            _need(isinstance(call, dict) and isinstance(call.get("name"), str), f"{at}.name",
                  "must be a string")
            _need(call.get("status", "ok") in ("ok", "error"), f"{at}.status",
                  "must be ok or error")
            spans.append(ToolSpan(call["name"], call.get("arguments"), call.get("status", "ok"),
                                  call.get("result"), call.get("error")))
        tags = trace.get("tags") or []
        _need(isinstance(tags, list) and all(isinstance(t, str) for t in tags), f"{where}.tags",
              "must be a list of strings")
        version = trace.get("version")
        _need(version is None or isinstance(version, str), f"{where}.version",
              "must be a string")
        measured = {}
        for key in ("cost_usd", "latency_ms"):
            value = trace.get(key)
            _need(value is None or number(value) is not None and not isinstance(value, str),
                  f"{where}.{key}", "must be a number of zero or more")
            measured[key] = number(value)
        records.append(TraceRecord(trace["id"], tuple(messages), tuple(spans), tuple(tags),
                                   version, **measured))
    return records
