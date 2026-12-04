import httpx

from xeroxy_agent.client import (
    AgentAuthError,
    AgentPermanentApiError,
    AgentTransientError,
    DownloadLimitError,
    UnsafeUrlError,
)
from xeroxy_agent.config import ConfigError
from xeroxy_agent.converter import ConversionError
from xeroxy_agent.printer_runner import PrintExecutionError
from xeroxy_agent.updater import UpdateBlockedByPrintJobError, UpdateVerificationError


def format_user_error(exc: Exception) -> str:
    """Translate internal exceptions into clear plain-language messages without stack traces."""
    if isinstance(exc, AgentAuthError):
        return (
            "This device is disconnected or your shop subscription is inactive. "
            "Pair the device again or check your Xeroxy subscription."
        )

    if isinstance(exc, AgentPermanentApiError):
        detail = (exc.detail or "").strip()
        lowered = detail.lower()
        if any(word in lowered for word in ("expire", "invalid", "pairing", "used", "not found")):
            return (
                "Pairing code is expired or invalid. "
                "Generate a new code in your Xeroxy dashboard and try again."
            )
        if detail:
            return f"Server rejected the request: {detail[:180]}"
        return "The server could not complete that request. Please try again."

    if isinstance(
        exc,
        (
            AgentTransientError,
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.NetworkError,
            ConnectionError,
            TimeoutError,
        ),
    ):
        return "No internet connection or Xeroxy server is unreachable. Check your connection and try again."

    if isinstance(exc, ConfigError):
        msg = str(exc).strip()
        lowered = msg.lower()
        if "sumatrapdf" in lowered:
            return "Printing engine (SumatraPDF) could not be found. Please reinstall Xeroxy Print Agent."
        if "libreoffice" in lowered:
            return "LibreOffice is required to print Word documents (.doc/.docx). Install LibreOffice or convert to PDF."
        if "printer" in lowered:
            return "Selected printer is missing or unavailable. Choose an installed printer in Settings."
        return msg or "Agent configuration is incomplete."

    if isinstance(exc, UpdateVerificationError):
        return (
            "The downloaded update failed security verification and was discarded. "
            "Please try again later or download the latest installer from your dashboard."
        )

    if isinstance(exc, UpdateBlockedByPrintJobError):
        return "A print job is currently printing. Please wait until it finishes before updating."

    if isinstance(exc, (PrintExecutionError, ConversionError, DownloadLimitError, UnsafeUrlError)):
        return str(exc).strip() or "Unable to process this print job."

    return "Something went wrong. Please check your internet connection and printer, then try again."
