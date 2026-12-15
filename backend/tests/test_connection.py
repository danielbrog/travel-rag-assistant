import pytest

from travel_guide.db.connection import is_local


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("postgresql://travel@127.0.0.1:5432/travel", True),
        ("postgresql://travel@localhost/travel", True),
        ("postgresql://travel@[::1]/travel", True),
        ("postgresql:///travel", True),  # Unix socket
        ("postgresql://db.example.com/travel", False),
    ],
)
def test_database_is_named_local_or_remote(url, local):
    assert is_local(url) is local
