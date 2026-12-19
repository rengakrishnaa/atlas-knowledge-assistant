"""Isolated public portfolio service. No users, external AI calls or stored questions."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from .db import Base, Chunk, Doc, cfg, ident, pg
from .search import generate, ref, retrieve

if pg or cfg.models or cfg.groq_api_key or cfg.production or cfg.bucket:
    raise RuntimeError("Showcase must run separately with SQLite and no model or storage access")

report_path = Path("benchmark/comparison.json")
sample = json.loads(report_path.read_text(encoding="utf8"))["partial"]["after"]
corpus = sample["sources"]
examples = {item["question"].casefold(): item for item in sample["questions"]}
visitor = SimpleNamespace(org="sample", dept="All")
database = create_engine("sqlite:////tmp/atlas-showcase.db")
Base.metadata.create_all(database)
library = {}
references = {}
with Session(database) as session:
    for key, text in corpus.items():
        name, line = key.split(":")
        library.setdefault(name, []).append(text)
        doc = Doc(
            id=name,
            name=name + ".txt",
            org=visitor.org,
            dept="All",
            active=True,
            state="ready",
            version=1,
            digest="synthetic",
            size=0,
        )
        chunk = Chunk(org=visitor.org, id=key, doc=name, page=int(line), body=text)
        session.merge(doc)
        session.merge(chunk)
        references[key] = ref(chunk, doc)
    session.commit()

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method == "POST":
        length = request.headers.get("content-length", "")
        if not length.isdecimal() or len(length) > 5 or int(length) > 10000:
            return Response(status_code=413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    return response


@app.get("/api/health")
def health():
    return {"showcase": True, "ok": True}


@app.get("/api/documents")
def documents():
    return [
        dict(
            id=k,
            name=k + ".txt",
            state="ready",
            active=True,
            version=1,
            dept="All",
            count=len(v),
            error="",
            created=report_path.stat().st_mtime,
        )
        for k, v in library.items()
    ]


@app.get("/api/documents/{key}")
def download(key: str):
    if key not in library:
        raise HTTPException(404)
    return Response("\n".join(library[key]), media_type="application/octet-stream")


@app.get("/api/evaluation")
def evaluation():
    return Response(report_path.read_bytes(), media_type="application/json")


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1500)
    thread: str | None = Field(None, max_length=64)


@app.post("/api/ask")
def ask(body: Question):
    start = time.perf_counter()
    q = body.question.strip()
    if not q:
        raise HTTPException(422, "Enter a question.")
    example = examples.get(q.casefold())
    if example:
        answer = example["answer"]
        refs = [references[k] for k in example["cited"]]
        mode = "recorded"
    else:
        with Session(database) as session:
            results = retrieve(session, visitor, q)
            answer, ids, _, mode = generate(q, results)
            refs = [ref(*results[i]) for i in ids]
    return dict(
        id=ident(),
        thread=body.thread or ident(),
        question=q,
        answer=answer,
        refs=refs,
        rating=0,
        stats=dict(ms=round(1000 * (time.perf_counter() - start)), tokens=0, mode=mode),
    )


app.mount("/", StaticFiles(directory="web/dist", html=True))
