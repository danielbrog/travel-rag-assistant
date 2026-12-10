import pytest

from travel_guide.db.migrate import list_migrations


def test_shipped_migrations_are_numbered_from_0001_without_gaps():
    numbers = [int(m.version[:4]) for m in list_migrations()]
    assert numbers == list(range(1, len(numbers) + 1))
    assert all(m.sql.strip() for m in list_migrations())


def test_sorted_by_number_and_ignores_other_files(tmp_path):
    for name in ["0002_b.sql", "0010_c.sql", "0001_a.sql", "README.md"]:
        (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    assert [m.version for m in list_migrations(tmp_path)] == ["0001_a", "0002_b", "0010_c"]


@pytest.mark.parametrize("name", ["1_short.sql", "0001-dash.sql", "0001_Upper.sql", "0001_.sql"])
def test_rejects_bad_file_name(tmp_path, name):
    (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(ValueError, match="bad migration file name"):
        list_migrations(tmp_path)


def test_rejects_duplicate_numbers(tmp_path):
    (tmp_path / "0001_a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "0001_b.sql").write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(ValueError, match="two migrations numbered 0001"):
        list_migrations(tmp_path)
