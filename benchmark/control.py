"""Regenerate against the frozen old context only where retrieval changed."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

from dataset import ROOT, build

from atlas.db import cfg
from atlas.search import generate

old = json.loads((ROOT / "report.json").read_text(encoding="utf8"))
data = build()
assert old["sources"] == data["sources"] and cfg.groq_api_key
out = Path("/results")
for previous, case in zip(old["questions"], data["questions"], strict=True):
    key = case["id"]
    assert all(previous[k] == v for k, v in case.items())
    current = json.loads(Path("/optimized", key + ".json").read_text())
    path = out / (key + ".json")
    if path.exists():
        continue
    result = {k: v for k, v in previous.items() if k != "scores"}
    result.update(reused=current["reused"], tokens=0, ms=None, search_query=case["question"])
    if not current["reused"]:
        assert cfg.groq_model == current["generator"]
        rows = [(SimpleNamespace(body=data["sources"][k]), None) for k in previous["retrieved"]]
        start = time.monotonic()
        answer, indices, tokens, mode = generate(case["question"], rows)
        result.pop("judge", None)
        result.update(
            answer=answer,
            mode=mode,
            tokens=tokens,
            generator=cfg.groq_model,
            cited=[previous["retrieved"][i] for i in indices],
        )
        print(key, mode, flush=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result))
    tmp.replace(path)
    if not current["reused"]:
        time.sleep(max(0, 6.5 - (time.monotonic() - start)))
