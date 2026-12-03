from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import sys
from typing import Optional
from urllib.parse import urlparse

import keyring

from xeroxy_agent.logging_utils import TokenRedactingFilter

KEYRING_SERVICE = "xeroxy-agent"
KEYRING_USERNAME = "device_token"
LOCALHOST_NAMES = {"localhost", "127.0.0.1", "::1"}

DEFAULT_SUMATRA_CANDIDATES = [
    r"C:\Program Files\SumatraPDF\SumatraPDF.exe",
    r"C:\Program Files (x86)\SumatraPDF\SumatraPDF.exe",
]
DEFAULT_LIBREOFFICE_CANDIDATES = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
]


class ConfigError(RuntimeError):
    """Raised when agent configuration or required external binary is invalid or missing."""


def get_app_data_dir() -> Path:
    override = os.environ.get("XEROXY_AGENT_DATA_DIR", "").strip()
    if override:
        return Path(override)
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app_data) / "XeroxyAgent"
    xdg_data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg_data) / "XeroxyAgent"


def validate_server_url(url: str) -> str:
    """Enforce HTTPS for remote URLs; permit HTTP only for localhost."""
    cleaned = (url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise ConfigError(f"Invalid server URL: '{url}'. Must start with https:// (or http://localhost).")
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" and hostname not in LOCALHOST_NAMES:
        raise ConfigError(
            f"Insecure HTTP URL rejected for non-localhost server '{hostname}'. Use HTTPS."
        )
    return cleaned


def _detect_default_path(candidates: list[str], fallback: str) -> str:
    for item in candidates:
        if Path(item).is_file():
            return item
    return fallback


class TokenStore:
    """Stores the device authentication token securely in OS keyring (Windows Credential Manager)."""

    @staticmethod
    def save_token(token: str) -> None:
        TokenRedactingFilter.register_secret(token)
        keyring.set_password(KEYRING_SERVICE, KEYRING_USERNAME, token)

    @staticmethod
    def load_token() -> Optional[str]:
        token = keyring.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
        if token:
            TokenRedactingFilter.register_secret(token)
        return token


@dataclass
class AgentConfig:
    server_url: str = ""
    default_printer: Optional[str] = None
    sumatra_pdf_path: str = field(
        default_factory=lambda: _detect_default_path(
            DEFAULT_SUMATRA_CANDIDATES, DEFAULT_SUMATRA_CANDIDATES[0]
        )
    )
    libreoffice_path: str = field(
        default_factory=lambda: _detect_default_path(
            DEFAULT_LIBREOFFICE_CANDIDATES, DEFAULT_LIBREOFFICE_CANDIDATES[0]
        )
    )
    device_id: Optional[str] = None
    device_code: Optional[str] = None
    max_copies: int = field(
        default_factory=lambda: max(1, int(os.environ.get("XEROXY_AGENT_MAX_COPIES", "100")))
    )
    max_download_mb: int = field(
        default_factory=lambda: max(1, int(os.environ.get("XEROXY_AGENT_MAX_DOWNLOAD_MB", "50")))
    )
    data_dir: Path = field(default_factory=get_app_data_dir)

    @property
    def config_path(self) -> Path:
        return self.data_dir / "config.json"

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        payload = asdict(self)
        payload.pop("data_dir", None)
        payload.pop("max_copies", None)
        payload.pop("max_download_mb", None)
        tmp_path = self.config_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.config_path)

    @classmethod
    def load(cls, data_dir: Optional[Path] = None) -> "AgentConfig":
        resolved_dir = data_dir or get_app_data_dir()
        cfg_file = resolved_dir / "config.json"
        if not cfg_file.is_file():
            return cls(data_dir=resolved_dir)
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        return cls(
            server_url=raw.get("server_url", ""),
            default_printer=raw.get("default_printer"),
            sumatra_pdf_path=raw.get(
                "sumatra_pdf_path",
                _detect_default_path(DEFAULT_SUMATRA_CANDIDATES, DEFAULT_SUMATRA_CANDIDATES[0]),
            ),
            libreoffice_path=raw.get(
                "libreoffice_path",
                _detect_default_path(DEFAULT_LIBREOFFICE_CANDIDATES, DEFAULT_LIBREOFFICE_CANDIDATES[0]),
            ),
            device_id=raw.get("device_id"),
            device_code=raw.get("device_code"),
            data_dir=resolved_dir,
        )

    def require_sumatra_path(self) -> Path:
        path = Path(self.sumatra_pdf_path)
        if not self.sumatra_pdf_path or not path.is_file():
            raise ConfigError(
                f"SumatraPDF executable not found at '{self.sumatra_pdf_path}'. "
                "Install SumatraPDF or pass --sumatra-path."
            )
        return path

    def require_libreoffice_path(self) -> Path:
        path = Path(self.libreoffice_path)
        if not self.libreoffice_path or not path.is_file():
            raise ConfigError(
                f"LibreOffice (soffice.exe) not found at '{self.libreoffice_path}'. "
                "Install LibreOffice or pass --libreoffice-path."
            )
        return path
