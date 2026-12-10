from fastapi.testclient import TestClient

from travel_guide.config import get_settings
from travel_guide.main import app, create_app

client = TestClient(app)


def test_health_returns_ok():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_needs_api_prefix():
    assert client.get("/health").status_code == 404


def test_health_rejects_post():
    assert client.post("/api/health").status_code == 405


def test_health_does_not_touch_the_database(monkeypatch):
    # Liveness only: it must answer even when the database is unreachable.
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    get_settings.cache_clear()
    try:
        response = TestClient(create_app()).get("/api/health")
    finally:
        get_settings.cache_clear()
    assert response.status_code == 200
