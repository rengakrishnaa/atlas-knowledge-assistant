import hashlib
import hmac
import io
import json
import os
import tempfile
import time
from types import SimpleNamespace as NS

import pytest
from docx import Document
from fastapi.testclient import TestClient
from reportlab.pdfgen.canvas import Canvas

tmp = tempfile.TemporaryDirectory()
os.environ.update(
    DATA_DIR=tmp.name,
    DATABASE_URL=os.getenv("TEST_DATABASE_URL", "sqlite:///" + tmp.name + "/test.db"),
    DEMO="false",
    EMBEDDED_WORKER="false",
    PRODUCTION="false",
    MODELS="false",
    GROQ_API_KEY="",
    BUCKET="",
    SLACK_SECRET="",
    JIRA_URL="",
    INTEGRATION_ORG="",
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.api import app
from atlas.db import Doc, Org, cfg, engine, scope
from atlas.ingest import once, split
from atlas.search import generate


@pytest.fixture(scope="session", autouse=True)
def cleanup():
    yield
    engine.dispose()
    tmp.cleanup()


@pytest.fixture
def vector_models(monkeypatch):
    import numpy as np

    monkeypatch.setattr(cfg, "models", True)
    vec = np.array([1.0] + [0.0] * 383, dtype="float32")

    class Model:
        def embed(self, docs):
            return [vec for _ in docs]

        def query_embed(self, query):
            return iter([vec])

        def rerank(self, query, docs):
            return [-6.0 for _ in docs]

    monkeypatch.setattr("atlas.search.encoder", Model)
    monkeypatch.setattr("atlas.ingest.encoder", Model)
    monkeypatch.setattr("atlas.search.reranker", Model)


def test_vector_and_reranking(client, vector_models):
    org = login(client, "vectors")
    upload(client, org, "Annual leave entitlement")
    assert ask(client, "holiday allowance")["answer"] == "Annual leave entitlement"


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def login(c, slug, register=True, email="owner@test.example"):
    r = c.post(
        "/api/auth/" + ("register" if register else "login"),
        json=dict(slug=slug, email=email, password="very-long-password"),
    )
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = "Bearer " + r.json()["token"]
    with Session(engine) as s:
        return s.scalar(select(Org.id).where(Org.slug == slug))


def upload(c, org, body, name="leave.txt", dept="All", process=True):
    r = c.post("/api/documents", files={"file": (name, body)}, data={"dept": dept})
    assert r.status_code == 202, r.text
    if process:
        assert once(org)
    return r.json()["id"]


def ask(c, q="leave"):
    r = c.post("/api/ask", json={"question": q})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("dense", [False, True])
def test_hotel_scope(client, request, dense):
    if dense:
        request.getfixturevalue("vector_models")

    org = login(client, f"hotel-scope-{int(dense)}")
    domestic = "Domestic hotels are reimbursed up to $180 per night before tax."
    international = "International hotels are reimbursed up to $250 per night before tax."
    question = "What is the international hotel reimbursement limit?"
    home = upload(client, org, domestic, "domestic.txt")
    exact = ask(client, question)
    plural = ask(client, "What is the international reimbursement limit for hotels?")
    local = ask(client, "What is the domestic hotel reimbursement limit?")
    away = upload(client, org, international, "international.txt")
    abroad = ask(client, question)
    paraphrase = ask(client, "How much can I claim for hotels overseas?")
    for result in (exact, plural):
        assert result["stats"]["mode"] == "abstained"
        assert result["refs"] == []
    for result, doc, body in (
        (local, home, domestic),
        (abroad, away, international),
        (paraphrase, away, international),
    ):
        assert result["stats"]["mode"] == "excerpt"
        assert result["answer"] == body
        assert [(r["doc"], r["text"]) for r in result["refs"]] == [(doc, body)]


def test_two_orgs(client):
    a = login(client, "alpha")
    doc = upload(client, a, "10 leave days")
    assert ask(client)["refs"][0]["doc"] == doc
    b = login(client, "bravo")
    assert client.get("/api/documents/" + doc).status_code == 404
    assert client.delete("/api/documents/" + doc).status_code == 404
    assert ask(client)["refs"] == []
    upload(client, b, "5 leave days")
    assert ask(client)["answer"] == "5 leave days"
    assert client.get("/api/metrics").json()["questions"] == 2


def test_permissions(client):
    org = login(client, "people")
    key = upload(client, org, "sensitive payroll", dept="General")
    email = "user@example.org"
    r = client.post(
        "/api/members",
        json=dict(email=email, password="very-long-password", role="employee", dept="IT"),
    )
    assert r.status_code == 200
    owner = client.headers["Authorization"]
    login(client, "people", False, email)
    assert client.get("/api/documents/" + key).status_code == 404
    assert client.get("/api/members").status_code == 403
    assert client.get("/api/evaluation").status_code == 403
    assert client.get("/api/evaluation?compare=true").status_code == 403
    assert client.post("/api/documents", files={"file": ("a.txt", "a")}).status_code == 403
    assert not ask(client, "payroll")["refs"]
    client.post("/api/members/" + r.json()["id"] + "/toggle", headers={"Authorization": owner})
    assert client.get("/api/me").status_code == 401


def test_versions(client):
    org = login(client, "versions")
    old = upload(client, org, "10 leave days")
    assert (
        client.post("/api/documents", files={"file": ("leave.txt", "10 leave days")}).status_code
        == 409
    )
    upload(client, org, "  ")
    assert ask(client)["answer"] == "10 leave days"
    new = upload(client, org, "5 leave days", process=False)
    assert ask(client)["refs"][0]["doc"] == old
    with Session(engine) as s:
        scope(s, org)
        d = s.get(Doc, new)
        d.state = "processing"
        d.lease = time.time() - 5
        s.commit()
    assert once(org)
    assert not once(org)
    assert ask(client)["answer"] == "5 leave days"
    assert len(client.get("/api/history").json()) == 1
    assert client.delete("/api/documents/" + new).is_success
    assert not ask(client)["refs"]
    assert once(org)
    assert client.get("/api/documents/" + new).status_code == 404


def test_refresh(client):
    login(client, "refresh")
    old = client.cookies["atlas_refresh"]
    headers = {"X-Atlas": "1"}
    assert client.post("/api/auth/refresh", headers=headers).is_success
    assert client.cookies["atlas_refresh"] != old
    client.post("/api/auth/logout", headers=headers)
    assert client.get("/api/me").status_code == 401
    client.cookies.set("atlas_refresh", old)
    assert client.post("/api/auth/refresh", headers=headers).status_code == 401


def test_formats():
    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph("VPN guide")
    doc.save(buf)
    assert split("guide.docx", buf.getvalue()) == [(1, "VPN guide")]
    buf = io.BytesIO()
    pdf = Canvas(buf)
    pdf.showPage()
    pdf.drawString(10, 60, "Policy on second page")
    pdf.save()
    assert split("policy.pdf", buf.getvalue()) == [(2, "Policy on second page")]
    assert len(split("big.txt", b"x" * 2000)) == 3
    with pytest.raises(ValueError):
        split("empty.txt", b" ")


@pytest.mark.parametrize(
    "sources,mode", [([0], "groq"), ([88], "abstained"), ([], "abstained"), ([True], "abstained")]
)
def test_grounding(monkeypatch, sources, mode):
    monkeypatch.setattr(cfg, "groq_api_key", "mock")

    def reply(**kw):
        msg = NS(content=json.dumps({"supported": True, "answer": "ok", "sources": sources}))
        return NS(choices=[NS(message=msg)], usage=NS(total_tokens=8))

    monkeypatch.setattr("atlas.search.Groq", lambda **kw: NS(chat=NS(completions=NS(create=reply))))
    assert generate("test", [(NS(body="test"), None)])[-1] == mode


@pytest.mark.parametrize("decision", [{}, {"supported": False}, {"supported": "false"}])
def test_cited_non_answer(client, monkeypatch, decision):
    org = login(client, "expense-" + type(decision.get("supported")).__name__.lower())
    upload(client, org, "Employees can claim home internet costs up to $40 monthly.")
    monkeypatch.setattr(cfg, "groq_api_key", "mock")

    def reply(**kw):
        payload = {
            **decision,
            "answer": "The mobile subscription limit is unspecified. Home internet covers $40.",
            "sources": [0],
        }
        msg = NS(content=json.dumps(payload))
        return NS(choices=[NS(message=msg)], usage=NS(total_tokens=8))

    monkeypatch.setattr("atlas.search.Groq", lambda **kw: NS(chat=NS(completions=NS(create=reply))))
    result = ask(client, "How much can I claim for a personal mobile phone subscription?")
    assert result["stats"]["mode"] == "abstained"
    assert result["stats"]["tokens"] == 8
    assert result["refs"] == []
    assert "$40" not in result["answer"]


def test_partial_booking_answer(client, monkeypatch):
    org = login(client, "partial-booking")
    policy = "Book meeting rooms in Roomboard up to 14 days in advance. Unclaimed bookings expire after 10 minutes."
    doc = upload(client, org, policy, "booking.txt")
    monkeypatch.setattr(cfg, "groq_api_key", "mock")
    calls = []

    def reply(**kw):
        data = json.loads(kw["messages"][1]["content"])
        calls.append(data)
        body = {"supported": False, "answer": "", "sources": []}
        if "parts" in data:
            body = {"matches": [{"part": 0, "source": 0}]}
        return NS(choices=[NS(message=NS(content=json.dumps(body)))], usage=NS(total_tokens=9))

    monkeypatch.setattr("atlas.search.Groq", lambda **kw: NS(chat=NS(completions=NS(create=reply))))
    result = ask(
        client, "Where can I reserve a conference room for next week and how late can I check in?"
    )
    assert result["stats"]["mode"] == "partial"
    assert result["stats"]["tokens"] == 18
    assert policy in result["answer"] and "Partial" in result["answer"]
    assert [r["doc"] for r in result["refs"]] == [doc]
    assert len(calls) == 2
    single = ask(client, "How much does a meeting room cost?")
    assert single["stats"]["mode"] == "abstained" and not single["refs"]
    assert len(calls) == 3


@pytest.mark.parametrize(
    "matches",
    [
        [{"part": 0, "source": True}],
        [{"part": 0, "source": -1}],
        [{"part": 0, "source": 99}],
        [{"part": 2, "source": 0}],
        [{"part": 0, "source": 0}, {"part": 0, "source": 0}],
        [{"part": 1, "source": 0}],
        [{"part": 0, "source": 0}],
        [],
    ],
)
def test_partial_rejects_invalid_or_unrelated_sources(matches):
    from atlas.search import recover_partial

    def reply(**kw):
        message = NS(content=json.dumps({"matches": matches}))
        return NS(choices=[NS(message=message)], usage=NS(total_tokens=4))

    client = NS(chat=NS(completions=NS(create=reply)))
    answer, ids, tokens, mode = recover_partial(
        "What is the international limit for hotels and who approves flights?",
        [(NS(body="Domestic hotels are reimbursed up to $180 per night."), None)],
        client,
        6,
    )
    assert mode == "abstained" and ids == [] and tokens == 10 and "$180" not in answer


def test_all_unsupported_questions_preserve_first_pass_refusal(monkeypatch):
    from benchmark.dataset import build

    monkeypatch.setattr(cfg, "groq_api_key", "mock")

    def reply(**kw):
        assert "parts" not in json.loads(kw["messages"][1]["content"])
        message = NS(content=json.dumps({"supported": False, "answer": "", "sources": []}))
        return NS(choices=[NS(message=message)], usage=NS(total_tokens=7))

    monkeypatch.setattr("atlas.search.Groq", lambda **kw: NS(chat=NS(completions=NS(create=reply))))
    data = build()
    fixtures = [q for q in data["questions"] if not q["expected"]]
    assert len(fixtures) == 20
    for q in fixtures:
        results = [(NS(body=s), None) for s in data["sources"].values()]
        _, ids, tokens, mode = generate(q["question"], results)
        assert (ids, tokens, mode) == ([], 7, "abstained")


def test_slack(client, monkeypatch):
    org = login(client, "slack")
    upload(client, org, "leave allowance")
    client.post(
        "/api/members",
        json=dict(
            email="team@test.org",
            password="very-long-password",
            role="employee",
            dept="IT",
            slack="T123:U123",
        ),
    )
    monkeypatch.setattr(cfg, "slack_secret", "sample")
    data = "team_id=T123&user_id=U123&text=leave"
    stamp = str(int(time.time()))
    sig = hmac.new(b"sample", f"v0:{stamp}:{data}".encode(), hashlib.sha256).hexdigest()
    assert client.post("/api/slack", content=data).status_code == 403
    r = client.post(
        "/api/slack",
        content=data,
        headers={"X-Slack-Signature": "v0=" + sig, "X-Slack-Request-Timestamp": stamp},
    )
    assert "leave allowance" in r.text


def test_jira(client, monkeypatch):
    login(client, "jira")
    for k in ("jira_email", "jira_token", "jira_project", "jira_url"):
        monkeypatch.setattr(cfg, k, "https://example.invalid")
    calls = []

    def send(*a, **kw):
        calls.append(kw)
        return NS(raise_for_status=lambda: None, json=lambda: {"key": "IT-1"})

    monkeypatch.setattr("atlas.integrations.httpx.post", send)
    path = (
        "/api/tickets/"
        + client.post("/api/tickets", json={"summary": "VPN issue"}).json()["id"]
        + "/confirm"
    )
    assert not calls
    assert client.post(path).json()["state"] == "IT-1"
    assert client.post(path).status_code == 409
    assert len(calls) == 1
