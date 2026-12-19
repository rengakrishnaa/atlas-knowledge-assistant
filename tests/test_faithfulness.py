import json

import pytest

from benchmark.calibrate import CONTROLS, RUBRIC, assess, records, replay_report
from benchmark.compare import attach_checks
from benchmark.faithfulness import MODEL, digest, payload, validate_claims

SOURCES = {"A": "Domestic lodging up to $180.", "B": "International lodging up to $250."}
ROW = dict(
    question="What can I claim?",
    answer="Domestic up to $180. International up to $250.",
    mode="groq",
    generator="different-model",
    cited=["A"],
    retrieved=["A", "B"],
    expected=["A", "B"],
    scores={},
)


def test_calibration_fails_closed_on_false_accept_or_missing_label():
    verdicts = {f"C{i}": item[3] for i, item in enumerate(CONTROLS)}
    records = dict.fromkeys(verdicts)
    assert assess(records, verdicts)["enabled"]
    verdicts["C1"] = True
    assert not assess(records, verdicts)["enabled"]
    verdicts.pop("C1")
    with pytest.raises(ValueError):
        assess(records, verdicts)


def test_replay_requires_exact_excerpt_and_keeps_raw_claims():
    old = dict(ROW, id="case", mode="abstained", cited=[])
    disputed = dict(ROW, id="review", audit=dict(score=0.5, claims=CLAIMS))
    prior = dict(sources=SOURCES, questions=[old, disputed])
    entries = records(prior)
    labels = {f"C{i}": c[3] for i, c in enumerate(CONTROLS)}
    verdicts = dict(labels, review_1=True)
    calibration = dict(
        entries=entries,
        labels=labels,
        model=MODEL,
        rubric=RUBRIC,
        verdicts=verdicts,
        summary=assess(entries, verdicts),
    )
    excerpt = dict(
        old,
        mode="partial",
        reused=False,
        cited=["A"],
        answer="Partial answer from the available policies:\n\n" + SOURCES["A"],
    )
    replay = dict(sources=SOURCES, questions=[excerpt, dict(disputed, reused=True)], summary={})
    report = replay_report(prior, replay, calibration)
    assert report["questions"][0]["audit"]["score"] == 1
    review = report["questions"][1]["audit"]
    assert review["score"] == 0.5 and review["claims"][1]["review"] is True
    assert "review" not in CLAIMS[1]
    excerpt["answer"] += " This rate is guaranteed."
    with pytest.raises(AssertionError):
        replay_report(prior, replay, calibration)


CLAIMS = [
    {"text": "Domestic up to $180.", "evidence": ["A"]},
    {"text": "International up to $250.", "evidence": []},
]


def test_judge_sees_only_citations_and_cannot_self_grade():
    record = payload(ROW, SOURCES)
    assert record == dict(
        question=ROW["question"], answer=ROW["answer"], passages={"A": SOURCES["A"]}
    )
    assert digest(record) != digest(payload(dict(ROW, cited=["B"]), SOURCES))
    assert digest(record) != digest(payload(dict(ROW, answer="Other answer"), SOURCES))
    with pytest.raises(ValueError):
        payload(dict(ROW, generator=MODEL), SOURCES)
    assert validate_claims(CLAIMS, record) == 0.5
    for claims in ([], [{"text": "claim", "evidence": ["B"]}], [{"text": "", "evidence": []}]):
        with pytest.raises(ValueError):
            validate_claims(claims, record)


def test_abstentions_do_not_inflate_claim_support(tmp_path):
    missed = dict(ROW, mode="abstained", cited=[], scores={})
    unknown = dict(missed, expected=[], scores={})
    report = dict(sources=SOURCES, questions=[ROW, missed, unknown], summary={})
    key = digest(payload(ROW, SOURCES))
    with pytest.raises(FileNotFoundError):
        attach_checks(report, tmp_path)
    (tmp_path / (key + ".json")).write_text(
        json.dumps(dict(claims=CLAIMS, model=MODEL, score=0.5, digest=key))
    )
    enriched = attach_checks(report, tmp_path)
    assert enriched["summary"] == {
        "faithfulness": 0.5,
        "faithfulness_n": 1,
        "citation_recall": 0.25,
        "citation_recall_n": 2,
    }
    assert ROW["scores"] == {}
    assert "audit" not in enriched["questions"][1]
    assert enriched["questions"][2]["scores"] == {}
