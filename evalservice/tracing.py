"""M4.3 OpenTelemetry tracing (PL7): spans for evaluations, check groups, jobs and judge calls.

    OTEL_EXPORTER_OTLP_ENDPOINT=https://collector.example.com   # or ..._TRACES_ENDPOINT
    OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%20...         # Langfuse: base64 pk:sk

Off unless an OTLP endpoint is set (the standard OpenTelemetry variables, read by the
exporter itself), so nothing is sent anywhere by default. Langfuse can be the backend: its
OTLP endpoint is https://<host>/api/public/otel (PL7.R2).

- POST /evaluations is one trace: an `evaluation` span, with a `check_group` child per case
  and version, from evalsuite's on_event hook (PL7.R1).
- A job carries the W3C trace context of the request that queued it, outside its key, so the
  worker's `job` span joins that trace. A judge job adds a `judge` span per model call, so
  judging an evaluation is one trace with a span per judge call (PL7.T1).
- Attributes come from a fixed list of ids, names and verdicts. Response text, inventory and
  any other recorded value are dropped, whatever a caller passes (PL7.R4).
- Nothing here writes to a report: trace ids and times stay out of report.json (PL7.R3).
"""
import contextlib

ATTRIBUTES = frozenset({"case.id", "version", "verdict", "tenant", "evaluation.id", "job.id",
                        "job.kind", "job.status", "judge.model", "judge.provider", "runs"})
CONTEXT_KEY = "_traceparent"   # where a job's payload carries the trace context
_TRACER = None


def enabled():
    return _TRACER is not None


def setup(service_name, exporter=None, environ=None):
    """Start tracing if an OTLP endpoint is set, or with the given exporter (tests pass an
    in-memory one). Returns True when tracing is on. The tracer provider is kept here, not
    set globally, so tests can start and stop it."""
    global _TRACER
    import os
    env = os.environ if environ is None else environ
    endpoint = env.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or env.get(
        "OTEL_EXPORTER_OTLP_ENDPOINT")
    if exporter is None and (not endpoint or env.get("OTEL_SDK_DISABLED", "").lower() == "true"):
        _TRACER = None
        return False
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    else:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    _TRACER = provider.get_tracer("evalservice")
    return True


def stop():
    global _TRACER
    _TRACER = None


def clean(attributes):
    """Only the listed keys, and only plain values (PL7.R4)."""
    return {k: v for k, v in (attributes or {}).items()
            if k in ATTRIBUTES and isinstance(v, (str, int, float, bool))}


@contextlib.contextmanager
def span(name, attributes=None, parent=None):
    """A span under the current one, or under `parent` (a traceparent string). Does nothing
    when tracing is off."""
    if _TRACER is None:
        yield None
        return
    context = None
    if parent:
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
        context = TraceContextTextMapPropagator().extract({"traceparent": parent})
    with _TRACER.start_as_current_span(name, context=context,
                                       attributes=clean(attributes)) as current:
        yield current


def traceparent():
    """The current span's W3C traceparent, or None."""
    if _TRACER is None:
        return None
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    carrier = {}
    TraceContextTextMapPropagator().inject(carrier)
    return carrier.get("traceparent")


class Hook:
    """evalsuite's on_event as spans: a child span per check group and per judge call."""

    def __init__(self):
        self.open = {}

    def __call__(self, event, phase, info):
        if _TRACER is None:
            return
        key = (event, info.get("case.id"), info.get("version"))
        if phase == "start":
            from opentelemetry import trace
            current = _TRACER.start_span(event, attributes=clean(info))
            self.open[key] = (current, trace.use_span(current, end_on_exit=True))
            self.open[key][1].__enter__()
        elif key in self.open:
            current, scope = self.open.pop(key)
            current.set_attributes(clean(info))
            scope.__exit__(None, None, None)


def hook():
    """An on_event for evalsuite.api, or None when tracing is off (so the core gets its
    default, which does nothing)."""
    return Hook() if _TRACER is not None else None
