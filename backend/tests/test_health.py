from fastapi.testclient import TestClient

from travel_guide.main import app

client = TestClient(app)


def test_health_returns_ok():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_needs_api_prefix():
    assert client.get("/health").status_code == 404


def test_health_rejects_post():
    assert client.post("/api/health").status_code == 405
