"""Run only generated fixtures against a private, disposable Atlas database."""

import json
import os
import re
import time
from pathlib import Path

from dataset import ROOT, build
from sqlalchemy.orm import Session

from atlas.db import Chunk, Doc, Org, User, cfg, engine, init
from atlas.ingest import encoder, split
from atlas.search import generate, retrieve, rewrite

assert cfg.database_url == "sqlite:////tmp/bench.db" and cfg.models and cfg.groq_api_key
data = build()
out = Path("/results")
comparison = os.getenv("COMPARE") == "1"
generation = os.getenv("VARIANT") == "generation"
if generation:
    assert not comparison
    prior_run = json.loads((ROOT / "comparison.json").read_text(encoding="utf8"))["optimized"]
    assert prior_run["sources"] == data["sources"]
    prior_rows = {r["id"]: r for r in prior_run["questions"]}
baseline = {}
if comparison:
    original = json.loads((ROOT / "report.json").read_text(encoding="utf8"))
    assert original["sources"] == data["sources"]
    baseline = {r["id"]: r for r in original["questions"]}
init()
with Session(engine, expire_on_commit=False) as s:
    org = Org(slug="benchmark", name="Benchmark")
    s.add(org)
    s.flush()
    user = User(
        org=org.id,
        email="test@example.invalid",
        role="employee",
        dept="General",
        password="disabled",
    )
    s.add(user)
    for dept in sorted(set(k.split(":")[0] for k in data["sources"])):
        raw = "\n".join(v for k, v in data["sources"].items() if k.startswith(dept + ":")).encode()
        doc = Doc(
            org=org.id,
            name=dept + ".txt",
            dept="All",
            version=1,
            digest="fixture",
            size=len(raw),
            active=True,
            state="ready",
            model="bge",
        )
        s.add(doc)
        s.flush()
        parts = split(doc.name, raw)
        for (page, text), vec in zip(parts, encoder().embed([p[1] for p in parts]), strict=True):
            assert data["sources"][f"{dept}:{page}"] == text
            s.add(Chunk(org=org.id, doc=doc.id, page=page, body=text, embedding=vec.tolist()))
    s.commit()

    def complete(case, rows, elapsed):
        path = out / (case["id"] + ".json")
        keys = [f"{d.name[:-4]}:{c.page}" for c, d in rows]
        if generation:
            case = dict(case, search_query=rewrite(case["question"]), reused=False)
        if comparison:
            previous = baseline[case["id"]]
            assert all(previous[k] == v for k, v in case.items())
            case = dict(case, search_query=rewrite(case["question"]), reused=False)
            if keys == previous["retrieved"]:
                result = {**previous, **case, "reused": True, "ms": None, "tokens": 0}
                result.pop("scores")
                result["retrieval_ms"] = round(elapsed * 1000, 2)
                path.with_suffix(".tmp").write_text(json.dumps(result))
                path.with_suffix(".tmp").replace(path)
                return False
            if os.getenv("PREVIEW"):
                print(case["id"], previous["retrieved"], keys, flush=True)
                return False
        for attempt in range(4):
            try:
                start = time.monotonic()
                answer, indices, tokens, mode = generate(case["question"], rows)
                break
            except Exception as e:
                status = getattr(e, "status_code", None)
                print(case["id"], type(e).__name__, status, flush=True)
                if status in (400, 404):
                    print("Provider error code", getattr(e, "code", None), flush=True)
                    return
                if status == 429:
                    print(
                        "Limit",
                        re.findall(
                            r"TPD|TPM|RPD|RPM|[Ll]imit \d+|Used \d+|Requested \d+|try again in [0-9hms.]+",
                            str(e),
                        ),
                        flush=True,
                    )
                    if "RPD" in str(e) or "TPD" in str(e):
                        raise RuntimeError(
                            "Daily generation quota reached. Resume later."
                        ) from None
                if status in (401, 403):
                    raise RuntimeError("Check Groq authorization") from None
                if attempt == 3 or os.getenv("ONLY_CASE"):
                    return
                time.sleep(30 * (attempt + 1) if status == 429 else 3)
        result = dict(
            **case,
            answer=answer,
            retrieved=keys,
            cited=[keys[i] for i in indices],
            tokens=tokens,
            mode=mode,
            ms=round(1000 * (time.monotonic() - start + elapsed)),
            generator=cfg.groq_model,
            retrieval_ms=round(elapsed * 1000, 2),
        )
        path.with_suffix(".tmp").write_text(json.dumps(result))
        path.with_suffix(".tmp").replace(path)
        print(case["id"], mode, flush=True)
        return True

    for case in data["questions"]:
        if generation:
            cfg.groq_model = prior_rows[case["id"]]["generator"]
        if os.getenv("ONLY_CASE") and case["id"] != os.environ["ONLY_CASE"]:
            continue
        saved = out / (case["id"] + ".json")
        if generation and os.getenv("REMAINING_GENERATOR"):
            cfg.groq_model = os.environ["REMAINING_GENERATOR"]
        if saved.exists():
            prior = json.loads(saved.read_text())
            if (
                not prior.get("reused")
                and prior["generator"]
                not in (
                    cfg.groq_model,
                    os.getenv("PRIOR_GENERATOR"),
                    prior_rows[case["id"]]["generator"] if generation else None,
                )
            ) or not all(prior[k] == v for k, v in case.items()):
                raise RuntimeError("Use an empty results directory for changed fixtures or models.")
            continue
        start = time.monotonic()
        rows = retrieve(
            s, user, case["question"], "optimized" if comparison or generation else "rerank"
        )
        if complete(case, rows, time.monotonic() - start):
            time.sleep(max(0, (3.5 if generation else 6.2) - (time.monotonic() - start)))
    if not os.getenv("ONLY_CASE") and not os.getenv("PREVIEW"):
        assert len(list(out.glob("Q???.json"))) == 120
