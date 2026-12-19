import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def build():
    sources = {}
    groups = Counter()
    questions = []

    def add(kind, q, ids):
        refs = [list(sources)[i - 1] for i in ids]
        questions.append(
            dict(
                id=f"Q{len(questions) + 1:03}",
                kind=kind,
                question=q,
                expected=refs,
                reference=" ".join(sources[k] for k in refs) or None,
            )
        )

    for i, line in enumerate((ROOT / "corpus.txt").read_text(encoding="utf8").splitlines(), 1):
        dept, body, direct, scenario = line.split("|")
        groups[dept] += 1
        sources[f"{dept}:{groups[dept]}"] = body
        add("Direct", direct, [i])
        add("Scenario", scenario, [i])
    for line in (ROOT / "extra.txt").read_text(encoding="utf8").splitlines():
        refs, q = line.split("|")
        add(
            "Unsupported" if refs == "-" else "Multi-source",
            q,
            [] if refs == "-" else list(map(int, refs.split(","))),
        )
    assert len(set(q["question"].casefold() for q in questions)) == len(questions) == 120
    assert len(set(sources.values())) == 40
    return {"sources": sources, "questions": questions}


if __name__ == "__main__":
    (ROOT / "dataset.json").write_text(json.dumps(build(), indent=2) + "\n", encoding="utf8")
