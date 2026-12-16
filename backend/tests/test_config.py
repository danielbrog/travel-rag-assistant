import pytest
from pydantic import ValidationError

from travel_guide.config import Settings, get_settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.delenv("FASTEMBED_CACHE_PATH", raising=False)
    for name in ("ANTHROPIC_API_KEY", "ANSWER_MODEL", "ACCESS_CODE", "DAILY_QUESTION_CAP"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults():
    settings = Settings(_env_file=None)
    assert settings.log_level == "INFO"
    assert settings.database_url == "postgresql://travel@127.0.0.1:5432/travel"


def test_reads_env(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("DATABASE_URL", "postgresql://db-host:6543/other")
    settings = Settings(_env_file=None)
    assert settings.log_level == "DEBUG"
    assert settings.database_url == "postgresql://db-host:6543/other"


def test_log_level_is_case_insensitive(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "info")
    assert Settings(_env_file=None).log_level == "INFO"


def test_invalid_log_level_raises(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "loud")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_get_settings_is_read_once():
    assert get_settings() is get_settings()


def test_data_dir_defaults_to_repo_data_folder():
    data_dir = Settings(_env_file=None).data_dir
    assert data_dir.is_absolute()
    assert data_dir.name == "data"
    assert (data_dir.parent / "backend" / "pyproject.toml").is_file()


def test_relative_data_dir_is_resolved_against_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", "somewhere")
    assert Settings(_env_file=None).data_dir == tmp_path.resolve() / "somewhere"


def test_model_cache_defaults_under_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert Settings(_env_file=None).fastembed_cache_path == tmp_path.resolve() / "models"


def test_relative_model_cache_is_resolved_against_cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", "models")
    assert Settings(_env_file=None).fastembed_cache_path == tmp_path.resolve() / "models"


def test_answer_settings_default_to_closed():
    settings = Settings(_env_file=None)
    assert settings.anthropic_api_key is None
    assert settings.access_code is None
    assert settings.answer_model == "claude-haiku-5-5"
    assert settings.daily_question_cap == 200


def test_secrets_are_read_and_hidden(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ACCESS_CODE", "maple")
    settings = Settings(_env_file=None)
    assert settings.access_code.get_secret_value() == "maple"
    assert "sk-test" not in repr(settings)


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ACCESS_CODE"])
def test_blank_secret_counts_as_unset(monkeypatch, name):
    monkeypatch.setenv(name, "  ")
    assert getattr(Settings(_env_file=None), name.lower()) is None


def test_negative_cap_is_rejected(monkeypatch):
    monkeypatch.setenv("DAILY_QUESTION_CAP", "-1")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
