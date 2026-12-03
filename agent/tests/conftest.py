import logging
import pytest


@pytest.fixture(autouse=True)
def reset_agent_logger_handlers():
    yield
    logger = logging.getLogger("xeroxy_agent")
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
