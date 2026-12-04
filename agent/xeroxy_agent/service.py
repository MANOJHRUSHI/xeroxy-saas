from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from xeroxy_agent.build_config import load_build_config
from xeroxy_agent.client import AgentApiClient
from xeroxy_agent.config import AgentConfig, ConfigError, TokenStore, validate_server_url
from xeroxy_agent.logging_utils import setup_logging


@dataclass(frozen=True)
class PairResult:
    """Result of pairing a Windows print agent device."""

    config: AgentConfig
    device_id: str
    device_code: str
    name: str


def get_effective_server_url(config: AgentConfig) -> str:
    """Return configured server URL or fall back to build-time default URL."""
    saved = (config.server_url or "").strip()
    if saved:
        return saved
    return load_build_config().default_server_url


def is_device_paired(data_dir: Optional[Path] = None) -> bool:
    """Return True when both server_url and keyring device token exist."""
    cfg = AgentConfig.load(data_dir=data_dir)
    return bool((cfg.server_url or "").strip() and TokenStore.load_token())


def pair_device(
    *,
    server_url: str,
    pairing_code: str,
    printer: Optional[str] = None,
    sumatra_path: Optional[str] = None,
    libreoffice_path: Optional[str] = None,
    data_dir: Optional[Path] = None,
    client_factory: Callable[[str], AgentApiClient] = lambda url: AgentApiClient(url),
) -> PairResult:
    """Pair this shop PC with a one-time pairing code (GUI-independent)."""
    cleaned_code = (pairing_code or "").strip()
    if not cleaned_code:
        raise ConfigError("Please enter your one-time pairing code.")

    config = AgentConfig.load(data_dir=data_dir)
    setup_logging(config.logs_dir)

    validated_url = validate_server_url(server_url)
    client = client_factory(validated_url)
    try:
        result = client.pair(cleaned_code)
    finally:
        client.close()

    token = result["device_token"]
    TokenStore.save_token(token)

    config.server_url = validated_url
    config.device_id = result.get("device_id")
    config.device_code = result.get("device_code")
    if printer and printer.strip():
        config.default_printer = printer.strip()
    if sumatra_path and sumatra_path.strip():
        config.sumatra_pdf_path = sumatra_path.strip()
    if libreoffice_path and libreoffice_path.strip():
        config.libreoffice_path = libreoffice_path.strip()
    config.save()

    return PairResult(
        config=config,
        device_id=str(result.get("device_id") or ""),
        device_code=str(result.get("device_code") or ""),
        name=str(result.get("name") or ""),
    )


def update_default_printer(printer_name: str, data_dir: Optional[Path] = None) -> AgentConfig:
    """Persist a new default Windows printer in agent config."""
    cleaned = (printer_name or "").strip()
    if not cleaned:
        raise ConfigError("Please select a printer.")
    config = AgentConfig.load(data_dir=data_dir)
    config.default_printer = cleaned
    config.save()
    return config


def unpair_device(data_dir: Optional[Path] = None) -> AgentConfig:
    """Clear stored device credentials from keyring and reset paired device metadata."""
    TokenStore.delete_token()
    config = AgentConfig.load(data_dir=data_dir)
    config.device_id = None
    config.device_code = None
    config.save()
    return config
