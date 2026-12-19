"""Request-local measurements and content-free OpenTelemetry spans."""

import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from math import ceil
from time import perf_counter

from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from .db import cfg

log = logging.getLogger("uvicorn.error")
current = ContextVar("atlas_measurements", default=None)
provider = TracerProvider(
    resource=Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME") or "atlas"})
)
if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=5)))
tracer = provider.get_tracer("atlas")
readers = []
if os.getenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

    readers.append(PeriodicExportingMetricReader(OTLPMetricExporter(timeout=5)))
meters = MeterProvider(metric_readers=readers, resource=provider.resource)
meter = meters.get_meter("atlas")
duration = meter.create_histogram("atlas.duration", unit="ms")
requests = meter.create_counter("atlas.http.requests")
usage_tokens = meter.create_counter("atlas.generation.tokens", unit="{token}")
usage_cost = meter.create_counter("atlas.generation.estimated_cost", unit="USD")
outcomes = meter.create_counter("atlas.answers")


def trace_id():
    return format(trace.get_current_span().get_span_context().trace_id, "032x")


@contextmanager
def span(name, kind=SpanKind.INTERNAL, **options):
    # SDK exception events can include user content and provider payloads.
    with tracer.start_as_current_span(
        name, kind=kind, record_exception=False, set_status_on_exception=False, **options
    ) as active:
        try:
            yield active
        except Exception as exc:
            active.set_status(StatusCode.ERROR)
            active.set_attribute("error.type", type(exc).__name__)
            raise


@contextmanager
def http_request(request, uid):
    start = perf_counter()
    status = 500
    with span(
        "http.request",
        SpanKind.SERVER,
        context=TraceContextTextMapPropagator().extract(request.headers),
    ) as active:
        active.set_attribute("atlas.request_id", uid)
        active.set_attribute("http.request.method", request.method)
        try:
            yield active
            status = request.state.response_code
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            active.update_name(f"{request.method} {route}")
            active.set_attribute("http.route", route)
            active.set_attribute("http.response.status_code", status)
            if status >= 500:
                active.set_status(StatusCode.ERROR)
            requests.add(1, {"route": route, "status": status})
            duration.record((perf_counter() - start) * 1000, {"stage": "http", "route": route})
            log.info(
                '{"request":"%s","trace_id":"%s","status":%d,"ms":%d}',
                uid,
                trace_id(),
                status,
                (perf_counter() - start) * 1000,
            )


@contextmanager
def measure():
    stats = dict(
        trace_id=trace_id(),
        calls=0,
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        usage_complete=True,
    )
    token = current.set(stats)
    try:
        yield stats
    finally:
        current.reset(token)


@contextmanager
def stage(name, kind=SpanKind.INTERNAL):
    start = perf_counter()
    with span("atlas." + name, kind) as active:
        try:
            yield active
        finally:
            elapsed = (perf_counter() - start) * 1000
            duration.record(elapsed, {"stage": name})
            stats = current.get()
            if stats is not None:
                key = name + "_ms"
                stats[key] = round(stats.get(key, 0) + elapsed, 3)


def completion(client, operation, **kwargs):
    with stage(operation, SpanKind.CLIENT) as active:
        active.set_attribute("gen_ai.provider.name", "groq")
        active.set_attribute("gen_ai.request.model", kwargs["model"])
        stats = current.get()
        if stats is not None:
            stats["calls"] += 1
            stats["model"] = kwargs["model"]
        try:
            result = client.chat.completions.create(**kwargs)
        except Exception:
            if stats is not None:
                stats["usage_complete"] = False
            raise
        usage = result.usage
        cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0
        active.set_attribute("gen_ai.usage.cache_read.input_tokens", cached)
        if stats is not None:
            stats["cached_tokens"] += cached
        for key, field in (
            ("input_tokens", "prompt_tokens"),
            ("output_tokens", "completion_tokens"),
        ):
            amount = getattr(usage, field, None)
            if amount is not None:
                usage_tokens.add(
                    amount, {"model": kwargs["model"], "type": key, "operation": operation}
                )
                active.set_attribute("gen_ai.usage." + key, amount)
                if stats is not None:
                    stats[key] += amount
            elif stats is not None:
                stats["usage_complete"] = False
        return result


def finish(stats, tokens, mode):
    stats.update(tokens=tokens, mode=mode)
    rates = cfg.model_prices_usd.get(stats.get("model"))
    if not stats["calls"]:
        cost = 0.0
    elif (
        rates
        and stats["usage_complete"]
        and stats["input_tokens"] + stats["output_tokens"] == tokens
        and 0 <= stats["cached_tokens"] <= stats["input_tokens"]
    ):
        cached = stats["cached_tokens"]
        cost = round(
            (
                (stats["input_tokens"] - cached) * rates[0]
                + cached * (rates[2] if len(rates) > 2 else rates[0])
                + stats["output_tokens"] * rates[1]
            )
            / 1_000_000,
            12,
        )
        usage_cost.add(cost, {"model": stats["model"]})
    else:
        cost = None
    stats["cost_usd"] = cost
    outcomes.add(1, {"mode": mode, "cost_known": cost is not None})
    duration.record(stats["ms"], {"stage": "answer"})
    active = trace.get_current_span()
    for key, value in stats.items():
        if value is not None and key != "trace_id":
            active.set_attribute("atlas." + key, value)


def summarize(records):
    latencies = {}
    for key in (
        "ms",
        "retrieval_ms",
        "embedding_ms",
        "rerank_ms",
        "generation_ms",
        "primary_ms",
        "recovery_ms",
    ):
        samples = sorted(s[key] for s in records if key in s)
        if samples:
            latencies[key] = dict(
                n=len(samples),
                p50=samples[ceil(len(samples) * 0.5) - 1],
                p95=samples[ceil(len(samples) * 0.95) - 1],
            )
    billed = [s for s in records if s.get("calls") or s.get("tokens")]
    known = [s["cost_usd"] for s in billed if s.get("cost_usd") is not None]
    return dict(
        latencies=latencies,
        calls=sum(s.get("calls", 0) for s in records),
        input_tokens=sum(s.get("input_tokens", 0) for s in records),
        cached_tokens=sum(s.get("cached_tokens", 0) for s in records),
        output_tokens=sum(s.get("output_tokens", 0) for s in records),
        cost_usd=round(sum(known), 12) if known or not billed else None,
        unpriced=len(billed) - len(known),
        priced=len(known),
    )
