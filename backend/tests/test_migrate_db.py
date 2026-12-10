import psycopg
import pytest

from travel_guide.db.connection import connect
from travel_guide.db.migrate import list_migrations, migrate

pytestmark = pytest.mark.db


def recorded(conn: psycopg.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]


def test_fresh_database_gets_every_migration_once(empty_db_url):
    expected = [m.version for m in list_migrations()]
    with connect(empty_db_url, autocommit=True) as conn:
        assert migrate(conn) == expected
        assert recorded(conn) == expected
        assert migrate(conn) == []  # second run: nothing to do
        assert recorded(conn) == expected


def test_failing_migration_leaves_nothing_behind(empty_db_url, tmp_path):
    (tmp_path / "0001_ok.sql").write_text("CREATE TABLE ok_table (id int);", encoding="utf-8")
    (tmp_path / "0002_bad.sql").write_text(
        "CREATE TABLE half_table (id int); SELECT no_such_function();", encoding="utf-8"
    )
    with connect(empty_db_url, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.UndefinedFunction):
            migrate(conn, tmp_path)
        assert recorded(conn) == ["0001_ok"]
        tables = {r[0] for r in conn.execute("SELECT tablename FROM pg_tables")}
        assert "ok_table" in tables
        assert "half_table" not in tables


def test_only_new_migrations_are_applied_later(empty_db_url, tmp_path):
    (tmp_path / "0001_first.sql").write_text("CREATE TABLE first_table (id int);", "utf-8")
    with connect(empty_db_url, autocommit=True) as conn:
        assert migrate(conn, tmp_path) == ["0001_first"]
        (tmp_path / "0002_second.sql").write_text("CREATE TABLE second_table (id int);", "utf-8")
        assert migrate(conn, tmp_path) == ["0002_second"]
        assert recorded(conn) == ["0001_first", "0002_second"]


def test_refuses_a_connection_without_autocommit(empty_db_url):
    with connect(empty_db_url) as conn, pytest.raises(ValueError, match="autocommit"):
        migrate(conn)
