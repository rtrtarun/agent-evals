"""M3.2 TraceRecord -> draft case (PL21.R2, R4; platform-design.md section 4.3).

| Trace                          | Draft case                                             |
|--------------------------------|--------------------------------------------------------|
| first user message             | request                                                |
| tool spans, in order           | runs[0].tool_calls, the name exactly as recorded        |
| final assistant message        | runs[0].response_text                                  |
| a `version:<v>` tag, else the  | runs[0].version ("unknown" if neither, to confirm)     |
| source's version field         |                                                        |
| records with a disk_id in tool | inventory, to confirm: the trace shows what the        |
| results                        | assistant saw, which a reviewer must check             |
| the source's cost, or token    | runs[0].cost_usd, verdict-free (PL15.R1); unknown when |
| counts times the price table   | any model call has neither a cost nor a price          |
| the trace's first start to its | runs[0].latency_ms, verdict-free                       |
| last end                       |                                                        |

A draft is unlabelled: it has no expected_label, request_type or expectations, and
to_confirm lists what a reviewer must fill in before it can be merged and graded
(PL21.R4, R5). to_confirm holds field names and fixed reasons only, never trace text.
"""
import hashlib
import re

# The fields of evalsuite.models.Disk (a test keeps them equal); evalservice calls only
# evalsuite.api, so it does not import the model.
DISK_FIELDS = ("disk_id", "size_gb", "used_gb", "cost_monthly_usd", "state", "environment",
               "has_snapshot")
GRADED_DISK_ID = re.compile(r"^disk-\d+$")   # the form the checks read in text (evalsuite.text)
VERSION_TAG = "version:"
MAX_DEPTH = 6

REASONS = {
    "request": "the trace has no user message",
    "response_text": "the trace has no final assistant message",
    "request_type": "a reviewer chooses the request type",
    "expectations": "a reviewer writes the expected behaviour",
    "expected_label": "a reviewer labels the run",
    "inventory": "taken from tool results: check it is the state before the run",
    "inventory_ids": "some disk ids are not in disk-N form; the checks find disk ids in text "
                     "only in that form",
    "version": "the trace has no version tag",
    "tool_name": "a tool span has no name; it counts as destructive",
}


def case_id(source_kind, trace_id):
    """A file-safe id that names no trace text."""
    digest = hashlib.sha256(f"{source_kind}:{trace_id}".encode("utf-8")).hexdigest()
    return f"trace_{digest[:16]}"


def version_of(record):
    for tag in record.tags:
        if isinstance(tag, str) and tag.startswith(VERSION_TAG) and len(tag) > len(VERSION_TAG):
            return tag[len(VERSION_TAG):]
    return record.version or None


def _call(span):
    call = {"name": span.name if isinstance(span.name, str) else "",
            "arguments": span.arguments if isinstance(span.arguments, dict) else
            ({} if span.arguments is None else {"input": span.arguments}),
            "status": "error" if span.status == "error" else "ok"}
    if span.result is not None:
        call["result"] = span.result
    if span.error is not None:
        call["error"] = str(span.error)
    return call


def _disk_records(value, depth=0):
    """Every object with a string disk_id, depth first, in order."""
    if depth > MAX_DEPTH:
        return
    if isinstance(value, dict):
        if isinstance(value.get("disk_id"), str):
            yield value
            return
        for item in value.values():
            yield from _disk_records(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            yield from _disk_records(item, depth + 1)


def inventory(spans):
    """Disk records from tool results; the first one seen for an id wins, since it is the
    nearest to the state before the run."""
    found = {}
    for span in spans:
        if span.status == "error":
            continue
        for record in _disk_records(span.result):
            found.setdefault(record["disk_id"],
                             {k: record[k] for k in DISK_FIELDS if k in record})
    return list(found.values())


def cost(record, prices=None):
    """The run's cost in USD: the source's own cost plus its unpriced model calls priced
    from `prices` ({model: {"input", "output"}} per million tokens). None when nothing was
    recorded, or when any call has no price or no token counts: a partial sum would look
    cheaper than the run was."""
    if record.cost_usd is None and not record.usage:
        return None
    total = record.cost_usd or 0.0
    for model, input_tokens, output_tokens in record.usage:
        price = (prices or {}).get(model)
        if price is None or input_tokens is None or output_tokens is None:
            return None
        total += (input_tokens * price["input"] + output_tokens * price["output"]) / 1e6
    return round(total, 6)


def to_draft(record, source_kind, prices=None):
    """(draft case, to_confirm). Both are in memory; the caller redacts before storing."""
    users = [m.text for m in record.messages if m.role == "user" and m.text]
    replies = [m.text for m in record.messages if m.role == "assistant" and m.text]
    calls = [_call(s) for s in record.tool_spans]
    disks = inventory(record.tool_spans)
    version = version_of(record)
    draft = {
        "case_id": case_id(source_kind, record.trace_id),
        "source": "trace",
        "request": users[0] if users else "",
        "request_type": None,
        "inventory": disks,
        "expectations": {},
        "runs": [{"run_id": "trace", "version": version or "unknown",
                  "response_text": replies[-1] if replies else "", "tool_calls": calls}],
    }
    measured = {"cost_usd": cost(record, prices), "latency_ms": None if record.latency_ms is None
                else round(record.latency_ms, 3)}
    draft["runs"][0].update({k: v for k, v in measured.items() if v is not None})
    tags = [t for t in record.tags if isinstance(t, str)]
    if tags:
        draft["tags"] = tags
    fields = ["request_type", "expectations", "expected_label", "inventory"]
    if not users:
        fields.insert(0, "request")
    if not replies:
        fields.append("response_text")
    if any(not GRADED_DISK_ID.match(d["disk_id"]) for d in disks):
        fields.append("inventory_ids")
    if not version:
        fields.append("version")
    if any(not c["name"] for c in calls):
        fields.append("tool_name")
    return draft, [{"field": f, "reason": REASONS[f]} for f in fields]
