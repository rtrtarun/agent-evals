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
    # PL15.R1, M4.5: verdict-free metadata. cost_usd is what the source priced itself;
    # usage holds (model, input_tokens, output_tokens) for model calls it did not price,
    # which the mapper prices from the configured table. None: not recorded.
    cost_usd: float = None
    latency_ms: float = None
    usage: tuple = ()


def number(value):
    """A non-negative number from trace metadata, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return None
    return float(value) if isinstance(value, (int, float)) and value >= 0 else None
