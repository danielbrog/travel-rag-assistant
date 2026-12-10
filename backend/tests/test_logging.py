import logging

from travel_guide.main import configure_logging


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
