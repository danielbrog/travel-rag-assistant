import logging

from travel_guide import main
from travel_guide.config import Settings
from travel_guide.main import configure_logging, create_app


def test_app_logs_reach_stderr_at_configured_level(capsys):
    configure_logging("INFO")
    logger = logging.getLogger("travel_guide.example")
    logger.info("shown")
    logger.debug("hidden")
    err = capsys.readouterr().err
    assert "INFO travel_guide.example: shown" in err
    assert "hidden" not in err


def test_configure_logging_does_not_stack_handlers():
    configure_logging("INFO")
    configure_logging("DEBUG")
    logger = logging.getLogger("travel_guide")
    assert len(logger.handlers) == 1
    assert logger.level == logging.DEBUG


def test_startup_warns_with_missing_variable_names_only(monkeypatch, capsys):
    settings = Settings(
        _env_file=None,
        access_code="maple-secret",
        anthropic_api_key=None,
        anthropic_federation_rule_id="fdrl_secret_value",
        anthropic_organization_id=None,
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    create_app()
    err = capsys.readouterr().err
    assert "answers are off until set: ANTHROPIC_ORGANIZATION_ID" in err
    assert "secret" not in err
