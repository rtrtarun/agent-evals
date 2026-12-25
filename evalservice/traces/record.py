"""M3.2 One trace, in the form every source maps into (PL21.R8).

Each source adapter (sources/) turns its own format into TraceRecords, in memory. One
mapper (mapper.py) turns a TraceRecord into a draft case, so the mapping rules of PL21.R2
hold for every source. Nothing here is stored: the draft is redacted first (PL21.R3).
"""
from dataclasses import dataclass


class SourceError(ValueError):
    """A source could not be read. The message names a place or a status, never input text,
    so it is safe to keep as a job's error."""


@dataclass(frozen=True)
class Message:
    role: str           # user, assistant, system or tool
    text: str


@dataclass(frozen=True)
class ToolSpan:
    name: str           # exactly as recorded: an unknown name stays unknown (PL21.T1)
    arguments: object = None
    status: str = "ok"  # ok or error
    result: object = None
    error: str = None


@dataclass(frozen=True)
class TraceRecord:
    trace_id: str
    messages: tuple = ()      # Message, in the order they happened
    tool_spans: tuple = ()    # ToolSpan, in the order they started
    tags: tuple = ()
    version: str = None       # the source's own version field, if it has one
