"""M3.2 Source adapters: each turns one trace format into TraceRecords (PL21.R1, R8).

    langfuse.py     Langfuse public API (v2 observations, v3 scores)
    otlp.py         OTLP JSON: OpenTelemetry GenAI and OpenInference conventions
    run_export.py   a documented generic JSON shape, for other tools' run exports
"""
import json


def maybe_json(value):
    """A JSON string decoded, anything else as it is. Sources often send structured values
    as JSON text."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in ("{", "[", '"'):
            try:
                return json.loads(text)
            except ValueError:
                return value
    return value
