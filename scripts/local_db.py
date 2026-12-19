"""Compose-only bootstrap. Use a separate non-superuser for migrations and demo traffic."""

import psycopg

with psycopg.connect("postgresql://postgres:atlas-local@db/atlas", autocommit=True) as db:
    if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='atlas_demo'").fetchone():
        db.execute("CREATE ROLE atlas_demo LOGIN PASSWORD 'local-only'")
    if not db.execute("SELECT 1 FROM pg_database WHERE datname='workspace'").fetchone():
        db.execute("CREATE DATABASE workspace OWNER atlas_demo")

with psycopg.connect("postgresql://postgres:atlas-local@db/workspace", autocommit=True) as db:
    db.execute("CREATE EXTENSION IF NOT EXISTS vector")
