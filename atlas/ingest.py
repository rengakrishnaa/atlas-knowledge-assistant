import io
import logging
import re
import time
import zipfile
from functools import lru_cache

from docx import Document
from pypdf import PdfReader
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from .db import Chunk, Doc, Org, cfg, engine, init, scope

log = logging.getLogger("uvicorn.error")


@lru_cache
def bucket():
    from google.cloud import storage

    return storage.Client().bucket(cfg.bucket)


def store(key, data):
    if cfg.bucket:
        bucket().blob(key).upload_from_string(data)
    else:
        (cfg.data_dir / key).write_bytes(data)


def read(key):
    return (
        bucket().blob(key).download_as_bytes() if cfg.bucket else (cfg.data_dir / key).read_bytes()
    )


def remove(key):
    if cfg.bucket:
        from google.api_core.exceptions import NotFound

        try:
            bucket().blob(key).delete()
        except NotFound:
            pass
    else:
        (cfg.data_dir / key).unlink(missing_ok=True)


def pages(name, data):
    if name.lower().endswith(".pdf"):
        pdf = PdfReader(io.BytesIO(data))
        if len(pdf.pages) > 500:
            raise ValueError("Maximum 500 pages")
        for i, p in enumerate(pdf.pages, 1):
            yield i, p.extract_text()
    elif name.lower().endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(f.file_size for f in z.infolist()) > 50000000:
                raise ValueError("DOCX too large")
        doc = Document(io.BytesIO(data))
        for i, p in enumerate(doc.paragraphs, 1):
            yield i, p.text
        for i, t in enumerate(doc.tables, 1):
            for row in t.rows:
                yield len(doc.paragraphs) + i, " | ".join(c.text for c in row.cells)
    else:
        for i, p in enumerate(data.decode("utf-8-sig").splitlines(), 1):
            yield i, p


def split(name, data):
    chunks = []
    for page, body in pages(name, data):
        for part in re.split(r"\n\s*\n", body):
            part = " ".join(part.replace("\x00", "").split())
            while part:
                end = part.rfind(" ", 500, 950) if len(part) > 950 else len(part)
                if end == -1:
                    end = 950
                chunks.append((page, part[:end]))
                if len(chunks) > 5000:
                    raise ValueError("Too many passages")
                if end == len(part):
                    break
                part = part[end - 100 :].lstrip()
    if not chunks:
        raise ValueError("No readable text. Scanned PDFs require OCR.")
    return chunks


@lru_cache
def encoder():
    from fastembed import TextEmbedding

    return TextEmbedding("BAAI/bge-small-en-v1.5", threads=2)


def once(org):
    now = time.time()
    available = or_(
        Doc.state == "queued",
        (Doc.state == "processing") & (Doc.lease < now),
        Doc.state == "deleting",
    )
    with Session(engine) as s:
        scope(s, org)
        job = s.scalar(
            select(Doc)
            .where(Doc.org == org, available)
            .order_by(Doc.created)
            .with_for_update(skip_locked=True)
        )
        if not job:
            return False
        key, name, attempt = job.id, job.name, job.attempts + 1
        if job.state == "deleting":
            remove(key)
            s.execute(delete(Chunk).where(Chunk.doc == key))
            job.state = "deleted"
            s.commit()
            return True
        if attempt > 3:
            job.state = "failed"
            job.error = "Retry limit reached"
            s.commit()
            return True
        claimed = s.execute(
            update(Doc)
            .where(Doc.id == key, available, Doc.attempts == attempt - 1)
            .values(state="processing", lease=now + 600, attempts=attempt)
        )
        if not claimed.rowcount:
            return False
        s.commit()
    try:
        data = read(key)
        parts = split(name, data)
        vectors = (
            list(encoder().embed([p[1] for p in parts])) if cfg.models else [None] * len(parts)
        )
        with Session(engine) as s:
            scope(s, org)
            versions = s.scalars(
                select(Doc)
                .where(Doc.org == org, Doc.name == name)
                .order_by(Doc.version)
                .with_for_update()
            ).all()
            job = next(d for d in versions if d.id == key)
            if job.state != "processing" or job.attempts != attempt:
                return True
            publish = not any(d.version > job.version and d.state == "ready" for d in versions)
            if publish:
                for d in versions:
                    d.active = False
            s.execute(delete(Chunk).where(Chunk.doc == key))
            for (page, body), v in zip(parts, vectors, strict=True):
                s.add(
                    Chunk(
                        org=org,
                        doc=key,
                        page=page,
                        body=body,
                        embedding=None if v is None else v.tolist(),
                    )
                )
            job.active = publish
            job.state = "ready"
            job.count = len(parts)
            job.model = "bge" if cfg.models else "lexical"
            job.error = ""
            s.commit()
    except Exception as e:
        log.warning("ingestion failed doc=%s type=%s", key, type(e).__name__)
        with Session(engine) as s:
            scope(s, org)
            permanent = isinstance(e, (ValueError, zipfile.BadZipFile))
            s.execute(
                update(Doc)
                .where(Doc.id == key, Doc.state == "processing", Doc.attempts == attempt)
                .values(
                    state="failed" if permanent or attempt >= 3 else "queued",
                    error="Unable to index. Check format, readable text, size and model availability.",
                )
            )
            s.commit()
    return True


def work(stop):
    while not stop.is_set():
        try:
            with Session(engine) as s:
                orgs = s.scalars(select(Org.id)).all()
            busy = sum(once(org) for org in orgs)
            if busy:
                continue
        except Exception as e:
            log.error("worker error %s", type(e).__name__)
        stop.wait(1)


if __name__ == "__main__":
    from threading import Event

    init()
    work(Event())
