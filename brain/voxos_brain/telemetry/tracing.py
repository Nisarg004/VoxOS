"""OpenTelemetry tracing setup. Spans are kept local; no exporter leaves the Mac unless configured."""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor, SpanExporter

from voxos_brain import __version__

_configured = False


def setup_tracing(exporter: str = "none", custom: SpanExporter | None = None) -> None:
    """exporter: "none" (spans created, not exported), "console" (stderr), or a custom exporter (tests)."""
    global _configured
    if _configured:
        return
    provider = TracerProvider(
        resource=Resource.create({"service.name": "voxos-brain", "service.version": __version__})
    )
    if custom is not None:
        provider.add_span_processor(SimpleSpanProcessor(custom))
    elif exporter == "console":
        import sys

        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(out=sys.stderr)))
    trace.set_tracer_provider(provider)
    _configured = True


def tracer() -> trace.Tracer:
    return trace.get_tracer("voxos_brain")
