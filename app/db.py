"""Database engine, session factory and the FastAPI dependency.

Portable on purpose: SQLite for dev and tests (`data/perron.db`), Postgres in
production (`PERRON_DATABASE_URL=postgresql+psycopg://…`). Nothing in the model
layer uses a Postgres-only type, so the same migrations run on both.

    with session_scope() as db:      # scripts, tests
        db.add(...)

    def route(db: Session = Depends(get_db)):   # FastAPI
        ...
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Declarative base for every model."""


_engine: Engine | None = None
_sessionmaker: sessionmaker[Session] | None = None


def database_url() -> str:
    """`PERRON_DATABASE_URL`, else a SQLite file next to the data directory."""
    url = os.environ.get("PERRON_DATABASE_URL")
    if url:
        return url
    from app.config import settings

    path = Path(settings().data_dir) / "perron.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path}"


def _make_engine(url: str) -> Engine:
    kwargs: dict = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    eng = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(eng, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - driver hook
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    return eng


def engine() -> Engine:
    global _engine
    if _engine is None:
        url = database_url()
        _engine = _make_engine(url)
        safe = url.split("://", 1)[0]
        log.info("database: %s", safe)
    return _engine


def session_factory() -> sessionmaker[Session]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = sessionmaker(bind=engine(), expire_on_commit=False)
    return _sessionmaker


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for scripts and tests."""
    db = session_factory()()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, closed afterwards."""
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()


def create_all() -> None:
    """Dev convenience: create the schema without Alembic.

    Production runs `alembic upgrade head` instead (see docs/DEPLOY.md).
    """
    import app.models  # noqa: F401  — registers the tables on Base.metadata

    Base.metadata.create_all(engine())
    log.info("schema created (create_all)")


def reset_for_tests(url: str = "sqlite://") -> None:
    """Point the engine at a throwaway database. Tests only."""
    global _engine, _sessionmaker
    _engine = _make_engine(url)
    _sessionmaker = sessionmaker(bind=_engine, expire_on_commit=False)
