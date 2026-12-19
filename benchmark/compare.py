"""Re-evaluate rankings, regenerate changed inputs and publish matched comparisons."""

import argparse
import json
import os
import subprocess
from copy import deepcopy
from statistics import mean

if __package__:
    from .calibrate import replay_report
    from .dataset import ROOT
    from .faithfulness import MODEL, digest, payload, validate_claims
    from .publish import validate
else:
    from calibrate import replay_report
    from dataset import ROOT
    from faithfulness import MODEL, digest, payload, validate_claims
    from publish import validate

CACHE = ROOT.parent / ".data"


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def attach_checks(report, directory):
    """Keep archived scores immutable and bind each verdict to its exact inputs."""
    enriched = deepcopy(report)
    for row in enriched["questions"]:
        if row["mode"] in ("groq", "partial"):
            record = payload(row, report["sources"])
            row["audit"] = load(directory / (digest(record) + ".json"))
        if row["expected"]:
            row["scores"]["citation_recall"] = len(set(row["expected"]) & set(row["cited"])) / len(
                row["expected"]
            )
            if row.get("audit"):
                row["scores"]["faithfulness"] = row["audit"]["score"]
    for key in ("faithfulness", "citation_recall"):
        values = [r["scores"][key] for r in enriched["questions"] if key in r["scores"]]
        enriched["summary"][key] = mean(values) if values else None
        enriched["summary"][key + "_n"] = len(values)
    return enriched


def check_generation(runs):
    before, after = (runs["generation"][k] for k in ("before", "after"))
    for report in (before, after):
        validate(report)
        for row in report["questions"]:
            if row["mode"] in ("groq", "partial"):
                record = payload(row, report["sources"])
                audit = row["audit"]
                assert audit["digest"] == digest(record) and audit["model"] == MODEL
                assert audit["score"] == validate_claims(audit["claims"], record)
            else:
                assert "audit" not in row
            scores = row["scores"]
            if row["expected"]:
                assert scores["citation_recall"] == len(
                    set(row["expected"]) & set(row["cited"])
                ) / len(row["expected"])
                assert scores.get("faithfulness") == row.get("audit", {}).get("score")
        for key in ("faithfulness", "citation_recall"):
            vals = [r["scores"][key] for r in report["questions"] if key in r["scores"]]
            assert report["summary"][key + "_n"] == len(vals)
            assert report["summary"][key] == (mean(vals) if vals else None)
    for original, old, new in zip(
        runs["optimized"]["questions"], before["questions"], after["questions"], strict=True
    ):
        assert all(old[k] == v for k, v in original.items() if k != "scores")
        assert original["scores"].items() <= old["scores"].items()
        assert new["reused"] is False
        assert old["search_query"] == new["search_query"]


def check(runs):
    if "partial" in runs:
        replay = runs["partial"]
        validate(replay["after"])
        assert replay["after"] == replay_report(
            runs["generation"]["after"], replay["after"], replay["calibration"]
        )
    if "generation" in runs:
        check_generation(runs)
    for name in ("baseline", "control", "optimized"):
        validate(runs[name])
    unsupported = {
        q["id"]: q["question"] for q in runs["baseline"]["questions"] if not q["expected"]
    }
    for replay in runs.get("grounding", []):
        rows = [r for r in replay["checks"] if r["id"].startswith("Q")]
        assert len(rows) == len(unsupported)
        assert {r["id"]: r["question"] for r in rows} == unsupported
    for old, control, new in zip(
        runs["baseline"]["questions"],
        runs["control"]["questions"],
        runs["optimized"]["questions"],
        strict=True,
    ):
        same = old["retrieved"] == new["retrieved"]
        assert same == new["reused"] == control["reused"]
        assert old["retrieved"] == control["retrieved"]
        assert new["search_query"].startswith(new["question"])
        for row in [new, control]:
            if same:
                for k in ("answer", "cited", "scores", "mode", "generator", "judge"):
                    assert row.get(k) == old.get(k), (k, row["id"])
            else:
                assert new["generator"] == control["generator"]
                if new.get("judge") and control.get("judge"):
                    assert new["judge"] == control["judge"]


def publish(generation=False, partial=False):
    runs = {"baseline": load(ROOT / "report.json")}
    previous = load(ROOT / "comparison.json") if (ROOT / "comparison.json").exists() else {}
    for name in ("control", "optimized"):
        runs[name] = previous[name] if generation or partial else load(CACHE / name / "report.json")
        assert runs[name]["variant"] == name
    if (ROOT / "grounding.json").exists():
        runs["grounding"] = load(ROOT / "grounding.json")
    elif "grounding" in previous:
        runs["grounding"] = previous["grounding"]
    if generation:
        folder = CACHE / "generation"
        runs["generation"] = {
            "before": attach_checks(runs["optimized"], folder / "claims"),
            "after": attach_checks(load(folder / "report.json"), folder / "claims"),
        }
    elif "generation" in previous and previous["optimized"] == runs["optimized"]:
        runs["generation"] = previous["generation"]
    if partial:
        folder = CACHE / "partial"
        calibration = load(folder / "calibration.json")
        after = replay_report(
            runs["generation"]["after"], load(folder / "report.json"), calibration
        )
        runs["partial"] = dict(after=after, calibration=calibration)
        print("partial", after["summary"])
    elif "partial" in previous and previous["generation"] == runs.get("generation"):
        runs["partial"] = previous["partial"]
    check(runs)
    for name in ("baseline", "control", "optimized"):
        print(name, runs[name]["summary"])
    if generation:
        for name, report in runs["generation"].items():
            print(name, report["summary"])
    tmp = ROOT / "comparison.tmp"
    tmp.write_text(json.dumps(runs, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    tmp.replace(ROOT / "comparison.json")


def run_partial(resume, judge):
    os.chdir(ROOT.parent)
    folder = CACHE / "partial"
    if folder.exists() and any(folder.iterdir()) and not resume:
        raise RuntimeError("Archive .data/partial or use --resume for this experiment.")
    folder.mkdir(exist_ok=True, parents=True)
    compose = ["docker", "compose", "run", "--rm", "--no-deps", "-v", f"{folder}:/results"]
    if not (folder / "calibration.json").exists():
        subprocess.run(compose + ["app", "python", "-u", "benchmark/calibrate.py"], check=True)
    subprocess.run(
        compose + ["-e", "PYTHONPATH=/srv", "app", "python", "-u", "benchmark/partial.py"],
        check=True,
    )
    subprocess.run(
        compose + ["-e", "VARIANT=partial", "-e", f"JUDGE_MODEL={judge}", "benchmark"], check=True
    )


def run_generation(resume, remaining_generator=None, remaining_judge=None, batch=False):
    """Use a new SQLite database and the optimized run's model assignments."""
    os.chdir(ROOT.parent)
    out = CACHE / "generation"
    if out.exists() and any(out.iterdir()) and not resume:
        raise RuntimeError("Archive .data/generation or use --resume for an interrupted run.")
    out.mkdir(parents=True, exist_ok=True)
    compose = [
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "-v",
        f"{out}:/results",
        "-e",
        "VARIANT=generation",
        "-e",
        "HF_HUB_OFFLINE=1",
    ]
    if remaining_generator:
        compose += ["-e", f"REMAINING_GENERATOR={remaining_generator}"]
    if remaining_judge:
        compose += ["-e", f"REMAINING_JUDGE={remaining_judge}"]
    if batch:
        compose += ["-e", "BATCH_REMAINING=1", "-e", f"JUDGE_MODEL={MODEL}"]
    subprocess.run(
        compose
        + [
            "-e",
            "DATA_DIR=/tmp",
            "-e",
            "PYTHONPATH=/srv",
            "-e",
            "DATABASE_URL=sqlite:////tmp/bench.db",
            "-e",
            "MODELS=true",
            "app",
            "python",
            "-u",
            "benchmark/collect.py",
        ],
        check=True,
    )
    subprocess.run(compose + ["app", "python", "-u", "benchmark/faithfulness.py"], check=True)
    subprocess.run(compose + ["benchmark"], check=True)


def execute():
    os.chdir(ROOT.parent)
    compose = ["docker", "compose", "run", "--rm", "--no-deps"]
    for name in ("optimized", "control"):
        out = CACHE / name
        if out.exists() and any(out.iterdir()) and not args.resume:
            raise RuntimeError(f"Archive {out} before a new experiment.")
        out.mkdir(exist_ok=True, parents=True)
    for name in ("optimized", "control"):
        app = compose + [
            "-v",
            f"{ROOT}:/bench:ro",
            "-v",
            f"{ROOT.parent / 'atlas'}:/srv/atlas:ro",
            "-v",
            f"{CACHE / name}:/results",
            "-e",
            "DATA_DIR=/tmp",
            "-e",
            "PYTHONPATH=/srv",
            "-e",
            "DATABASE_URL=sqlite:////tmp/bench.db",
            "-e",
            "MODELS=true",
            "-e",
            f"GROQ_MODEL={args.model}",
        ]
        if name == "control":
            app += ["-v", f"{CACHE / 'optimized'}:/optimized:ro"]
            script = "control.py"
        else:
            app += ["-e", "COMPARE=1"]
            script = "collect.py"
        subprocess.run(app + ["app", "python", "-u", f"/bench/{script}"], check=True)
        subprocess.run(
            compose
            + [
                "-e",
                f"VARIANT={name}",
                "-e",
                f"JUDGE_MODEL={args.judge}",
                "-v",
                f"{CACHE / name}:/results",
                "benchmark",
            ],
            check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-synthetic-evidence", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--generation", action="store_true")
    parser.add_argument(
        "--partial", action="store_true", help="Publish completed partial-answer replay"
    )
    parser.add_argument("--remaining-generator")
    parser.add_argument("--remaining-judge")
    parser.add_argument("--batch-remaining", action="store_true")
    parser.add_argument("--model", default="qwen/qwen3.8-27b")
    parser.add_argument("--judge", default="qwen/qwen3.8-27b")
    args = parser.parse_args()
    if args.partial and args.generation:
        parser.error("Choose one experiment")
    if args.remaining_generator == MODEL:
        parser.error("The claim verifier cannot also be the answer generator.")
    if args.batch_remaining and args.remaining_judge:
        parser.error("Batched relevancy has a fixed judge. Omit --remaining-judge.")
    if (args.remaining_generator or args.remaining_judge or args.batch_remaining) and not (
        args.generation and args.resume and args.send_synthetic_evidence
    ):
        parser.error("Model overrides require --generation --resume --send-synthetic-evidence.")
    if args.send_synthetic_evidence:
        if args.partial:
            run_partial(args.resume, args.judge)
        elif args.generation:
            run_generation(
                args.resume, args.remaining_generator, args.remaining_judge, args.batch_remaining
            )
        else:
            execute()
    publish(args.generation, args.partial)
