"""OpenTelemetry tracing setup (exporter optional; disabled by default)."""

import logging

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.config import TelemetrySettings

logger = logging.getLogger(__name__)


def configure_telemetry(app: FastAPI, settings: TelemetrySettings) -> None:
    if not settings.enabled:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: settings.service_name}))
    if settings.otlp_endpoint is not None:
        endpoint = f"{str(settings.otlp_endpoint).rstrip('/')}/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health/.*")
    logger.info("OpenTelemetry tracing enabled", extra={"service": settings.service_name})


def get_tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)
