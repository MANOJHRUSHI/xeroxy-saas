from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, Optional

import httpx

from xeroxy_agent.client import AgentApiClient, AgentTransientError, DownloadLimitError
from xeroxy_agent.config import validate_server_url

MAX_INSTALLER_DOWNLOAD_BYTES = 250 * 1024 * 1024  # 250 MB
AUTO_UPDATE_INTERVAL_SECONDS = 6 * 60 * 60  # 6 hours
SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class UpdateVerificationError(RuntimeError):
    """Raised when a downloaded update installer fails SHA256 verification."""


class UpdateBlockedByPrintJobError(RuntimeError):
    """Raised when an update attempt is blocked because a print job is actively running."""


@dataclass(frozen=True)
class UpdateInfo:
    """Result of checking GET /agent/version."""

    current_version: str
    latest_version: str
    download_url: Optional[str]
    download_sha256: Optional[str]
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


def normalize_sha256(checksum: Optional[str]) -> Optional[str]:
    """Return lowercase 64-char SHA256 hex digest or None if missing/invalid."""
    cleaned = (checksum or "").strip().lower()
    if SHA256_HEX_PATTERN.fullmatch(cleaned):
        return cleaned
    return None


def is_update_available(
    current_version: str,
    latest_version: str,
    download_url: Optional[str],
    download_sha256: Optional[str] = None,
) -> bool:
    """Return True when latest_version is newer and both download_url and download_sha256 are valid."""
    if not download_url or not download_url.strip():
        return False
    if normalize_sha256(download_sha256) is None:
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
    """Fetch GET /agent/version from server and report whether a newer verified installer exists."""
    client = AgentApiClient(server_url, transport=transport)
    try:
        data = client.get_version()
    finally:
        client.close()

    latest = str(data.get("latest_version") or current_version).strip()
    download_url = str(data.get("download_url") or "").strip() or None
    download_sha256 = normalize_sha256(data.get("download_sha256"))
    available = is_update_available(current_version, latest, download_url, download_sha256)
    return UpdateInfo(
        current_version=current_version,
        latest_version=latest,
        download_url=download_url,
        download_sha256=download_sha256,
        update_available=available,
    )


def compute_file_sha256(file_path: Path) -> str:
    """Compute SHA256 hex digest of a file on disk."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_installer_sha256(installer_path: Path, expected_sha256: Optional[str]) -> str:
    """Verify installer checksum against expected SHA256; delete file and raise on mismatch."""
    normalized_expected = normalize_sha256(expected_sha256)
    if normalized_expected is None:
        installer_path.unlink(missing_ok=True)
        raise UpdateVerificationError(
            "Update checksum missing or invalid. Refusing to run unverified installer."
        )
    actual = compute_file_sha256(installer_path)
    if actual != normalized_expected:
        installer_path.unlink(missing_ok=True)
        raise UpdateVerificationError(
            "Downloaded installer checksum does not match server SHA256. Update cancelled."
        )
    return actual


def can_apply_update(runner: Optional[Any]) -> bool:
    """Return False when a print job is currently active so updates never interrupt printing."""
    if runner is None:
        return True
    return not bool(getattr(runner, "is_job_printing", False))


def download_installer(
    download_url: str,
    *,
    expected_sha256: str,
    dest_dir: Optional[Path] = None,
    transport: Optional[httpx.BaseTransport] = None,
) -> Path:
    """Download Xeroxy-Agent-Setup.exe safely, verify its SHA256, and never send device credentials."""
    normalized_expected = normalize_sha256(expected_sha256)
    if normalized_expected is None:
        raise UpdateVerificationError(
            "Update checksum missing or invalid. Refusing to download unverified installer."
        )

    safe_url = validate_server_url(download_url)
    target_dir = dest_dir or Path(tempfile.mkdtemp(prefix="xeroxy_update_"))
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_path = target_dir / "Xeroxy-Agent-Setup.exe"

    kwargs: dict[str, Any] = {"timeout": 120.0, "follow_redirects": True}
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

    verify_installer_sha256(dest_path, normalized_expected)
    return dest_path


def launch_installer(installer_path: Path, *, runner: Optional[Any] = None) -> None:
    """Launch the downloaded Windows installer executable unless a job is actively printing."""
    if not can_apply_update(runner):
        raise UpdateBlockedByPrintJobError(
            "A print job is currently printing. Wait for it to finish before updating."
        )
    subprocess.Popen([str(installer_path)], shell=False)
