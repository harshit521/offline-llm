"""Lightweight, versioned schema migrations.

``Base.metadata.create_all`` creates missing tables but never changes existing
ones. Ordered migrations below bring pre-existing databases up to date and are
recorded in the ``schema_migrations`` table so each one runs exactly once.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy import inspect
from sqlalchemy.engine import Connection, Engine


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Callable[[Connection], None]


def _add_message_sources(connection: Connection) -> None:
    """Add ``messages.sources`` (persisted RAG citations) to older databases."""
    inspector = inspect(connection)
    if "messages" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("messages")}
    if "sources" not in columns:
        connection.exec_driver_sql("ALTER TABLE messages ADD COLUMN sources TEXT")


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "add_message_sources", _add_message_sources),
)

SCHEMA_VERSION = MIGRATIONS[-1].version


def get_schema_version(engine: Engine) -> int:
    """Return the highest applied migration version (0 when none)."""
    with engine.connect() as connection:
        exists = inspect(connection).has_table("schema_migrations")
        if not exists:
            return 0
        row = connection.exec_driver_sql(
            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
        ).first()
        return int(row[0] if row else 0)


def run_migrations(engine: Engine) -> int:
    """Apply every pending migration in order and return the schema version."""
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name VARCHAR(200) NOT NULL,
                applied_at VARCHAR(64) NOT NULL
            )
            """
        )
        applied = {
            int(row[0])
            for row in connection.exec_driver_sql(
                "SELECT version FROM schema_migrations"
            )
        }
        for migration in MIGRATIONS:
            if migration.version in applied:
                continue
            migration.apply(connection)
            connection.exec_driver_sql(
                "INSERT INTO schema_migrations (version, name, applied_at) "
                "VALUES (?, ?, ?)",
                (
                    migration.version,
                    migration.name,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    return SCHEMA_VERSION
