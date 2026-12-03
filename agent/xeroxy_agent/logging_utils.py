import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re

BEARER_PATTERN = re.compile(r"(Bearer\s+)[^\s,;\"']+", re.IGNORECASE)
DEVICE_TOKEN_PATTERN = re.compile(r"xry_dev_[A-Za-z0-9_-]+")


class TokenRedactingFilter(logging.Filter):
    """Ensure bearer credentials and device tokens never appear in log output."""

    _registered_secrets: set[str] = set()

    @classmethod
    def register_secret(cls, secret: str) -> None:
        cleaned = (secret or "").strip()
        if cleaned:
            cls._registered_secrets.add(cleaned)

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _redact(record.msg, self._registered_secrets)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: _redact(v, self._registered_secrets) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    _redact(arg, self._registered_secrets) if isinstance(arg, str) else arg
                    for arg in record.args
                )
        return True


def _redact(text: str, extra_secrets: set[str] | None = None) -> str:
    masked = BEARER_PATTERN.sub(r"\1[REDACTED]", text)
    masked = DEVICE_TOKEN_PATTERN.sub("[REDACTED_DEVICE_TOKEN]", masked)
    for secret in extra_secrets or ():
        if secret in masked:
            masked = masked.replace(secret, "[REDACTED_TOKEN]")
    return masked


def setup_logging(logs_dir: Path) -> logging.Logger:
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("xeroxy_agent")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    # Reset existing handlers cleanly if re-configured (e.g. tests or custom data dir)
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    redactor = TokenRedactingFilter()

    file_handler = RotatingFileHandler(
        logs_dir / "agent.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(redactor)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger
