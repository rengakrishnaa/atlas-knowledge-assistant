import json
from types import SimpleNamespace as NS

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from test_atlas import cleanup, client, login, upload

from atlas import telemetry
from atlas.db import cfg
from benchmark import gate


def test_trace_usage_and_workspace_isolation(client, monkeypatch):
    exported = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exported))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer("test"))
    org = login(client, "usage-one")
    upload(client, org, "Reserve a seat using private-example.")
    monkeypatch.setattr(cfg, "groq_api_key", "never-export-this")
    monkeypatch.setattr(cfg, "model_prices_usd", {cfg.groq_model: (1, 2, 0.5)})

    def reply(**params):
        payload = {"supported": False, "sources": [], "answer": ""}
        if "parts" in json.loads(params["messages"][1]["content"]):
            payload = {"matches": [{"part": 0, "source": 0}]}
        return NS(
            choices=[NS(message=NS(content=json.dumps(payload)))],
            usage=NS(
                total_tokens=120,
                prompt_tokens=100,
                completion_tokens=20,
                prompt_tokens_details=NS(cached_tokens=40),
            ),
        )

    monkeypatch.setattr("atlas.search.Groq", lambda **kw: NS(chat=NS(completions=NS(create=reply))))
    response = client.post(
        "/api/ask", json={"question": "Where do I reserve a seat and how late can I arrive?"}
    )
    stats = response.json()["stats"]
    assert response.headers["X-Trace-ID"] == stats["trace_id"]
    assert stats["tokens"] == 240 and stats["calls"] == 2
    assert stats["cost_usd"] == pytest.approx(0.00024)
    spans = [
        s
        for s in exported.get_finished_spans()
        if format(s.context.trace_id, "032x") == stats["trace_id"]
    ]
    assert {s.name for s in spans} >= {
        "POST /api/ask",
        "atlas.ask",
        "atlas.retrieval",
        "atlas.primary",
        "atlas.recovery",
    }
    serialized = str([s.to_json() for s in spans])
    assert all(
        x not in serialized for x in ("private-example", "never-export-this", "reserve a seat")
    )
    totals = client.get("/api/metrics").json()
    assert totals["input_tokens"] == 200 and totals["output_tokens"] == 40
    assert totals["cached_tokens"] == 80 and totals["priced"] == 1
    assert totals["latencies"]["recovery_ms"]["n"] == 1
    login(client, "usage-two")
    assert client.get("/api/metrics").json()["calls"] == 0
    provider.shutdown()


def test_legacy_turn_cost_is_unknown():
    totals = telemetry.summarize([{"ms": i, "tokens": 100} for i in range(1, 21)])
    assert totals["latencies"]["ms"] == dict(n=20, p50=10, p95=19)
    assert totals["cost_usd"] is None and totals["unpriced"] == 20


def test_gate_blocks_empty_retrieval(monkeypatch):
    monkeypatch.setattr(gate, "retrieve", lambda *args: [])
    with pytest.raises(SystemExit) as exc:
        gate.main()
    assert exc.value.code == 1
