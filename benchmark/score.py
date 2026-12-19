import asyncio
import json
import math
import os
import re
import statistics
import subprocess
import time
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import mlflow
from dataset import ROOT, build
from langchain_openai import ChatOpenAI
from openai import OpenAI
from ragas import SingleTurnSample
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import AnswerRelevancy
from ragas.metrics._answer_relevance import ResponseRelevanceOutput, ResponseRelevancePrompt
from ragas.metrics._context_precision import NonLLMContextPrecisionWithReference
from ragas.metrics._context_recall import NonLLMContextRecall
from ragas.metrics._string import ExactMatch
from ragas.run_config import RunConfig


class Embed:
    def __init__(self):
        self.proc = subprocess.Popen(
            ["/srv/.venv/bin/python", "/bench/embed.py"],
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )

    def embed_documents(self, texts):
        print(json.dumps(texts), file=self.proc.stdin, flush=True)
        return json.loads(self.proc.stdout.readline())

    def embed_query(self, q):
        return self.embed_documents([q])[0]


data = build()
out = Path("/results")
sources = data["sources"]
variant = os.getenv("VARIANT", "baseline")
original = {}
if variant == "partial":
    prior = json.loads((ROOT / "comparison.json").read_text(encoding="utf8"))["generation"]["after"]
    assert sources == prior["sources"]
    original = {r["id"]: r for r in prior["questions"]}
if variant in ("optimized", "control"):
    frozen = json.loads((ROOT / "report.json").read_text(encoding="utf8"))
    assert sources == frozen["sources"]
    original = {r["id"]: r for r in frozen["questions"]}
judge = os.environ["JUDGE_MODEL"]
if variant == "generation":
    prior = json.loads((ROOT / "comparison.json").read_text(encoding="utf8"))["optimized"]
    judges_by_id = {r["id"]: r.get("judge") for r in prior["questions"]}
precision = NonLLMContextPrecisionWithReference(distance_measure=ExactMatch())
recall = NonLLMContextRecall(_distance_measure=ExactMatch())
embed = Embed()


@lru_cache
def relevance(model):
    llm = ChatOpenAI(
        model=model,
        base_url="https://api.groq.com/openai/v1",
        api_key=os.environ["GROQ_API_KEY"],
        temperature=0,
        max_retries=2,
        timeout=45,
    )
    return AnswerRelevancy(
        llm=LangchainLLMWrapper(llm, run_config=RunConfig(max_retries=2)),
        embeddings=embed,
        strictness=1,
    )


def write(path, report):
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf8"
    )
    temp.replace(path)


def reverse_batch():
    """Use RAGAS's rubric and examples, sending only the missing answers."""
    path = out / "reverse.json"
    if path.exists():
        saved = json.loads(path.read_text())
        if saved["judge"] != judge:
            raise ValueError("Reverse question checkpoint uses another judge")
        return saved["entries"]
    answers = {}
    for case in data["questions"]:
        key = case["id"]
        if not case["expected"] or (out / f"{key}.scored.json").exists():
            continue
        row = json.loads((out / f"{key}.json").read_text())
        if row["mode"] in ("groq", "partial"):
            answers[key] = row["answer"]
    if not answers:
        return {}
    if len(answers) > 36:
        raise ValueError(
            "Use single-question scoring first. This mode is for a small remaining batch."
        )
    prompt = ResponseRelevancePrompt()
    examples = [(a.model_dump(), b.model_dump()) for a, b in prompt.examples]
    schema = ResponseRelevanceOutput.model_json_schema()
    schema["additionalProperties"] = False
    client = OpenAI(
        api_key=os.environ["GROQ_API_KEY"], base_url="https://api.groq.com/openai/v1", timeout=80
    )
    result = client.chat.completions.create(
        model=judge,
        temperature=0,
        reasoning_effort="low",
        max_completion_tokens=3200,
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "reverse_questions",
                "strict": True,
                "schema": dict(
                    type="object",
                    properties=dict.fromkeys(answers, schema),
                    required=list(answers),
                    additionalProperties=False,
                ),
            },
        },
        messages=[
            {
                "role": "system",
                "content": prompt.instruction
                + "\nExamples: "
                + json.dumps(examples)
                + "\nProcess each ID independently. Return one concise question per answer and noncommittal as integer 0 or 1. Do not combine answers.",
            },
            {"role": "user", "content": json.dumps(answers)},
        ],
    )
    output = json.loads(result.choices[0].message.content)
    if output.keys() != answers.keys():
        raise ValueError("Missing reverse questions")
    entries = {k: dict(answer=v, response=output[k]) for k, v in answers.items()}
    write(path, dict(judge=judge, entries=entries))
    return entries


async def score(row):
    expected = row["expected"]
    if not expected:
        return {}
    sample = SingleTurnSample(
        user_input=row["question"],
        response=row["answer"],
        reference=row["reference"],
        retrieved_contexts=[sources[i] for i in row["retrieved"]],
        reference_contexts=[sources[i] for i in expected],
    )
    values = {"context_precision": 0.0, "context_recall": 0.0}
    if row["retrieved"]:
        values.update(
            context_precision=round(float(await precision.single_turn_ascore(sample)), 6),
            context_recall=round(float(await recall.single_turn_ascore(sample)), 6),
        )
    if row["mode"] in ("groq", "partial"):
        if row.get("reused"):
            prior = original[row["id"]]
            assert all(
                row[k] == prior[k]
                for k in ("question", "answer", "retrieved", "cited", "generator")
            )
            values["answer_relevancy"] = prior["scores"]["answer_relevancy"]
            if variant == "partial":
                row["judge"] = prior["judge"]
            return values
        row["judge"] = (
            os.getenv("REMAINING_JUDGE") or judges_by_id[row["id"]]
            if variant == "generation"
            else judge
        )
        if row["id"] in batch:
            entry = batch[row["id"]]
            if entry["answer"] != row["answer"]:
                raise ValueError("Stale reverse question")
            response = ResponseRelevanceOutput.model_validate(entry["response"])
            if not response.question.strip() or response.noncommittal not in (0, 1):
                raise ValueError("Invalid reverse question")
            row.update(
                judge=judge,
                relevancy_batch_size=len(batch),
                reverse_question=response.question,
                noncommittal=response.noncommittal,
            )
            value = float(relevance(judge)._calculate_score([response], sample.to_dict()))
        else:
            value = float(await relevance(row["judge"]).single_turn_ascore(sample))
        if not math.isfinite(value):
            raise ValueError("Undefined answer relevancy")
        values["answer_relevancy"] = round(value, 6)
    return values


async def main():
    cases = data["questions"]
    selected = set(filter(None, os.getenv("SCORE_IDS", "").split(",")))
    if selected:
        cases = [c for c in cases if c["id"] in selected]
        if {c["id"] for c in cases} != selected:
            raise ValueError("Unknown question ID")
    if variant == "generation":
        # Score available Qwen assignments while the separate judge verifies claims.
        cases = sorted(cases, key=lambda c: judges_by_id[c["id"]] == "openai/gpt-oss-120b")
    last = time.monotonic()
    while True:
        done = []
        for case in cases:
            key = case["id"]
            entry = out / (key + ".json")
            saved = out / (key + ".scored.json")
            if not entry.exists():
                continue
            row = json.loads(entry.read_text())
            if not all(row[k] == v for k, v in case.items()):
                raise ValueError("Stale fixture " + key)
            if saved.exists():
                previous = json.loads(saved.read_text())
                if not all(previous[k] == v for k, v in row.items()):
                    raise ValueError("Stale score for " + key)
                if "answer_relevancy" in previous["scores"] and not previous.get("judge"):
                    previous["judge"] = os.environ["PRIOR_JUDGE"]
                done.append(previous)
                continue
            try:
                row["scores"] = await score(row)
            except Exception as e:
                print(key, "failed", type(e).__name__, getattr(e, "status_code", None))
                if "RPD" in str(e) or "TPD" in str(e):
                    print(re.findall(r"try again in [0-9hms.]+", str(e)))
                    raise RuntimeError("Daily judge request limit reached") from None
                if not done:
                    raise
                await asyncio.sleep(12)
                continue
            write(saved, row)
            done.append(row)
            last = time.monotonic()
            print(key, row["scores"])
            if "answer_relevancy" in row["scores"] and not row.get("reused") and key not in batch:
                await asyncio.sleep(4 if variant == "generation" else 6)
        if len(done) == len(cases):
            break
        if time.monotonic() - last > 180:
            raise RuntimeError("Missing cases. Resume after generation.")
        await asyncio.sleep(3)
    if selected:
        print("Saved individual scores only", len(done))
        return
    done.sort(key=lambda row: row["id"])
    summary = {}
    for k in ["answer_relevancy", "context_precision", "context_recall"]:
        vals = [r["scores"][k] for r in done if k in r["scores"]]
        summary[k] = statistics.mean(vals)
        summary[k + "_n"] = len(vals)
    summary["correct_abstentions"] = sum(
        r["mode"] == "abstained" and not r["expected"] for r in done
    )
    summary["false_abstentions"] = sum(
        r["mode"] == "abstained" and bool(r["expected"]) for r in done
    )
    judges = sorted({r["judge"] for r in done if r.get("judge")})
    generators = sorted({r["generator"] for r in done})
    report = dict(
        variant=variant,
        created=datetime.now(timezone.utc).isoformat(),
        judge=", ".join(judges),
        generator=", ".join(generators),
        strictness=1,
        summary=summary,
        sources=sources,
        questions=done,
    )
    write(out / "report.json", report)
    print(summary)
    mlflow.set_tracking_uri("file:./mlruns")
    mlflow.set_experiment("Atlas retrieval benchmark")
    with mlflow.start_run(run_name=variant):
        mlflow.log_params(
            dict(
                judge=report["judge"],
                generator=report["generator"],
                strictness=1,
                embedding="BAAI/bge-small-en-v1.5",
                ragas="0.2.15",
            )
        )
        mlflow.log_metrics(summary)
        mlflow.log_dict(report, "benchmark.json")


if __name__ == "__main__":
    try:
        batch = (
            reverse_batch()
            if variant == "generation" and os.getenv("BATCH_REMAINING") == "1"
            else {}
        )
        asyncio.run(main())
    finally:
        embed.proc.terminate()
