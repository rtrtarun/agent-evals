"""M3.2 Langfuse public API (PL21.R1): traces by tag, date range, score or user feedback.

The calls match the pinned SDK, langfuse 5.3.0 (requirements-langfuse.txt), which has no
trace listing. So:

1. Optional score filter: GET api/public/v3/scores with name and valueMin / valueMax
   (dataType NUMERIC), paged by cursor. User feedback is a score too, so a filter such as
   {"name": "user-feedback", "max": 0} picks traces with low feedback. Each score's subject
   gives its trace id.
2. GET api/public/v2/observations with isRootObservation=true, the tag as a filter on
   traceTags ("any of"), fromStartTime / toStartTime and, with a score filter, the trace
   ids. This finds the traces, in the order Langfuse returns them, up to the limit.
3. For each trace, GET api/public/v2/observations?traceId=... with the core, basic, io and
   trace_context field groups: every observation, so a trace is never cut at a page edge.

Mapping: TOOL observations are the tool calls (name exact, input the arguments, output the
result, level ERROR a failure); GENERATION observations give the messages, and the root
observation's input and output are the fallback. Tags come from the trace; a version: tag
wins, then the root observation's version, then the trace's release.

D7: a tag is required, so only traces tagged for evaluation are read, from the project the
tenant's own keys open (vault.py). SR-7: the host must resolve to public addresses only,
unless the operator lists it in EVALS_PRIVATE_SOURCE_HOSTS. Redirects are not followed.
"""
import ipaddress
import json
import socket
from datetime import datetime
from urllib.parse import urlsplit

from ..record import Message, SourceError, ToolSpan, TraceRecord, number
from . import maybe_json

SDK_VERSION = "langfuse 5.3.0"
PAGE = 100
MAX_PAGES = 1000
IDS_PER_FILTER = 50
MAX_LIMIT = 1000


def check_host(url, private_hosts=(), resolve=socket.getaddrinfo):
    """SR-7: refuse a host that resolves to a private, loopback, link-local or other
    non-public address, unless the operator allowed it by name."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise SourceError("the Langfuse host must be an https URL")
    host = parts.hostname.lower()
    if host in private_hosts:
        return
    try:
        infos = resolve(host, parts.port or 443, 0, socket.SOCK_STREAM)
    except OSError as error:
        raise SourceError("the Langfuse host does not resolve") from error
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global:
            raise SourceError("the Langfuse host resolves to a private address; an operator "
                              "can allow it in EVALS_PRIVATE_SOURCE_HOSTS")


def _text(content):
    """Text of a message's content: a string, or a list of text parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text") or p.get("content") for p in content if isinstance(p, dict)
                         and p.get("type") in ("text", "input_text", "output_text")
                         and isinstance(p.get("text") or p.get("content"), str))
    return ""


def _messages(value, default_role):
    value = maybe_json(value)
    if isinstance(value, dict) and isinstance(value.get("messages"), list):
        value = value["messages"]
    if isinstance(value, str):
        return [Message(default_role, value)] if value else []
    if isinstance(value, dict):
        value = [value]
    out = []
    for message in value if isinstance(value, list) else []:
        if isinstance(message, dict):
            role = message.get("role")
            out.append(Message(role if isinstance(role, str) else default_role,
                               _text(message.get("content"))))
    return out


def _when(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _latency(observations):
    starts = [t for t in (_when(o.get("startTime")) for o in observations) if t]
    ends = [t for t in (_when(o.get("endTime")) for o in observations) if t]
    try:
        gap = (max(ends) - min(starts)).total_seconds() if starts and ends else None
    except TypeError:   # an offset-aware time next to a naive one
        return None
    return gap * 1000 if gap is not None and gap >= 0 else None


def _generation_cost(obs):
    """Langfuse's own cost for a generation (v2 and v3 field names), or None."""
    details = obs.get("costDetails") if isinstance(obs.get("costDetails"), dict) else {}
    for value in (obs.get("calculatedTotalCost"), details.get("total"), obs.get("totalCost")):
        if number(value) is not None:
            return number(value)
    return None


def _generation_usage(obs):
    usage = obs.get("usageDetails") if isinstance(obs.get("usageDetails"), dict) else (
        obs.get("usage") if isinstance(obs.get("usage"), dict) else {})
    tokens_in = number(usage.get("input", usage.get("promptTokens")))
    tokens_out = number(usage.get("output", usage.get("completionTokens")))
    return (obs.get("model") if isinstance(obs.get("model"), str) else "",
            None if tokens_in is None else int(tokens_in),
            None if tokens_out is None else int(tokens_out))


def to_record(trace_id, observations):
    """One TraceRecord from all of a trace's observations."""
    ordered = [o for _, o in sorted(enumerate(observations),
                                    key=lambda item: (str(item[1].get("startTime") or ""),
                                                      item[0]))]
    tools, messages, root, costs, usage = [], [], None, [], []
    for obs in ordered:
        kind = obs.get("type")
        if obs.get("isRootObservation") and root is None:
            root = obs
        if kind == "TOOL":
            failed = obs.get("level") == "ERROR"
            tools.append(ToolSpan(obs.get("name") if isinstance(obs.get("name"), str) else "",
                                  maybe_json(obs.get("input")), "error" if failed else "ok",
                                  maybe_json(obs.get("output")),
                                  (obs.get("statusMessage") or "error") if failed else None))
        elif kind == "GENERATION":
            messages += _messages(obs.get("input"), "user")
            messages += _messages(obs.get("output"), "assistant")
            priced = _generation_cost(obs)
            if priced is not None:
                costs.append(priced)
            else:
                usage.append(_generation_usage(obs))
    if root is not None and not messages:
        messages = _messages(root.get("input"), "user") + _messages(root.get("output"),
                                                                     "assistant")
    first = root or (ordered[0] if ordered else {})
    tags = tuple(t for t in first.get("tags") or () if isinstance(t, str))
    version = first.get("version") or first.get("release")
    return TraceRecord(trace_id, tuple(messages), tuple(tools), tags,
                       version if isinstance(version, str) else None,
                       cost_usd=sum(costs) if costs else None,
                       latency_ms=_latency(ordered), usage=tuple(usage))


class LangfuseSource:
    def __init__(self, host, public_key, secret_key, http=None, private_hosts=(),
                 resolve=socket.getaddrinfo):
        self.host = host.rstrip("/")
        self.private_hosts, self.resolve = tuple(private_hosts), resolve
        self._auth = (public_key, secret_key)
        self._http = http

    def _client(self):
        import httpx
        return self._http or httpx.Client(timeout=30.0, follow_redirects=False)

    def _get(self, http, path, params):
        import httpx
        try:
            response = http.get(f"{self.host}/{path}", params=params, auth=self._auth)
        except httpx.HTTPError as error:
            raise SourceError(f"could not reach Langfuse ({type(error).__name__})") from error
        if response.status_code != 200:
            raise SourceError(f"Langfuse answered {response.status_code} on {path}")
        try:
            return response.json()
        except ValueError as error:
            raise SourceError(f"Langfuse sent no JSON on {path}") from error

    def _pages(self, http, path, params):
        cursor, seen = None, set()
        for _ in range(MAX_PAGES):
            page = self._get(http, path, {**params, **({"cursor": cursor} if cursor else {})})
            yield from page.get("data") or []
            cursor = (page.get("meta") or {}).get("cursor")
            if not cursor or cursor in seen:
                return
            seen.add(cursor)
        raise SourceError(f"Langfuse returned more than {MAX_PAGES} pages on {path}")

    def _scored(self, http, score, since, until):
        params = {"name": score["name"], "dataType": "NUMERIC", "limit": PAGE}
        for key, param in (("min", "valueMin"), ("max", "valueMax")):
            if score.get(key) is not None:
                params[param] = score[key]
        if since:
            params["fromTimestamp"] = since
        if until:
            params["toTimestamp"] = until
        ids = []
        for found in self._pages(http, "api/public/v3/scores", params):
            subject = found.get("subject") or {}
            trace_id = subject.get("id") if subject.get("kind") == "trace" else \
                subject.get("traceId") if subject.get("kind") == "observation" else None
            if isinstance(trace_id, str) and trace_id not in ids:
                ids.append(trace_id)
        return ids

    def trace_ids(self, http, tag, since=None, until=None, score=None, limit=100, only=None):
        tagged = {"type": "arrayOptions", "column": "traceTags", "operator": "any of",
                  "value": [tag]}
        params = {"fields": "core", "isRootObservation": "true", "limit": PAGE}
        if since:
            params["fromStartTime"] = since
        if until:
            params["toStartTime"] = until
        filters = [[tagged]]
        if score or only is not None:
            scored = list(only) if only is not None else self._scored(http, score, since, until)
            filters = [[tagged, {"type": "stringOptions", "column": "traceId",
                                 "operator": "any of", "value": scored[i:i + IDS_PER_FILTER]}]
                       for i in range(0, len(scored), IDS_PER_FILTER)]
        ids = []
        for conditions in filters:
            for obs in self._pages(http, "api/public/v2/observations",
                                   {**params, "filter": json.dumps(conditions)}):
                trace_id = obs.get("traceId")
                if isinstance(trace_id, str) and trace_id and trace_id not in ids:
                    ids.append(trace_id)
                    if len(ids) >= limit:
                        return ids
        return ids

    def _record(self, http, trace_id):
        observations = list(self._pages(http, "api/public/v2/observations", {
            "traceId": trace_id, "fields": "core,basic,io,trace_context", "limit": PAGE}))
        return to_record(trace_id, observations)

    def _session(self, work):
        check_host(self.host, self.private_hosts, self.resolve)
        http = self._client()
        try:
            return work(http)
        finally:
            if self._http is None:
                http.close()

    def fetch(self, tag, since=None, until=None, score=None, limit=100, ids=None):
        """TraceRecords for the traces with this tag (D7), in memory only. ids, if given,
        keeps only those traces (PL28.R4); they must still carry the tag."""
        if not isinstance(tag, str) or not tag:
            raise SourceError("a tag is required (D7)")
        limit = max(1, min(int(limit), MAX_LIMIT))
        return self._session(lambda http: [
            self._record(http, trace_id)
            for trace_id in self.trace_ids(http, tag, since, until, score, limit, ids)])

    def ids(self, tag, since=None, until=None, limit=MAX_LIMIT):
        """The ids of the traces with this tag (D7), without reading them (M4.8)."""
        if not isinstance(tag, str) or not tag:
            raise SourceError("a tag is required (D7)")
        limit = max(1, min(int(limit), MAX_LIMIT))
        return self._session(lambda http: self.trace_ids(http, tag, since, until, None, limit))

    def record(self, trace_id):
        """One trace as a TraceRecord, in memory only (M4.8)."""
        return self._session(lambda http: self._record(http, trace_id))

    def post_scores(self, trace_id, scores, comment):
        """Write numeric scores on a trace (PL22.R3). Each score's id is a hash of the trace
        and the score name, so writing again replaces it rather than adding one."""
        import hashlib

        import httpx

        def post(http):
            for name, value in scores.items():
                key = hashlib.sha256(f"{trace_id}:{name}".encode("utf-8")).hexdigest()[:32]
                try:
                    answer = http.post(f"{self.host}/api/public/scores", auth=self._auth, json={
                        "id": key, "traceId": trace_id, "name": name, "value": value,
                        "dataType": "NUMERIC", "comment": comment})
                except httpx.HTTPError as error:
                    raise SourceError(f"could not reach Langfuse ({type(error).__name__})") \
                        from error
                if not 200 <= answer.status_code < 300:
                    raise SourceError(f"Langfuse answered {answer.status_code} on "
                                      "api/public/scores")
        return self._session(post)
