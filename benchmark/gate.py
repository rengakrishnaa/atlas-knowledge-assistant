"""Secretless CI checks. Recompute lexical retrieval and verify archived LLM evidence."""

import math
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from atlas.db import Base, Chunk, Doc, cfg
from atlas.search import retrieve

from .compare import check, load
from .dataset import ROOT, build

FLOORS = {
    "live_top1": 0.68,
    "live_recall_at_5": 0.87,
    "answer_relevancy": 0.85,
    "faithfulness": 0.97,
    "citation_recall": 0.99,
    "context_precision": 0.99,
    "context_recall": 0.99,
    "correct_abstentions": 20,
    "full_answers": 99,
    "answered": 100,
    "calibration_correct": 11,
}


def lexical():
    data = build()
    user = SimpleNamespace(org="ci", dept="All")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    hits, recall, misses = [], [], []
    with Session(engine) as session, patch.object(cfg, "models", False):
        for key, body in data["sources"].items():
            session.add(
                Doc(
                    org="ci",
                    id=key,
                    name=key,
                    dept="All",
                    digest="ci",
                    size=len(body),
                    version=1,
                    state="ready",
                    active=True,
                )
            )
            session.add(Chunk(org="ci", doc=key, id=key, page=1, body=body))
        session.flush()
        for case in data["questions"]:
            expected = set(case["expected"])
            if not expected:
                continue
            ids = [d.id for _, d in retrieve(session, user, case["question"])]
            hits.append(bool(ids) and ids[0] in expected)
            recall.append(len(expected.intersection(ids)) / len(expected))
            if recall[-1] < 1:
                misses.append(case["id"])
    engine.dispose()
    if len(hits) != 100:
        raise ValueError("Expected 100 answerable questions")
    return dict(live_top1=sum(hits) / len(hits), live_recall_at_5=sum(recall) / len(recall)), misses


def evaluate(runs):
    check(runs)
    current = runs["partial"]
    report = current["after"]
    values, misses = lexical()
    values.update(report["summary"])
    rows = report["questions"]
    full = sum(bool(r["expected"]) and r["mode"] == "groq" for r in rows)
    values.update(
        full_answers=full,
        answered=100 - values["false_abstentions"],
        calibration_correct=current["calibration"]["summary"]["correct"],
    )
    failures = [
        key
        for key, floor in FLOORS.items()
        if not math.isfinite(values[key]) or values[key] < floor
    ]
    if not current["calibration"]["summary"]["enabled"]:
        failures.append("unsafe calibration")
    for row in rows:
        if not row["expected"] and (row["mode"] != "abstained" or row["cited"]):
            failures.append(row["id"])
        if row["id"] == "Q022" and (
            "Workplace:3" not in row["cited"] or "Roomboard" not in row["answer"]
        ):
            failures.append("Q022")
    return values, misses, failures


def main():
    if not __debug__:
        raise RuntimeError("Evaluation validation requires Python assertions")
    values, misses, failures = evaluate(load(ROOT / "comparison.json"))
    lines = [
        "## Atlas evaluation gate",
        "",
        "Only live_top1 and live_recall_at_5 run retrieval here. Other scores come from the validated synthetic replay.",
        "",
        "| Metric | Result | Minimum |",
        "|---|---:|---:|",
    ]
    lines += [f"| {key} | {values[key]:.4f} | {floor} |" for key, floor in FLOORS.items()]
    lines += [
        "",
        "Lexical misses · " + (", ".join(misses) or "none"),
        "Failed checks · " + (", ".join(failures) or "none"),
    ]
    summary = "\n".join(lines) + "\n"
    print(summary)
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf8") as stream:
            stream.write(summary)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
