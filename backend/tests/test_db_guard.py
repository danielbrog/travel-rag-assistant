import pytest
from dbtest import require_loopback, with_dbname
from psycopg.conninfo import conninfo_to_dict


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://travel@localhost:5432/travel",
        "postgresql://travel@127.0.0.1/travel",
        "host=::1 user=travel dbname=travel",
        "postgresql://travel@localhost/travel?hostaddr=127.0.0.1",
    ],
)
def test_accepts_loopback(url):
    require_loopback(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://remote-db-host:5432/neondb",  # e.g. Neon
        "postgresql://travel@10.0.0.5/travel",
        "dbname=travel",  # no host: refuse rather than guess
        "postgresql://travel@localhost/travel?hostaddr=203.0.113.7",  # libpq uses hostaddr
        "host=localhost service=prod dbname=travel",  # a service file could point anywhere
    ],
)
def test_refuses_other_hosts(url):
    with pytest.raises(RuntimeError):
        require_loopback(url)


def test_with_dbname_keeps_server_and_user():
    params = conninfo_to_dict(with_dbname("postgresql://travel@localhost:5432/travel", "x"))
    assert params == {"user": "travel", "host": "localhost", "port": "5432", "dbname": "x"}
