import hashlib
import json
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from groq import APIError
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import telemetry
from .auth import admin, current, db, hasher, rate, router
from .db import Audit, Doc, Org, Turn, User, audit, cfg, engine, ident, init, scope, visible
from .ingest import encoder, once, read, store, work
from .integrations import integrations
from .search import ask


def upload(s, u, name, data, dept):
    if u.role == "employee" or dept not in ("All", u.dept):
        raise HTTPException(403)
    if (
        not name
        or len(name) > 160
        or not name.lower().endswith((".pdf", ".docx", ".txt"))
        or not data
    ):
        raise HTTPException(400, "Select a non-empty PDF, DOCX or TXT")
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "10 MB limit")
    prior = s.scalar(
        select(Doc).where(Doc.org == u.org, Doc.name == name).order_by(Doc.version.desc()).limit(1)
    )
    digest = hashlib.sha256(data).hexdigest()
    if prior:
        if prior.dept != dept:
            raise HTTPException(409, "Choose a different filename for this audience")
        if prior.digest == digest and prior.state not in ("deleted", "deleting"):
            raise HTTPException(409, "File already uploaded")
    d = Doc(
        id=ident(),
        org=u.org,
        name=name,
        version=prior.version + 1 if prior else 1,
        dept=dept,
        digest=digest,
        size=len(data),
    )
    s.add(d)
    s.flush()
    store(d.id, data)
    audit(s, u, "document.upload", d.id)
    return d


def seed():
    with Session(engine) as s:
        if s.scalar(select(Org).where(Org.slug == "acme")):
            return
        o = Org(name="Acme Studio", slug="acme")
        s.add(o)
        s.flush()
        u = User(
            org=o.id,
            role="owner",
            email="demo@acme.test",
            dept="People",
            password=hasher.hash("atlas-demo-2026"),
        )
        s.add(u)
        s.flush()
        scope(s, o.id)
        for name, body in [
            (
                "Employee handbook",
                "Employees can carry forward up to 10 unused leave days into the next calendar year. Submit your balance for approval by December 15.\nNew employees receive 20 days of paid annual leave.",
            ),
            (
                "Workplace guide",
                "Remote work is available up to three days a week with manager approval.\nOffice hours are 9 am to 5 pm, Monday to Friday.",
            ),
            (
                "IT support",
                "To reset your VPN access, open the IT portal and select Renew VPN certificate. Contact IT if the issue persists.\nFor error PAY-504, check payment service status before retrying.",
            ),
            (
                "Expense guidelines",
                "Submit travel expenses within 30 days of your return. Include receipts and a project code.",
            ),
        ]:
            upload(s, u, name + ".txt", body.encode(), "All")
        s.commit()
        org = o.id
    for _ in range(4):
        once(org)


@asynccontextmanager
async def lifespan(app):
    init()
    if cfg.demo:
        seed()
    if cfg.models and cfg.demo:
        from .db import Chunk

        with Session(engine) as s:
            oid = s.scalar(select(Org.id).where(Org.slug == "acme"))
            scope(s, oid)
            for doc in s.scalars(
                select(Doc).where(Doc.org == oid, Doc.active, Doc.model == "lexical")
            ):
                chunks = s.scalars(select(Chunk).where(Chunk.doc == doc.id)).all()
                for c, v in zip(chunks, encoder().embed([c.body for c in chunks]), strict=True):
                    c.embedding = v.tolist()
                doc.model = "bge"
            s.commit()
    stop = threading.Event()
    if cfg.embedded_worker:
        threading.Thread(target=work, args=(stop,), daemon=True).start()
    yield
    stop.set()
    telemetry.provider.force_flush(timeout_millis=5000)
    telemetry.meters.force_flush(timeout_millis=5000)


app = FastAPI(title="Atlas Knowledge", lifespan=lifespan)
app.include_router(router)
app.include_router(integrations)


@app.middleware("http")
async def observe(request: Request, call_next):
    uid = ident()
    with telemetry.http_request(request, uid):
        res = await call_next(request)
        request.state.response_code = res.status_code
        res.headers["X-Trace-ID"] = telemetry.trace_id()
    res.headers["X-Request-ID"] = uid
    res.headers["X-Content-Type-Options"] = "nosniff"
    res.headers["Cache-Control"] = "no-store"
    res.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'"
        if not request.url.path.startswith("/docs")
        else "frame-ancestors 'none'"
    )
    return res


@app.exception_handler(IntegrityError)
async def conflict(request, exc):
    return Response('{"detail":"Resource already exists"}', 409, media_type="application/json")


@app.get("/api/health")
def health(s=Depends(db)):
    s.execute(text("SELECT 1"))
    return dict(ok=True, demo=cfg.demo)


@app.get("/api/documents")
def documents(u=Depends(current), s=Depends(db)):
    stmt = select(Doc).where(visible(u), ~Doc.state.in_(["deleted", "deleting"]))
    if u.role == "employee":
        stmt = stmt.where(Doc.active)
    return s.scalars(stmt.order_by(Doc.created.desc())).all()


@app.post("/api/documents", status_code=202)
def add(file: UploadFile, dept: str = Form("All"), u=Depends(current), s=Depends(db)):
    return upload(s, u, Path(file.filename or "").name, file.file.read(10485761), dept)


def document(s, u, key):
    d = s.scalar(
        select(Doc).where(visible(u), Doc.id == key, ~Doc.state.in_(["deleted", "deleting"]))
    )
    if not d or (u.role == "employee" and not d.active):
        raise HTTPException(404)
    return d


@app.get("/api/documents/{key}")
def source(key: str, u=Depends(current), s=Depends(db)):
    document(s, u, key)
    return Response(
        read(key),
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment"},
    )


@app.post("/api/documents/{key}/retry")
def retry(key: str, u=Depends(admin), s=Depends(db)):
    d = document(s, u, key)
    if d.state != "failed":
        raise HTTPException(409)
    d.state = "queued"
    d.attempts = 0
    d.error = ""
    audit(s, u, "document.retry", key)
    return d


@app.delete("/api/documents/{key}")
def withdraw(key: str, u=Depends(admin), s=Depends(db)):
    d = document(s, u, key)
    d.active = False
    d.state = "deleting"
    # Purge cached answers for this organization so withdrawn text cannot resurface.
    for t in s.scalars(select(Turn).where(Turn.org == u.org)):
        if any(r["doc"] == key for r in t.refs):
            s.delete(t)
    audit(s, u, "document.withdraw", key)
    return {}


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1500)
    thread: str | None = Field(None, max_length=32)


@app.post("/api/ask")
def answer(b: Question, u=Depends(current), s=Depends(db)):
    rate(u.id, 30)
    try:
        return ask(s, u, b.question, b.thread)
    except APIError:
        raise HTTPException(
            503, "Generation unavailable. Check provider settings or try again."
        ) from None


def own(u):
    return (Turn.org == u.org) & (Turn.user == u.id)


@app.get("/api/history")
def history(u=Depends(current), s=Depends(db)):
    ids = set(s.scalars(select(Doc.id).where(visible(u), Doc.active)))
    return [
        t
        for t in s.scalars(select(Turn).where(own(u)).order_by(Turn.created.desc()).limit(150))
        if all(r["doc"] in ids for r in t.refs)
    ]


@app.delete("/api/history/{thread}")
def forget(thread: str, u=Depends(current), s=Depends(db)):
    s.execute(delete(Turn).where(own(u), Turn.thread == thread))
    return {}


@app.post("/api/feedback/{key}")
def feedback(key: str, rating: int, u=Depends(current), s=Depends(db)):
    t = s.scalar(select(Turn).where(own(u), Turn.id == key))
    if not t or rating not in (-1, 0, 1):
        raise HTTPException(400)
    t.rating = rating
    return t


@app.get("/api/metrics")
def metrics(u=Depends(admin), s=Depends(db)):
    turns = s.execute(select(Turn.stats, Turn.rating).where(Turn.org == u.org)).all()
    times = sorted(t.stats["ms"] for t in turns)
    return dict(
        questions=len(times),
        p95=times[(95 * len(times) - 1) // 100] if times else 0,
        tokens=sum(t.stats["tokens"] for t in turns),
        unanswered=sum(t.stats.get("mode") == "abstained" for t in turns),
        **telemetry.summarize([t.stats for t in turns]),
        helpful=sum(t.rating == 1 for t in turns),
        audit=s.scalars(
            select(Audit).where(Audit.org == u.org).order_by(Audit.created.desc()).limit(30)
        ).all(),
    )


@app.get("/api/evaluation")
def evaluation(u=Depends(admin), compare: bool = False):
    """Only the synthetic benchmark is shared. Never serve arbitrary run paths."""
    root = Path("benchmark")
    report = root / ("comparison.json" if compare else "report.json")
    if report.exists():
        return json.loads(report.read_text(encoding="utf8"))
    raise HTTPException(404, "No published evaluation yet")


if Path("web/dist").is_dir():
    app.mount("/", StaticFiles(directory="web/dist", html=True), name="web")
