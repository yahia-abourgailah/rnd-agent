"""Delete the oldest conversation checkpoints, keeping the most recent N.

    python scripts/prune_conversations.py --keep 500 [--dry-run]

The chatbot keeps the whole thread on purpose — the node trims only what it
sends to the model, so history stays auditable and replayable. That makes the
checkpoint tables grow forever unless something removes old threads, and they
hold user questions, which is a privacy reason to expire them as well as a
storage one.

LangGraph owns these tables (checkpoints, checkpoint_blobs, checkpoint_writes),
so they are outside Alembic and pruned here rather than in a migration. Deletion
is by thread, never by row: a thread with some checkpoints removed is a broken
conversation rather than a shorter one.
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from sqlalchemy import text

from db.engine import session_scope

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

#: Threads ordered by their most recent checkpoint, keeping the newest `keep`.
#: Ranked by checkpoint_id rather than a timestamp because these tables carry
#: none, and the ids are time-ordered UUIDs.
_THREADS_BEYOND_LIMIT = text(
    """
    SELECT thread_id FROM (
        SELECT thread_id, row_number() OVER (ORDER BY max(checkpoint_id) DESC) AS recency
        FROM checkpoints GROUP BY thread_id
    ) ranked
    WHERE recency > :keep
    """
)

_TABLES = ("checkpoint_writes", "checkpoint_blobs", "checkpoints")


def prune(keep_threads: int, dry_run: bool) -> int:
    """Delete all but the `keep_threads` most recently active conversations."""
    with session_scope() as session:
        stale = [
            row[0]
            for row in session.execute(_THREADS_BEYOND_LIMIT, {"keep": keep_threads}).all()
        ]
        if not stale:
            logger.info("nothing to prune; %d threads retained", keep_threads)
            return 0

        if dry_run:
            logger.info("would delete %d thread(s): %s", len(stale), stale[:5])
            return len(stale)

        for table in _TABLES:
            session.execute(
                text(f"DELETE FROM {table} WHERE thread_id = ANY(:ids)"), {"ids": stale}
            )
        logger.info("deleted %d thread(s)", len(stale))
        return len(stale)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--keep",
        type=int,
        default=500,
        help="Number of most-recently-active conversations to retain.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Report, delete nothing.")
    args = parser.parse_args()
    prune(args.keep, args.dry_run)


if __name__ == "__main__":
    main()
