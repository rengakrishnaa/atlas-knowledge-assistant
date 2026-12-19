"""Live synthetic API checks. Run inside a disposable Compose app container."""

import json
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas import search
from atlas.api import app
from atlas.db import Org, cfg, engine
from atlas.ingest import once

assert cfg.database_url == "sqlite:////tmp/check.db" and not cfg.bucket
assert cfg.models and cfg.groq_api_key and not cfg.demo and not cfg.embedded_worker
report = json.loads(Path("benchmark/report.json").read_text())
generate = search.generate
failures = []
records = []


def trace(q, results):
    print("ranked", [(d.name, c.page) for c, d in results])
    return generate(q, results)


search.generate = trace


def register(slug):
    r = client.post(
        "/api/auth/register",
        json=dict(slug=slug, email="owner@test.example", password="very-long-password"),
    )
    r.raise_for_status()
    client.headers["Authorization"] = "Bearer " + r.json()["token"]
    with Session(engine) as s:
        return s.scalar(select(Org.id).where(Org.slug == slug))


def upload(org, name, text):
    r = client.post("/api/documents", files={"file": (name, text)}, data={"dept": "All"})
    r.raise_for_status()
    assert once(org)


def check(label, q, source=None, amount=None):
    print(label, q)
    for attempt in range(3):
        r = client.post("/api/ask", json={"question": q})
        if r.status_code != 503:
            break
        time.sleep(20)
    r.raise_for_status()
    row = r.json()
    refs = [(ref["name"], ref["page"]) for ref in row["refs"]]
    stats = row["stats"]
    print(stats["mode"], stats["tokens"], row["answer"], refs)
    records.append(
        dict(
            id=label,
            question=q,
            answer=row["answer"],
            mode=stats["mode"],
            tokens=stats["tokens"],
            citations=refs,
        )
    )
    if source:
        ok = stats["mode"] == "groq" and refs == [source] and amount in row["answer"]
    else:
        ok = stats["mode"] == "abstained" and not refs
    if not ok:
        failures.append(label)
    if stats["tokens"]:
        time.sleep(3)


print("Groq", cfg.groq_model)
with TestClient(app) as client:
    org = register("hotel-check")
    upload(org, "domestic.txt", "Domestic hotels are reimbursed up to $180 per night before tax.")
    question = "What is the international hotel reimbursement limit?"
    check("missing", question)
    check("plural", "What is the international reimbursement limit for hotels?")
    check("home", "What is the domestic hotel reimbursement limit?", ("domestic.txt", 1), "180")
    upload(
        org, "foreign.txt", "International hotels are reimbursed up to $250 per night before tax."
    )
    check("away", question, ("foreign.txt", 1), "250")
    check("alias", "How much can I claim for hotels overseas?", ("foreign.txt", 1), "250")

    org = register("coverage-check")
    sources = report["sources"]
    for dept in sorted({k.split(":")[0] for k in sources}):
        upload(
            org, dept + ".txt", "\n".join(v for k, v in sources.items() if k.startswith(dept + ":"))
        )
    for case in report["questions"]:
        if not case["expected"] and ("--all" in sys.argv or case["mode"] != "abstained"):
            check(case["id"], case["question"])
    check("supported", "How much can I claim for home internet?", ("Finance.txt", 7), "40")
print("Failures", failures)
print("RESULT", json.dumps(dict(model=cfg.groq_model, checks=records, failures=failures)))
assert not failures
