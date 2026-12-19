"""Replay the unchanged first pass, then run Atlas's new recovery stage."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

from groq import Groq

from atlas.db import cfg
from atlas.search import question_parts, recover_partial


def main():
    prior = json.loads(Path("benchmark/comparison.json").read_text())["generation"]["after"]
    output = Path("/results")
    client = Groq(api_key=cfg.groq_api_key, timeout=30, max_retries=0)
    for row in prior["questions"]:
        target = output / (row["id"] + ".json")
        if target.exists():
            continue
        item = {
            k: v for k, v in row.items() if k not in ("scores", "audit", "judge", "ms", "tokens")
        }
        item.update(reused=True, tokens=0, ms=None)
        if row["mode"] == "abstained":
            candidates = [
                (SimpleNamespace(body=prior["sources"][key]), None) for key in row["retrieved"]
            ]
            cfg.groq_model = os.environ.get("RECOVERY_MODEL") or row["generator"]
            answer, ids, tokens, mode = recover_partial(row["question"], candidates, client, 0)
            if candidates and question_parts(row["question"]):
                if not tokens:
                    raise RuntimeError(
                        "Recovery unavailable. Resume after checking provider limits."
                    )
                item.update(generator=cfg.groq_model, reused=False)
                print(row["id"], answer, ids, mode, tokens)
            item.update(
                answer=answer, mode=mode, tokens=tokens, cited=[row["retrieved"][i] for i in ids]
            )
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(item))
        temp.replace(target)
    print("Replayed", len(prior["questions"]), "cases")


if __name__ == "__main__":
    main()
