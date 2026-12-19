import json
from collections import Counter
from test_atlas import client, cleanup, login
from benchmark.dataset import ROOT, build
from benchmark.publish import validate


def test_benchmark():
    data = build()
    assert json.loads((ROOT / "dataset.json").read_text(encoding="utf8")) == data
    assert Counter(q["kind"] for q in data["questions"]) == {
        "Direct": 40,
        "Scenario": 40,
        "Multi-source": 20,
        "Unsupported": 20,
    }
    for q in data["questions"]:
        expected = q["expected"]
        assert len(set(expected)) == len(expected)
        assert (
            len(expected)
            == {"Direct": 1, "Scenario": 1, "Multi-source": 2, "Unsupported": 0}[q["kind"]]
        )
        assert q["reference"] == (" ".join(data["sources"][ref] for ref in expected) or None)


def test_dashboard_access(client):
    assert client.get("/api/evaluation").status_code == 401
    login(client, "eval-test")
    response = client.get("/api/evaluation")
    assert response.status_code == 200
    report = response.json()
    validate(report)
    assert "password" not in report
    assert "GROQ_API_KEY" not in response.text
    from benchmark.compare import check

    comparison = client.get("/api/evaluation?compare=true").json()
    check(comparison)
    assert comparison["baseline"] == report


def test_expansion_is_bounded_and_preserves_codes():
    from atlas.search import rewrite

    for q in ("PAY-P2-504", "P20", "A corporate credit card", "Office hours?"):
        assert rewrite(q) == q
    query = "Lost my building card after using the privacy booth. P2 incident PAY-504"
    result = rewrite(query)
    assert result.startswith(query)
    assert "priority two" in result and "access badge" in result and "quiet booth" in result
    assert rewrite("P1 P2 P3 P4 WFH PTO").count(" | ") == 4


def test_search_only_expansion(client):
    from test_atlas import upload, ask

    org = login(client, "aliases")
    upload(client, org, "Quiet booths may be reserved by employees.", "workplace.txt")
    response = ask(client, "Focus pod?")
    assert response["question"] == "Focus pod?"
    assert response["stats"]["expanded"]
    assert response["refs"][0]["name"] == "workplace.txt"
