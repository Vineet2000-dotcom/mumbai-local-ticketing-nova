"""Shared telemetry bootstrap: traces, logs, metrics and PII redaction.

SOURCE OF TRUTH for every service. Each service ships its own copy at app/telemetry.py
(a Docker build context cannot see sibling folders). After editing this file run:

    python scripts/sync_telemetry.py

Usage, in a service's main.py, right after `app = FastAPI(...)`:

    from . import telemetry
    telemetry.init(SERVICE_NAME, app, log, engine=db.engine)   # engine optional

Everything exporting over the network is switched on only when OTEL_EXPORTER_OTLP_ENDPOINT
is set, so unit tests and bare `uvicorn` runs behave exactly as before.

Metric label policy (cardinality): only bounded values. Never bookingId, seat numbers,
e-mail or idempotency keys. Those belong in span attributes and logs, not Prometheus.
"""
import contextvars
import logging
import os
import re
import time

from fastapi import FastAPI, Response
from opentelemetry import trace
from prometheus_client import REGISTRY, Counter, Histogram
from prometheus_client.openmetrics.exposition import CONTENT_TYPE_LATEST, generate_latest

# --------------------------------------------------------------------------- PII
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
REDACTED = "[redacted-email]"
PII_KEYS = {"customeremail", "customer_email", "recipient", "email", "useremail"}

# LogRecord attributes that are not user "extra" fields.
_STD_RECORD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


def mask(value):
    """Replace e-mail addresses inside any string (recursing into list/tuple/dict)."""
    if isinstance(value, str):
        return EMAIL_RE.sub(REDACTED, value)
    if isinstance(value, (list, tuple)):
        return type(value)(mask(v) for v in value)
    if isinstance(value, dict):
        return {k: (REDACTED if str(k).lower() in PII_KEYS else mask(v)) for k, v in value.items()}
    return value


# True while handling a probe request (/health, /metrics): its log lines are dropped at the source.
_probe_request: contextvars.ContextVar[bool] = contextvars.ContextVar("probe_request", default=False)


class ProbeNoiseFilter(logging.Filter):
    """Drops the per-request 'request ...' / 'response ...' lines of /health and /metrics
    (a probe every 10 s per service would otherwise be most of the log volume)."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not _probe_request.get()


class PIIFilter(logging.Filter):
    """Masks e-mail addresses in the message and in every extra field before any handler
    (console JSON or OTLP -> Loki) sees the record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask(record.getMessage())
        record.args = ()
        for key, val in list(record.__dict__.items()):
            if key in _STD_RECORD_ATTRS:
                continue
            record.__dict__[key] = REDACTED if key.lower() in PII_KEYS else mask(val)
        return True


class TraceContextFilter(logging.Filter):
    """Adds trace_id / span_id so a log line links to its Tempo trace."""

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = trace.get_current_span().get_span_context()
        record.trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else ""
        record.span_id = format(ctx.span_id, "016x") if ctx.is_valid else ""
        return True


# ----------------------------------------------------------------------- metrics
HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests handled",
    ["service", "method", "route", "status"])
HTTP_DURATION = Histogram(
    "http_request_duration_seconds", "HTTP request latency",
    ["service", "method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10))

_SKIP_PATHS = {"/health", "/metrics"}


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def exemplar(keep: bool = False) -> dict | None:
    """Exemplar payload for Prometheus observe()/inc(): links a data point to its trace.

    Only emitted when keep=True, i.e. the caller knows this trace is worth keeping (error,
    4xx/5xx, slow, refund). The span is tagged `sampling.keep` so the collector's tail sampler
    keeps it at 100%; a healthy request gets NO exemplar, because routine traces are sampled
    out and an exemplar pointing at one would be a dead link in Tempo.
    """
    if not keep:
        return None
    span = trace.get_current_span()
    ctx = span.get_span_context()
    if not ctx.is_valid:
        return None
    span.set_attribute("sampling.keep", "true")
    return {"trace_id": format(ctx.trace_id, "032x")}


class _ObservabilityMiddleware:
    """Pure ASGI middleware: HTTP RED metrics + exemplars, X-Trace-Id header, probe-log mute.

    Deliberately NOT BaseHTTPMiddleware: that runs the inner app in a separate task, so the
    correlationId contextvar set by the service's own middleware would be invisible to the
    500 handler (breaking the shared error contract).
    """

    def __init__(self, app, service: str):
        self.app = app
        self.service = service

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        probe = scope["path"] in _SKIP_PATHS
        if probe:
            _probe_request.set(True)
        started = time.perf_counter()
        status = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                tid = current_trace_id()
                if tid:
                    message.setdefault("headers", [])
                    message["headers"] = list(message["headers"]) + [(b"x-trace-id", tid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            if not probe:
                elapsed = time.perf_counter() - started
                route = getattr(scope.get("route"), "path", None) or "unmatched"
                method = scope["method"]
                ex = exemplar(keep=status["code"] >= 400 or elapsed > 1.0)
                HTTP_REQUESTS.labels(self.service, method, route, str(status["code"])).inc(exemplar=ex)
                HTTP_DURATION.labels(self.service, method, route).observe(elapsed, exemplar=ex)
                span = trace.get_current_span()
                if span.get_span_context().is_valid:
                    cid = dict(scope.get("headers") or []).get(b"x-correlation-id")
                    if cid:
                        span.set_attribute("correlation.id", cid.decode())
                    span.set_attribute("http.route.templated", route)


def _install_http_metrics(app: FastAPI, service: str) -> None:
    app.add_middleware(_ObservabilityMiddleware, service=service)

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        # OpenMetrics format is required for exemplars to be exposed to Prometheus.
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


# ----------------------------------------------------------------------- tracing
def _init_otlp(service: str, logger: logging.Logger) -> None:
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    resource = Resource.create({
        "service.name": service,
        "service.namespace": "mumbai-local",
        "deployment.environment": os.getenv("DEPLOY_ENV", "local"),
    })

    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)

    log_provider = LoggerProvider(resource=resource)
    log_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    handler = LoggingHandler(level=logging.INFO, logger_provider=log_provider)
    handler.addFilter(ProbeNoiseFilter())
    handler.addFilter(PIIFilter())          # mask BEFORE the record leaves the process
    handler.addFilter(TraceContextFilter())
    logger.addHandler(handler)


def init(service: str, app: FastAPI, logger: logging.Logger, engine=None) -> None:
    """Wire tracing, log correlation, PII masking and /metrics into a service."""
    # Console JSON handlers: mask PII and add trace ids on every line.
    for h in logger.handlers:
        h.addFilter(ProbeNoiseFilter())
        h.addFilter(PIIFilter())
        h.addFilter(TraceContextFilter())

    # Install our middleware first: Starlette makes the LAST added middleware outermost, and
    # the OTel middleware must wrap ours so the server span is active inside it.
    _install_http_metrics(app, service)

    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        _init_otlp(service, logger)

        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
        HTTPXClientInstrumentor().instrument()
        try:  # services without a database (mock-gateway) do not ship this package
            from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
        except ImportError:
            return
        if engine is not None:
            SQLAlchemyInstrumentor().instrument(engine=engine)
        else:  # engine is created lazily (booking-service): patch create_engine globally
            SQLAlchemyInstrumentor().instrument()
