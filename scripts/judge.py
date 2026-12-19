# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["ragas==0.2.15","langchain-openai>=0.2,<0.4","mlflow-skinny>=2.18,<3","httpx","langchain>=0.3,<0.4","langchain-community>=0.3,<0.4"]
# ///
"""Optional external judge. Run only on a clean synthetic demo with approved provider access."""

import argparse
import asyncio
import json
import os
import statistics
import math
import hashlib
import httpx
import mlflow
from langchain_openai import ChatOpenAI
from ragas import SingleTurnSample
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import Faithfulness


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-synthetic-evidence", action="store_true", required=True)
    parser.parse_args()
    llm = ChatOpenAI(
        model=os.environ["JUDGE_MODEL"],
        base_url="https://api.groq.com/openai/v1",
        api_key=os.environ["GROQ_API_KEY"],
        temperature=0,
    )
    metric = Faithfulness(llm=LangchainLLMWrapper(llm))
    scores = []
    base = os.environ.get("ATLAS_URL", "http://127.0.0.1:8080")
    with httpx.Client(base_url=base+"/api/", timeout=90) as c:
        if not c.get("health").json()["demo"]:
            raise RuntimeError("Seeded demo required")
        login = c.post(
            "auth/login",
            json={"slug": "acme", "email": "demo@acme.test", "password": "atlas-demo-2026"},
        )
        login.raise_for_status()
        c.headers.update({"Authorization": "Bearer " + login.json()["token"]})
        if not c.get("me").json()["groq"]:
            raise RuntimeError("Enable generation before scoring")
        docs = c.get("documents").raise_for_status().json()
        expected = {
            "Employee handbook.txt": "0520adf662f06b208952e4102a3cb1599c4e11d3c414f846843080639814cb88",
            "Workplace guide.txt": "5b64f53733477ef2b3e7f39712b5e6ca37fbb406ab19852c70b48062742452bd",
            "IT support.txt": "e841a3c703ee53fc554713b279d7fce804b69ce028ac6d4637a27e5437d433d3",
            "Expense guidelines.txt": "8f184cf7a0cc8a1413f737af0e568643529bf84a637d4c9aa8b73a5408a041f2",
        }
        if {d["name"] for d in docs if d["active"]} != set(expected) or len(docs)!=4 or any(d["version"] != 1 for d in docs):
            raise RuntimeError("Expected only the four original synthetic demo files")
        originals = {}
        for d in docs:
            data = c.get("documents/"+d["id"]).raise_for_status().content
            if hashlib.sha256(data).hexdigest() != expected[d["name"]]:
                raise RuntimeError("Document differs from demo fixture")
            originals[d["id"]] = (d["name"],data.decode().splitlines())
        print("Verified four original synthetic files")
        records = []
        for question in [
            "How many days of leave carry forward?",
            "What are the office hours?",
            "When do I submit travel expenses?",
            "How can I renew VPN access?",
            "What is the relocation benefit?",
            "How many days of paid leave do I get for adopting a pet?",
        ]:
            result = c.post("ask", json={"question": question})
            result.raise_for_status()
            t = result.json()
            for r in t["refs"]:
                name, lines = originals[r["doc"]]
                if r["name"]!=name or r["version"]!=1 or r["page"]<1 or lines[r["page"]-1]!=r["text"]:
                    raise RuntimeError("Citation does not match original")
            records.append({"question":question,"answer":t["answer"],"stats":t["stats"],"references": [
                {"name":r["name"],"line":r["page"],"excerpt":r["text"]} for r in t["refs"]]})
            print(json.dumps(records[-1]))
        for record in records:
            if not record["references"]:
                continue
            sample = SingleTurnSample(
                user_input=record["question"],
                response=record["answer"],
                retrieved_contexts=[r["excerpt"] for r in record["references"]],
            )
            score = float(await metric.single_turn_ascore(sample))
            if not math.isfinite(score):
                raise RuntimeError("Judge returned no usable score")
            scores.append(score)
            record["faithfulness"]=score
            print(json.dumps({"faithfulness":score}))
    if not scores:
        raise RuntimeError("No cited answers")
    mlflow.set_tracking_uri("file:./mlruns")
    mlflow.set_experiment("Atlas synthetic citation checks")
    with mlflow.start_run():
        mlflow.log_param("judge", os.environ["JUDGE_MODEL"])
        summary = {
            "mean_faithfulness": statistics.mean(scores),
            "scored": len(scores),
            "abstained": len(records) - len(scores),
        }
        mlflow.log_metrics(summary)
        mlflow.log_dict({"judge":os.environ["JUDGE_MODEL"],"results":records,"summary":summary},"evaluation.json")
        print(json.dumps(summary))


if __name__ == "__main__":
    asyncio.run(main())
