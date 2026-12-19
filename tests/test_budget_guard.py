import base64
import json
from datetime import datetime

from infra.budget import guard


def test_budget_guard(monkeypatch):
    monkeypatch.setenv("BUDGET_ID", "atlas")
    monkeypatch.setenv("ACCOUNT_ID", "example")
    now = datetime.fromisoformat("2026-12-15T10:00:00Z")

    def decide(amount, budget="atlas", currency="INR", month="12", dry="false"):
        data = dict(
            costAmount=amount,
            currencyCode=currency,
            costIntervalStart=f"2026-{month}-01T08:00:00Z",
            forecastThresholdExceeded=1,
        )
        attrs = dict(budgetId=budget, billingAccountId="example", schemaVersion="1.0", dryRun=dry)
        message = dict(attributes=attrs, data=base64.b64encode(json.dumps(data).encode()))
        return guard.decision(dict(subscription=guard.SUB, message=message), now)

    assert decide(69.99) == "below"
    assert decide(70) == "stop"
    assert decide(120) == "stop"
    assert decide(70, dry="true") == "validate"
    assert decide(100, budget="procureflow") == "ignored"
    assert decide(100, month="11") == "stale"
    assert decide(100, currency="USD") == "ignored"


def test_guard_target_and_retry(monkeypatch):
    updates = []
    state = {"etag": "example"}

    def call(url, headers, data=None):
        if "metadata.google.internal" in url:
            return {"access_token": "test"}
        assert url.startswith(
            "https://run.googleapis.com/v2/projects/atlas-518205/locations/asia-south1/services/atlas-demo"
        )
        if data:
            updates.append((url, json.loads(data)))
            return {}
        return state

    monkeypatch.setattr(guard, "call", call)
    assert guard.scale(True) == "validated"
    assert "validateOnly=true" in updates[0][0]
    assert guard.scale(False) == "pending"
    assert "validateOnly" not in updates[1][0]
    state.update(updates[1][1])
    assert state["scaling"] == {"scalingMode": "MANUAL", "manualInstanceCount": 0}
    assert guard.scale(False) == "stopped"
    assert len(updates) == 2
