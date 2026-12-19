import hashlib
import secrets
import time
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import Limit, Login, Org, User, audit, cfg, engine, pg, scope

router = APIRouter(prefix="/api")
hasher = PasswordHasher()
bearer = HTTPBearer()


def db():
    with Session(engine, expire_on_commit=False) as s:
        try:
            yield s
            s.commit()
        except IntegrityError:
            raise HTTPException(409, "Already exists") from None


def rate(key, max_hits):
    tick = int(time.time() / 60)
    digest = hashlib.sha256(f"{tick}:{key}".encode()).hexdigest()[:32]
    with Session(engine) as s:
        insert = pg_insert if pg else sqlite_insert
        hits = s.scalar(
            insert(Limit)
            .values(id=digest, hits=1)
            .on_conflict_do_update(index_elements=[Limit.id], set_={"hits": Limit.hits + 1})
            .returning(Limit.hits)
        )
        if hits == 1:
            s.execute(delete(Limit).where(Limit.created < time.time() - 180))
        elif hits > max_hits:
            raise HTTPException(429, "Try again in a minute")
        s.commit()


def current(auth=Depends(bearer), s=Depends(db)):
    try:
        claims = jwt.decode(
            auth.credentials, cfg.secret, algorithms=["HS256"], options={"require": ["exp", "sub"]}
        )
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Sign in again") from None
    u = s.get(User, claims["sub"])
    if not u or not u.active or u.epoch != claims.get("epoch"):
        raise HTTPException(401, "Session ended")
    scope(s, u.org)
    return u


def admin(u=Depends(current)):
    if u.role not in ("owner", "admin"):
        raise HTTPException(403, "Admin required")
    return u


def profile(u):
    return dict(id=u.id, email=u.email, dept=u.dept, role=u.role, active=u.active, slack=u.slack)


def issue(s, u, response):
    token = secrets.token_urlsafe(40)
    s.add(
        Login(
            user=u.id,
            digest=hashlib.sha256(token.encode()).hexdigest(),
            expires=time.time() + 604800,
        )
    )
    response.set_cookie(
        "atlas_refresh",
        token,
        httponly=True,
        secure=cfg.production,
        samesite="strict",
        max_age=604800,
        path="/api/auth",
    )
    return dict(
        token=jwt.encode(
            {"sub": u.id, "epoch": u.epoch, "exp": int(time.time()) + 900},
            cfg.secret,
            algorithm="HS256",
        )
    )


class Credentials(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9-]{2,50}$")
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=140)
    password: str = Field(min_length=10, max_length=200)


@router.post("/auth/{action}")
def session(
    action: str,
    request: Request,
    response: Response,
    body: Credentials | None = None,
    s=Depends(db),
):
    if action in ("refresh", "logout"):
        if not request.headers.get("x-atlas"):
            raise HTTPException(403)
        digest = hashlib.sha256(request.cookies.get("atlas_refresh", "").encode()).hexdigest()
        uid = s.scalar(
            delete(Login)
            .where(Login.digest == digest, Login.expires > time.time())
            .returning(Login.user)
        )
        u = s.get(User, uid) if uid else None
        if action == "logout":
            response.delete_cookie("atlas_refresh", path="/api/auth")
            if u:
                u.epoch += 1
                s.execute(delete(Login).where(Login.user == u.id))
            return {}
        if not u or not u.active:
            raise HTTPException(401)
        return issue(s, u, response)
    if action not in ("login", "register") or body is None:
        raise HTTPException(400)
    rate(request.client.host if request.client else "local", 25)
    org = s.scalar(select(Org).where(Org.slug == body.slug))
    if action == "register":
        if org:
            raise HTTPException(409, "Workspace already exists")
        org = Org(slug=body.slug, name=body.slug.title())
        s.add(org)
        s.flush()
        u = User(
            org=org.id,
            email=body.email.lower(),
            password=hasher.hash(body.password),
            role="owner",
            dept="General",
        )
        s.add(u)
        s.flush()
    else:
        u = (
            s.scalar(select(User).where(User.org == org.id, User.email == body.email.lower()))
            if org
            else None
        )
        try:
            if not u or not u.active or not hasher.verify(u.password, body.password):
                raise HTTPException(401, "Invalid credentials")
        except VerifyMismatchError:
            raise HTTPException(401, "Invalid credentials") from None
    scope(s, u.org)
    audit(s, u, action, u.id)
    return issue(s, u, response)


@router.get("/me")
def me(u=Depends(current), s=Depends(db)):
    return dict(
        **profile(u),
        workspace=s.get(Org, u.org).name,
        workspace_id=u.org,
        models=cfg.models,
        groq=bool(cfg.groq_api_key),
        jira=bool(cfg.jira_url and cfg.integration_org == u.org),
    )


@router.get("/members")
def members(u=Depends(admin), s=Depends(db)):
    return [profile(m) for m in s.scalars(select(User).where(User.org == u.org))]


class Member(BaseModel):
    email: str = Field(min_length=5, max_length=140, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=200)
    role: Literal["admin", "contributor", "employee"]
    dept: str = Field(min_length=1, max_length=50)
    slack: str | None = Field(None, pattern=r"^T[A-Z0-9]+:U[A-Z0-9]+$")


@router.post("/members")
def member(b: Member, u=Depends(admin), s=Depends(db)):
    if b.role == "admin" and u.role != "owner":
        raise HTTPException(403)
    m = User(
        org=u.org,
        email=b.email.lower(),
        password=hasher.hash(b.password),
        dept=b.dept,
        role=b.role,
        slack=b.slack,
    )
    s.add(m)
    s.flush()
    audit(s, u, "member.created", m.id)
    return profile(m)


@router.post("/members/{key}/toggle")
def toggle(key: str, u=Depends(admin), s=Depends(db)):
    m = s.get(User, key)
    if not m or m.org != u.org or m.role == "owner" or (m.role == "admin" and u.role != "owner"):
        raise HTTPException(403)
    m.active = not m.active
    m.epoch += 1
    s.execute(delete(Login).where(Login.user == key))
    audit(s, u, "member.enabled" if m.active else "member.disabled", key)
    return profile(m)
