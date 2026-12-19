"""Publish only a complete run that agrees with the local labels."""

import csv
import json
import math
from collections import Counter
from statistics import mean

if __package__:
    from .dataset import ROOT, build
else:
    from dataset import ROOT, build

METRICS = ["answer_relevancy", "context_precision", "context_recall"]


def validate(report):
    data = build()
    assert data["sources"] == report["sources"]
    for expected, row in zip(data["questions"], report["questions"], strict=True):
        assert all(row[k] == v for k, v in expected.items()), row["id"]
        assert set(row["cited"]) <= set(row["retrieved"]) <= set(report["sources"])
        assert len(row["retrieved"]) <= 5
        assert row["generator"] in report["generator"].split(", ")
        assert (row["mode"] in ("groq", "partial")) == bool(row["cited"])
        assert row["mode"] in ("groq", "partial", "abstained")
        scores = row["scores"]
        if not expected["expected"]:
            assert not scores
            continue
        hits = [k in row["expected"] for k in row["retrieved"]]
        recall = sum(hits) / len(row["expected"])
        ap = sum(sum(hits[:i]) / i for i, v in enumerate(hits, 1) if v) / max(1, sum(hits))
        assert abs(recall - scores["context_recall"]) < 1e-6
        assert abs(ap - scores["context_precision"]) < 1e-6
        if row["mode"] in ("groq", "partial"):
            assert -1 <= scores["answer_relevancy"] <= 1
            assert row["judge"] in report["judge"].split(", ")
        else:
            assert "answer_relevancy" not in scores
    for key in METRICS:
        vals = [r["scores"][key] for r in report["questions"] if key in r["scores"]]
        assert report["summary"][key + "_n"] == len(vals)
        assert math.isclose(report["summary"][key], mean(vals))
    for name, supported in [("correct_abstentions", False), ("false_abstentions", True)]:
        assert report["summary"][name] == sum(
            r["mode"] == "abstained" and bool(r["expected"]) == supported
            for r in report["questions"]
        )


def main():
    report = json.loads((ROOT.parent / ".data/benchmark/report.json").read_text(encoding="utf8"))
    validate(report)
    temp = ROOT / "report.tmp"
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    temp.replace(ROOT / "report.json")
    rows = report["questions"]
    with (ROOT / "questions.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["ID", "Type", "Question", "Expected behavior", "Reference passages", "Reference text"]
        )
        for row in rows:
            writer.writerow(
                [
                    row["id"],
                    row["kind"],
                    row["question"],
                    "Answer" if row["expected"] else "Abstain",
                    " | ".join(row["expected"]),
                    row["reference"],
                ]
            )
    print(report["summary"])
    for kind in Counter(r["kind"] for r in rows):
        group = [r for r in rows if r["kind"] == kind]
        print(kind, Counter(r["mode"] for r in group))
        for key in METRICS:
            vals = [r["scores"][key] for r in group if key in r["scores"]]
            if vals:
                print(key, len(vals), round(mean(vals), 4))


if __name__ == "__main__":
    main()
