from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Optional

import httpx

from xeroxy_agent.client import AgentApiClient, AgentTransientError, DownloadLimitError
from xeroxy_agent.config import validate_server_url

MAX_INSTALLER_DOWNLOAD_BYTES = 250 * 1024 * 1024  # 250 MB
AUTO_UPDATE_INTERVAL_SECONDS = 6 * 60 * 60  # 6 hours


@dataclass(frozen=True)
class UpdateInfo:
    """Result of checking GET /agent/version."""

    current_version: str
    latest_version: str
    download_url: Optional[str]
    update_available: bool


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse semantic version string like '0.2.1' or 'v1.0.0' into an integer tuple."""
    cleaned = (version_str or "").strip().lstrip("vV")
    if not cleaned:
        return (0,)
    parts: list[int] = []
    for segment in cleaned.split("."):
        match = re.match(r"(\d+)", segment.strip())
        parts.append(int(match.group(1)) if match else 0)
    return tuple(parts) if parts else (0,)


def compare_versions(version_a: str, version_b: str) -> int:
    """Return 1 if version_a > version_b, -1 if version_a < version_b, 0 if equal."""
    parsed_a = parse_version(version_a)
    parsed_b = parse_version(version_b)
    max_len = max(len(parsed_a), len(parsed_b))
    padded_a = parsed_a + (0,) * (max_len - len(parsed_a))
    padded_b = parsed_b + (0,) * (max_len - len(parsed_b))
    if padded_a > padded_b:
        return 1
    if padded_a < padded_b:
        return -1
    return 0


def is_update_available(
    current_version: str,
    latest_version: str,
    download_url: Optional[str],
) -> bool:
    """Return True when latest_version is strictly newer than current_version and download_url is valid."""
    if not download_url or not download_url.strip():
        return False
    try:
        validate_server_url(download_url)
    except Exception:
        return False
    return compare_versions(latest_version, current_version) > 0


def check_for_update(
    server_url: str,
    current_version: str,
    *,
    transport: Optional[httpx.BaseTransport] = None,
) -> UpdateInfo:
    """Fetch GET /agent/version from server and report whether a newer installer exists."""
    client = AgentApiClient(server_url, transport=transport)
    try:
        data = client.get_version()
    finally:
        client.close()

    latest = str(data.get("latest_version") or current_version).strip()
    download_url = str(data.get("download_url") or "").strip() or None
    available = is_update_available(current_version, latest, download_url)
    return UpdateInfo(
        current_version=current_version,
        latest_version=latest,
        download_url=download_url,
        update_available=available,
    )


def download_installer(
    download_url: str,
    *,
    dest_dir: Optional[Path] = None,
    transport: Optional[httpx.BaseTransport] = None,
) -> Path:
    """Download Xeroxy-Agent-Setup.exe safely without sending device credentials."""
    safe_url = validate_server_url(download_url)
    target_dir = dest_dir or Path(tempfile.mkdtemp(prefix="xeroxy_update_"))
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_path = target_dir / "Xeroxy-Agent-Setup.exe"

    kwargs = {"timeout": 120.0, "follow_redirects": True}
    if transport is not None:
        kwargs["transport"] = transport

    try:
        with httpx.Client(**kwargs) as client:
            with client.stream("GET", safe_url) as res:
                res.raise_for_status()
                content_len = res.headers.get("content-length")
                if content_len and content_len.isdigit():
                    if int(content_len) > MAX_INSTALLER_DOWNLOAD_BYTES:
                        raise DownloadLimitError("Installer file exceeds safety download size limit.")
                total = 0
                with dest_path.open("wb") as handle:
                    for chunk in res.iter_bytes():
                        total += len(chunk)
                        if total > MAX_INSTALLER_DOWNLOAD_BYTES:
                            raise DownloadLimitError("Installer download exceeded maximum allowed size.")
                        handle.write(chunk)
    except DownloadLimitError:
        dest_path.unlink(missing_ok=True)
        raise
    except httpx.HTTPError as exc:
        dest_path.unlink(missing_ok=True)
        raise AgentTransientError(f"Could not download update: {exc}") from exc

    return dest_path


def launch_installer(installer_path: Path) -> None:
    """Launch the downloaded Windows installer executable."""
    subprocess.Popen([str(installer_path)], shell=False)
