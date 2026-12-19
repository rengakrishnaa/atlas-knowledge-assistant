import secrets
import time
import uuid
from pathlib import Path
from typing import Annotated

from pgvector.sqlalchemy import Vector
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import JSON, Float, String, UniqueConstraint, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

Rate = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "sqlite:///.data/atlas.db"
    data_dir: Path = Path(".data")
    secret: str = ""
    production: bool = False
    demo: bool = False
    embedded_worker: bool = True
    models: bool = False
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    # USD per million input, output and optionally cached input tokens.
    model_prices_usd: dict[str, tuple[Rate, Rate] | tuple[Rate, Rate, Rate]] = {
        "openai/gpt-oss-20b": (0.17, 0.36, 0.09),
        "openai/gpt-oss-120b": (0.33, 0.71, 0.17),
        "qwen/qwen3.8-27b": (0.80, 4.00),
    }
    bucket: str = ""
    slack_secret: str = ""
    jira_url: str = ""
    jira_email: str = ""
    jira_token: str = ""
    jira_project: str = ""
    integration_org: str = ""


cfg = Settings()
if (cfg.slack_secret or cfg.jira_url) and not cfg.integration_org:
    raise RuntimeError("Set INTEGRATION_ORG to the authorized workspace UUID")
cfg.data_dir.mkdir(exist_ok=True, parents=True)
pg = cfg.database_url.startswith("postgresql")
if cfg.production and (len(cfg.secret) < 32 or cfg.demo or not pg or not cfg.bucket):
    raise RuntimeError("Set SECRET, DATABASE_URL and BUCKET and disable DEMO for production")
if not cfg.secret:
    key = cfg.data_dir / "signing.key"
    if not key.exists():
        key.write_text(secrets.token_hex(32))
    cfg.secret = key.read_text()
engine = create_engine(cfg.database_url, pool_pre_ping=True)
if not pg:

    @event.listens_for(engine, "connect")
    def sqlite_setup(conn, _):
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("PRAGMA journal_mode=WAL")


def ident():
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=ident)
    created: Mapped[float] = mapped_column(Float, default=time.time)


class Org(Base):
    __tablename__ = "orgs"
    name: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("org", "email"),)
    org: Mapped[str] = mapped_column(index=True)
    email: Mapped[str]
    password: Mapped[str]
    role: Mapped[str]
    dept: Mapped[str]
    active: Mapped[bool] = mapped_column(default=True)
    slack: Mapped[str | None] = mapped_column(unique=True)
    epoch: Mapped[int] = mapped_column(default=0)


class Login(Base):
    __tablename__ = "logins"
    user: Mapped[str] = mapped_column(index=True)
    digest: Mapped[str] = mapped_column(unique=True)
    expires: Mapped[float]


class Doc(Base):
    __tablename__ = "docs"
    __table_args__ = (UniqueConstraint("org", "name", "version"),)
    org: Mapped[str] = mapped_column(index=True)
    name: Mapped[str]
    version: Mapped[int]
    dept: Mapped[str]
    digest: Mapped[str]
    state: Mapped[str] = mapped_column(default="queued", index=True)
    active: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str] = mapped_column(default="")
    attempts: Mapped[int] = mapped_column(default=0)
    lease: Mapped[float] = mapped_column(default=0)
    size: Mapped[int]
    count: Mapped[int] = mapped_column(default=0)
    model: Mapped[str] = mapped_column(default="")


class Chunk(Base):
    __tablename__ = "chunks"
    org: Mapped[str] = mapped_column(index=True)
    doc: Mapped[str] = mapped_column(index=True)
    page: Mapped[int]
    body: Mapped[str]
    embedding: Mapped[list | None] = mapped_column(JSON().with_variant(Vector(384), "postgresql"))


class Turn(Base):
    __tablename__ = "turns"
    org: Mapped[str] = mapped_column(index=True)
    user: Mapped[str] = mapped_column(index=True)
    thread: Mapped[str] = mapped_column(index=True)
    question: Mapped[str]
    answer: Mapped[str]
    refs: Mapped[list] = mapped_column(JSON)
    stats: Mapped[dict] = mapped_column(JSON)
    rating: Mapped[int] = mapped_column(default=0)


class Audit(Base):
    __tablename__ = "audit"
    org: Mapped[str] = mapped_column(index=True)
    actor: Mapped[str]
    action: Mapped[str]
    target: Mapped[str]


class Ticket(Base):
    __tablename__ = "tickets"
    org: Mapped[str]
    user: Mapped[str]
    summary: Mapped[str]
    state: Mapped[str] = mapped_column(default="draft")


class Limit(Base):
    __tablename__ = "limits"
    hits: Mapped[int]


def scope(s: Session, org: str):
    if pg:
        s.execute(text("select set_config('atlas.org', :org, true)"), {"org": org})


def audit(s, u, action, target):
    s.add(Audit(org=u.org, actor=u.email, action=action, target=target))


def visible(u):
    return (Doc.org == u.org) & (Doc.dept.in_(["All", u.dept]))


def init():
    if not cfg.production:
        if pg:
            with engine.begin() as c:
                c.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(engine)
