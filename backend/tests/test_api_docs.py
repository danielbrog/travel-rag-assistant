"""The API docs and schema: served locally, turned off on the deployed app."""

import pytest
from fastapi.testclient import TestClient

from travel_guide import main
from travel_guide.config import Settings
from travel_guide.main import create_app


def client_with(monkeypatch, database_url_parameter: str | None) -> TestClient:
    # Passed explicitly, so a variable in the shell can't change which case runs.
    settings = Settings(_env_file=None, database_url_parameter=database_url_parameter)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    return TestClient(create_app())


@pytest.mark.parametrize(
    "path", ["/api/docs", "/api/openapi.json", "/api/redoc", "/docs/oauth2-redirect"]
)
def test_deployed_app_serves_no_docs(monkeypatch, path):
    client = client_with(monkeypatch, "/travel-guide/database-url")
    response = client.get(path)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_deployed_app_still_answers_health(monkeypatch):
    client = client_with(monkeypatch, "/travel-guide/database-url")
    assert client.get("/api/health").status_code == 200


def test_local_app_serves_docs_and_schema(monkeypatch):
    client = client_with(monkeypatch, None)
    docs = client.get("/api/docs")
    assert docs.status_code == 200
    assert docs.headers["content-type"].startswith("text/html")
    schema = client.get("/api/openapi.json")
    assert schema.status_code == 200
    assert "/api/answer" in schema.json()["paths"]
    assert client.get("/api/redoc").status_code == 404
