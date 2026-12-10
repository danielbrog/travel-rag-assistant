"""Apply the SQL migrations in travel_guide/db/migrations/, in order, forward only (ADR 0010).

Run: uv run python -m travel_guide.db.migrate   (uses DATABASE_URL; for Neon, the direct URL)

Each file runs inside a transaction, so a file must not contain BEGIN/COMMIT or anything that
can't run in a transaction (such as CREATE INDEX CONCURRENTLY). Applied files are never re-run:
change the schema with a new file, never by editing an old one.
"""

import re
import sys
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable

import psycopg

from travel_guide.db.connection import connect

MIGRATION_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
# Any fixed number: serialises concurrent runs. Transaction-scoped, so it also works through
# Neon's pooler, which does not support session-level advisory locks.
LOCK_ID = 74_201_012


@dataclass(frozen=True)
class Migration:
    version: str  # file name without .sql, e.g. "0001_initial_schema"
    sql: str


def list_migrations(directory: Traversable | None = None) -> list[Migration]:
    """Return the migrations in version order. Rejects bad file names and duplicate numbers."""
    directory = directory or files("travel_guide.db") / "migrations"
    found: dict[str, Migration] = {}
    for entry in directory.iterdir():
        if not entry.name.endswith(".sql"):
            continue
        match = MIGRATION_NAME.match(entry.name)
        if not match:
            raise ValueError(f"bad migration file name: {entry.name}")
        number = match.group(1)
        if number in found:
            raise ValueError(f"two migrations numbered {number}")
        found[number] = Migration(entry.name.removesuffix(".sql"), entry.read_text("utf-8"))
    return [found[n] for n in sorted(found)]


def migrate(conn: psycopg.Connection, directory: Traversable | None = None) -> list[str]:
    """Apply every migration not yet recorded. Each file runs in its own transaction, so a
    failing file leaves nothing behind and is not recorded. Returns the versions applied.

    The connection must be in autocommit mode: otherwise every file would share one outer
    transaction, and a failure could undo files already reported as applied.
    """
    if not conn.autocommit:
        raise ValueError("migrate() needs a connection opened with autocommit=True")
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY,"
            " applied_at timestamptz NOT NULL DEFAULT now())"
        )
    applied = []
    for migration in list_migrations(directory):
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
            done = conn.execute(
                "SELECT 1 FROM schema_migrations WHERE version = %s", (migration.version,)
            ).fetchone()
            if done:
                continue
            conn.execute(migration.sql.encode())  # no parameters: several statements allowed
            conn.execute(
                "INSERT INTO schema_migrations (version) VALUES (%s)", (migration.version,)
            )
            applied.append(migration.version)
    return applied


def main() -> int:
    try:
        with connect(autocommit=True) as conn:
            applied = migrate(conn)
    except (psycopg.Error, ValueError, OSError) as exc:
        # psycopg messages can name the host, never the password; print nothing else.
        print(f"migration failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("\n".join(f"applied {v}" for v in applied) if applied else "up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
