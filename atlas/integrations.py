import hashlib
import hmac
import time
from urllib.parse import parse_qs

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from .auth import current, db, rate
from .db import Ticket, User, audit, cfg, scope
from .search import ask

integrations = APIRouter(prefix="/api")


@integrations.post("/slack")
async def slack(request: Request, s=Depends(db)):
    stamp = request.headers.get("x-slack-request-timestamp", "")
    raw = await request.body()
    sig = (
        "v0="
        + hmac.new(
            cfg.slack_secret.encode(), b"v0:" + stamp.encode() + b":" + raw, hashlib.sha256
        ).hexdigest()
    )
    if (
        not cfg.slack_secret
        or not stamp.isdigit()
        or abs(time.time() - int(stamp)) > 300
        or not hmac.compare_digest(sig, request.headers.get("x-slack-signature", ""))
    ):
        raise HTTPException(403)
    form = parse_qs(raw.decode())
    identity = form.get("team_id", [""])[0] + ":" + form.get("user_id", [""])[0]
    u = s.scalar(select(User).where(User.slack == identity, User.active))
    q = form.get("text", [""])[0][:1500]
    if not u or not q:
        raise HTTPException(403)
    if cfg.integration_org and cfg.integration_org != u.org:
        raise HTTPException(403)
    scope(s, u.org)
    rate(u.id, 30)
    t = await run_in_threadpool(ask, s, u, q)
    content = t.answer + "\n" + "\n".join(f"{r['name']} · {r['page']}" for r in t.refs)
    return {
        "response_type": "ephemeral",
        "blocks": [{"type": "section", "text": {"type": "plain_text", "text": content[:2900]}}],
    }


class Draft(BaseModel):
    summary: str = Field(min_length=4, max_length=200)


@integrations.post("/tickets")
def draft(b: Draft, u=Depends(current), s=Depends(db)):
    t = Ticket(user=u.id, org=u.org, summary=b.summary)
    s.add(t)
    s.flush()
    audit(s, u, "ticket.drafted", t.id)
    return t


@integrations.post("/tickets/{key}/confirm")
def confirm(key: str, u=Depends(current), s=Depends(db)):
    if cfg.integration_org and cfg.integration_org != u.org:
        raise HTTPException(403)
    if not (
        cfg.jira_url.startswith("https://")
        and cfg.jira_token
        and cfg.jira_project
        and cfg.jira_email
    ):
        raise HTTPException(503, "Jira is not configured")
    title = s.scalar(
        update(Ticket)
        .where(Ticket.org == u.org, Ticket.user == u.id, Ticket.state == "draft", Ticket.id == key)
        .values(state="sending")
        .returning(Ticket.summary)
    )
    if not title:
        raise HTTPException(409)
    org = u.org
    s.commit()
    try:
        r = httpx.post(
            cfg.jira_url.rstrip("/") + "/rest/api/3/issue",
            auth=(cfg.jira_email, cfg.jira_token),
            json={
                "fields": {
                    "summary": title,
                    "project": {"key": cfg.jira_project},
                    "issuetype": {"name": "Task"},
                }
            },
            timeout=8,
        )
        r.raise_for_status()
        state = r.json()["key"]
    except (httpx.HTTPError, ValueError, KeyError):
        state = "unknown"
    scope(s, org)
    s.execute(update(Ticket).where(Ticket.id == key).values(state=state))
    audit(s, u, "ticket." + state, key)
    return {"state": state}
