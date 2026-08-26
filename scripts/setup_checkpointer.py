"""Create the LangGraph checkpoint tables. Run at deploy, with the migrations.

    python scripts/setup_checkpointer.py

LangGraph owns checkpoints, checkpoint_blobs, checkpoint_writes and
checkpoint_migrations — they are outside Alembic, which is why alembic's
env.py excludes them from autogenerate. They still need creating once, and
LangGraph's guidance is to do that at deployment rather than at application
startup.

Keeping this out of the serving path is also what allows the API to connect as
a role without DDL rights. Idempotent: safe to run on every deploy.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from langgraph.checkpoint.postgres import PostgresSaver

from chatbot_agent.checkpointer import psycopg_dsn
from config.settings import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main() -> None:
    with PostgresSaver.from_conn_string(psycopg_dsn(settings.database_url)) as saver:
        saver.setup()
    logging.info("checkpoint tables ready")


if __name__ == "__main__":
    main()
