"""User-facing workflows share the isolated fixture in test_atlas."""

from test_atlas import client, cleanup, login, upload, ask, once
from atlas.db import cfg


def test_demo_and_evaluation(client, monkeypatch, capsys):
    from atlas.api import seed
    from atlas.evaluate import evaluate

    monkeypatch.setattr(cfg, "demo", True)
    seed()
    seed()
    assert client.get("/api/health").json()["demo"]
    evaluate()
    assert '"answerable": 12' in capsys.readouterr().out


def test_feedback_and_chat(client):
    org = login(client, "library")
    assert client.get("/api/me").json()["workspace_id"] == org
    assert len(client.get("/api/members").json()) == 1
    key = upload(client, org, "VPN renewal")
    assert client.get("/api/documents/" + key).content == b"VPN renewal"
    assert client.get("/api/documents").json()[0]["active"]
    t = ask(client, "VPN")
    assert client.post("/api/feedback/" + t["id"] + "?rating=1").is_success
    assert client.get("/api/metrics").json()["helpful"] == 1
    assert client.post("/api/feedback/" + t["id"] + "?rating=3").status_code == 400
    r = client.post("/api/ask", json={"question": "How do I do that?", "thread": t["thread"]})
    assert r.json()["refs"][0]["doc"] == key
    assert client.delete("/api/history/" + t["thread"]).is_success
    assert not client.get("/api/history").json()


def test_repair_and_reject(client):
    org = login(client, "repair")
    assert client.post("/api/documents", files={"file": ("unknown.exe", "data")}).status_code == 400
    key = upload(client, org, " ")
    assert client.post("/api/documents/" + key + "/retry").json()["state"] == "queued"
    assert once(org)
    assert client.get("/api/documents").json()[0]["state"] == "failed"
    assert client.post("/api/ask", json={"question": ""}).status_code == 422
    assert not ask(client, "the")["refs"]


def test_missing_or_invalid_auth(client):
    assert client.get("/api/history").status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.post("/api/auth/refresh").status_code == 403
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "invalid@test.example", "slug": "not-real", "password": "invalid-pass"},
        ).status_code
        == 401
    )
