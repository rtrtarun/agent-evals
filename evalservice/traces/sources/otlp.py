"""M3.2 OTLP JSON exports (PL21.R8): OpenTelemetry GenAI and OpenInference conventions.

The file is an OTLP/JSON ExportTraceServiceRequest: resourceSpans[].scopeSpans[].spans[],
attributes as AnyValue. Spans are grouped by traceId and read in start-time order.

Pinned conventions (each has its own test in tests/test_trace_import.py):

- OpenTelemetry GenAI, semantic-conventions-genai v0.1.0 (status: development; the same
  names as opentelemetry-semantic-conventions 0.67b2 before they moved):
  - a tool span has gen_ai.operation.name = "execute_tool", gen_ai.tool.name,
    gen_ai.tool.call.arguments (an object, or JSON text) and gen_ai.tool.call.result
    ({"value": ...} or {"parts": [...]}, or JSON text); error.type or an error status marks
    it failed.
  - gen_ai.input.messages and gen_ai.output.messages are lists of {"role", "parts"}, where
    a text part is {"type": "text", "content": "..."}. Other part types carry no text here.
  - gen_ai.agent.version gives the version.
- OpenInference, openinference-semantic-conventions 0.1.48:
  - a tool span has openinference.span.kind = "TOOL", tool.name, input.value (the
    arguments) and output.value (the result).
  - llm.input_messages.<i>.message.role and .message.content, and the same for
    llm.output_messages, give the messages.
  - tag.tags gives the tags.
- Either: the resource attribute service.version is the fallback version.

Message content is opt-in in both conventions, so an export without it gives a draft with
no request or response; the mapper marks both to confirm.
"""
import re

from ..record import Message, SourceError, ToolSpan, TraceRecord, number
from . import maybe_json

GENAI_VERSION = "semantic-conventions-genai v0.1.0"
OPENINFERENCE_VERSION = "openinference-semantic-conventions 0.1.48"
ERROR_CODES = (2, "2", "STATUS_CODE_ERROR")
OI_MESSAGE = re.compile(r"^llm\.(input|output)_messages\.(\d+)\.message\.(role|content)$")


def any_value(value):
    """An OTLP AnyValue as plain JSON."""
    if not isinstance(value, dict):
        return None
    if "stringValue" in value:
        return value["stringValue"]
    if "boolValue" in value:
        return bool(value["boolValue"])
    if "intValue" in value:
        try:
            return int(value["intValue"])
        except (TypeError, ValueError):
            return None
    if "doubleValue" in value:
        return value["doubleValue"]
    if "arrayValue" in value:
        return [any_value(v) for v in (value["arrayValue"] or {}).get("values") or []]
    if "kvlistValue" in value:
        return attributes((value["kvlistValue"] or {}).get("values"))
    return None   # bytesValue and empty values carry no text we map


def attributes(items):
    out = {}
    for item in items or []:
        if isinstance(item, dict) and isinstance(item.get("key"), str):
            out[item["key"]] = any_value(item.get("value"))
    return out


def _text(message):
    """The text of one GenAI message: its text parts, joined."""
    if not isinstance(message, dict):
        return ""
    if isinstance(message.get("content"), str):   # some exporters send content directly
        return message["content"]
    parts = message.get("parts") if isinstance(message.get("parts"), list) else []
    return "\n".join(p["content"] for p in parts if isinstance(p, dict)
                     and p.get("type") == "text" and isinstance(p.get("content"), str))


def _genai_messages(attrs):
    out = []
    for key, default_role in (("gen_ai.input.messages", "user"),
                              ("gen_ai.output.messages", "assistant")):
        messages = maybe_json(attrs.get(key))
        for message in messages if isinstance(messages, list) else []:
            role = message.get("role") if isinstance(message, dict) else None
            out.append(Message(role if isinstance(role, str) else default_role,
                               _text(message)))
    return out


def _openinference_messages(attrs):
    found = {}
    for key, value in attrs.items():
        match = OI_MESSAGE.match(key)
        if match:
            found.setdefault((match[1] == "output", int(match[2])), {})[match[3]] = value
    return [Message(m.get("role") if isinstance(m.get("role"), str) else
                    ("assistant" if output else "user"),
                    m.get("content") if isinstance(m.get("content"), str) else "")
            for (output, _), m in sorted(found.items())]


def _unwrap(result):
    result = maybe_json(result)
    if isinstance(result, dict) and set(result) == {"value"}:
        return result["value"]
    return result


def _failed(span, attrs):
    status = span.get("status") if isinstance(span.get("status"), dict) else {}
    if status.get("code") in ERROR_CODES or attrs.get("error.type"):
        return str(attrs.get("error.type") or status.get("message") or "error")
    return None


def _tool(span, attrs):
    if attrs.get("gen_ai.operation.name") == "execute_tool":
        name, args = attrs.get("gen_ai.tool.name"), attrs.get("gen_ai.tool.call.arguments")
        result = _unwrap(attrs.get("gen_ai.tool.call.result"))
    elif attrs.get("openinference.span.kind") == "TOOL":
        name, args = attrs.get("tool.name"), attrs.get("input.value")
        result = maybe_json(attrs.get("output.value"))
    else:
        return None
    error = _failed(span, attrs)
    return ToolSpan(name if isinstance(name, str) else "", maybe_json(args),
                    "error" if error else "ok", result, error)


def _start(span):
    try:
        return int(span.get("startTimeUnixNano") or 0)
    except (TypeError, ValueError):
        return 0


def parse(document):
    """TraceRecords from a parsed OTLP JSON export, one per traceId, in first-seen order."""
    if not isinstance(document, dict) or not isinstance(document.get("resourceSpans"), list):
        raise SourceError("OTLP: resourceSpans must be a list")
    traces = {}
    for r, resource_spans in enumerate(document["resourceSpans"]):
        if not isinstance(resource_spans, dict):
            raise SourceError(f"OTLP: resourceSpans[{r}] must be an object")
        resource = attributes((resource_spans.get("resource") or {}).get("attributes"))
        for scope_spans in resource_spans.get("scopeSpans") or []:
            for span in (scope_spans or {}).get("spans") or []:
                if not isinstance(span, dict) or not isinstance(span.get("traceId"), str) \
                        or not span["traceId"]:
                    raise SourceError(f"OTLP: resourceSpans[{r}]: a span has no traceId")
                traces.setdefault(span["traceId"], []).append((span, resource))
    return [_record(trace_id, spans) for trace_id, spans in traces.items()]


def _time(span, key):
    try:
        found = int(span.get(key) or 0)
    except (TypeError, ValueError):
        return None
    return found or None


def _latency(spans):
    """Milliseconds from the trace's first span start to its last span end, or None."""
    starts = [t for t in (_time(s, "startTimeUnixNano") for s, _ in spans) if t]
    ends = [t for t in (_time(s, "endTimeUnixNano") for s, _ in spans) if t]
    if not starts or not ends or max(ends) < min(starts):
        return None
    return (max(ends) - min(starts)) / 1e6


def _usage(attrs):
    """(model, input_tokens, output_tokens) of a model call span, or None. OpenTelemetry
    GenAI attributes first, then OpenInference's."""
    tokens_in = attrs.get("gen_ai.usage.input_tokens", attrs.get("llm.token_count.prompt"))
    tokens_out = attrs.get("gen_ai.usage.output_tokens", attrs.get("llm.token_count.completion"))
    if tokens_in is None and tokens_out is None:
        return None
    model = (attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model")
             or attrs.get("llm.model_name"))
    return (model if isinstance(model, str) else "", _count(tokens_in), _count(tokens_out))


def _count(value):
    found = number(value)
    return None if found is None else int(found)


def _record(trace_id, spans):
    messages, tools, tags, agent, service, usage = [], [], [], [], [], []
    ordered = sorted(enumerate(spans), key=lambda item: (_start(item[1][0]), item[0]))
    for _, (span, resource) in ordered:
        attrs = attributes(span.get("attributes"))
        call = _usage(attrs)
        if call is not None:
            usage.append(call)
        tool = _tool(span, attrs)
        if tool is not None:
            tools.append(tool)
        messages += _genai_messages(attrs) + _openinference_messages(attrs)
        for tag in attrs.get("tag.tags") or []:
            if isinstance(tag, str) and tag not in tags:
                tags.append(tag)
        for found, version in ((agent, attrs.get("gen_ai.agent.version")),
                               (service, resource.get("service.version"))):
            if isinstance(version, str) and version:
                found.append(version)
    versions = agent + service   # the agent's own version before the service's
    return TraceRecord(trace_id, tuple(messages), tuple(tools), tuple(tags),
                       versions[0] if versions else None, latency_ms=_latency(spans),
                       usage=tuple(usage))
