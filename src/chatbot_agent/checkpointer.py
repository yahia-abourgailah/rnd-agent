"""Postgres-backed conversation memory for the chatbot graph.

Use `conversation_checkpointer()` as a context manager for the lifetime of the
process (FastAPI lifespan, or the CLI's main loop); it yields a PostgresSaver
with its tables created.

This writes, so it uses `database_url` rather than the read-only URL the SQL
tool runs on.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy.engine import make_url

from config.settings import settings


def psycopg_dsn(sqlalchemy_url: str) -> str:
    """Convert a SQLAlchemy URL to the plain libpq DSN psycopg expects."""
    return make_url(sqlalchemy_url).set(drivername="postgresql").render_as_string(
        hide_password=False
    )


@contextmanager
def conversation_checkpointer() -> Iterator[PostgresSaver]:
    """The saver the API serves with. Does NOT create its tables.

    setup() issues DDL, and LangGraph's own guidance is to run it once at
    deployment rather than at application start. Keeping it out of the serving
    path is also what lets the API connect as a role with no DDL rights —
    scripts/setup_checkpointer.py runs it alongside the migrations.
    """
    with PostgresSaver.from_conn_string(psycopg_dsn(settings.database_url)) as saver:
        yield saver
