"""Measure retrieval on the bundled synthetic corpus, without a generation API."""

import json
import statistics
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Org, User, cfg, engine, scope
from .search import retrieve

checks = [
    ("How many days of unused leave carry over?", "10 unused"),
    ("When is the deadline to submit my leave balance?", "December 15"),
    ("How much annual vacation do new hires get?", "20 days"),
    ("What are the office hours?", "9 am"),
    ("How frequently can I work from home?", "Remote work"),
    ("What does PAY-504 mean for retries?", "PAY-504"),
    ("How do I reset VPN access?", "VPN certificate"),
    ("When are travel expenses due?", "30 days"),
    ("What proof do I need for reimbursement?", "receipts"),
    ("When is the workplace open on weekdays?", "9 am"),
    ("Who approves remote work?", "manager approval"),
    ("What should I do if a payment times out?", "payment service"),
    ("What is the relocation benefit?", None),
    ("Does the cafeteria offer breakfast?", None),
    ("How do I enroll in dental insurance?", None),
]


def evaluate():
    if not cfg.demo:
        raise RuntimeError("Only use on the seeded demo")
    with Session(engine) as s:
        u = s.scalar(
            select(User)
            .join(Org, Org.id == User.org)
            .where(Org.slug == "acme", User.email == "demo@acme.test")
        )
        scope(s, u.org)
        for mode in ["bm25", "dense", "hybrid", "rerank"] if cfg.models else ["bm25"]:
            ranks = []
            unknown = []
            latency = []
            for q, expected in checks:
                start = time.perf_counter()
                rows = retrieve(s, u, q, mode)
                latency.append((time.perf_counter() - start) * 1000)
                if expected:
                    ranks.append(
                        next((i for i, (c, d) in enumerate(rows, 1) if expected in c.body), 0)
                    )
                else:
                    unknown.append(not rows)
            print(
                json.dumps(
                    dict(
                        mode=mode,
                        answerable=len(ranks),
                        unknown=len(unknown),
                        hit_at_1=sum(r == 1 for r in ranks),
                        hit_at_5=sum(bool(r) for r in ranks),
                        mrr=round(statistics.mean(1 / r if r else 0 for r in ranks), 3),
                        empty_on_unknown=sum(unknown),
                        median_ms=round(statistics.median(latency), 2),
                    )
                ),
                flush=True,
            )


if __name__ == "__main__":
    evaluate()
