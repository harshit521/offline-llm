"""Tests for schema migrations and SQLite connection settings.

Run from the repository root:

    python3 -m unittest discover -s api/tests -v
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401  (sets up env before app imports)

from sqlalchemy import create_engine, inspect, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from migrations import SCHEMA_VERSION, get_schema_version, run_migrations  # noqa: E402
from models import engine, ensure_indexes, init_db  # noqa: E402

INDEX_NAME = "ix_messages_conversation_id"


def _index_names(table: str) -> set[str]:
    return {
        index["name"]
        for index in inspect(engine).get_indexes(table)
        if index.get("name")
    }


class IndexMigrationTests(unittest.TestCase):
    def test_init_db_recreates_missing_messages_index(self) -> None:
        init_db()
        self.assertIn(INDEX_NAME, _index_names("messages"))

        # Simulate a database created before the index was declared.
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP INDEX IF EXISTS {INDEX_NAME}")

        self.assertNotIn(INDEX_NAME, _index_names("messages"))

        # This is the path the app runs on every startup.
        init_db()

        self.assertIn(INDEX_NAME, _index_names("messages"))

    def test_ensure_indexes_is_idempotent(self) -> None:
        init_db()
        ensure_indexes()
        ensure_indexes()
        self.assertIn(INDEX_NAME, _index_names("messages"))


class VersionedMigrationTests(unittest.TestCase):
    def test_init_db_records_schema_version_and_sources_column(self) -> None:
        init_db()
        self.assertEqual(get_schema_version(engine), SCHEMA_VERSION)

        columns = {
            column["name"] for column in inspect(engine).get_columns("messages")
        }
        self.assertIn("sources", columns)

        # Running again must be a no-op.
        run_migrations(engine)
        self.assertEqual(get_schema_version(engine), SCHEMA_VERSION)

    def test_legacy_database_gets_sources_column_without_losing_rows(self) -> None:
        legacy_path = (
            Path(tempfile.mkdtemp(prefix="legacy-db-", dir=support.TMP_DIR))
            / "legacy.sqlite"
        )
        legacy_engine = create_engine(f"sqlite:///{legacy_path}")
        try:
            with legacy_engine.begin() as connection:
                connection.exec_driver_sql(
                    """
                    CREATE TABLE messages (
                        id VARCHAR PRIMARY KEY,
                        conversation_id VARCHAR NOT NULL,
                        role VARCHAR NOT NULL,
                        content TEXT NOT NULL,
                        tokens INTEGER,
                        created_at DATETIME NOT NULL
                    )
                    """
                )
                connection.exec_driver_sql(
                    "INSERT INTO messages (id, conversation_id, role, content, tokens, created_at) "
                    "VALUES ('m1', 'c1', 'assistant', 'hello', 1, '2026-01-01')"
                )

            run_migrations(legacy_engine)

            columns = {
                column["name"]
                for column in inspect(legacy_engine).get_columns("messages")
            }
            self.assertIn("sources", columns)
            with legacy_engine.connect() as connection:
                row = connection.execute(
                    text("SELECT id, content, sources FROM messages")
                ).one()
            self.assertEqual(tuple(row), ("m1", "hello", None))
            self.assertEqual(get_schema_version(legacy_engine), SCHEMA_VERSION)
        finally:
            legacy_engine.dispose()


class SqlitePragmaTests(unittest.TestCase):
    def test_foreign_keys_and_wal_are_enabled(self) -> None:
        init_db()
        with engine.connect() as connection:
            foreign_keys = connection.exec_driver_sql(
                "PRAGMA foreign_keys"
            ).scalar()
            journal_mode = connection.exec_driver_sql(
                "PRAGMA journal_mode"
            ).scalar()
        self.assertEqual(int(foreign_keys), 1)
        self.assertEqual(str(journal_mode).lower(), "wal")

    def test_foreign_keys_are_enforced(self) -> None:
        init_db()
        with self.assertRaises(IntegrityError):
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "INSERT INTO messages (id, conversation_id, role, content, tokens) "
                    "VALUES ('orphan', 'missing-conversation', 'user', 'hi', 0)"
                )


if __name__ == "__main__":
    unittest.main()
