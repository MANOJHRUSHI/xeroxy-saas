from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

from xeroxy_agent.config import validate_server_url
from xeroxy_agent.logging_utils import TokenRedactingFilter

DEFAULT_MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024  # 50 MB


class UnsafeUrlError(RuntimeError):
    """Raised when a URL/path violates /agent/ SSRF or cross-host redirect rules."""


class DownloadLimitError(RuntimeError):
    """Raised when a downloaded job file exceeds the maximum allowed size."""


class AgentAuthError(RuntimeError):
    """Raised when the server returns 401/403 indicating revoked device or inactive shop."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Authentication failed ({status_code}): {detail}")


class AgentPermanentApiError(RuntimeError):
    """Raised for permanent 4xx errors (e.g. 400, 404, 409) that should not be retried."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Permanent client error ({status_code}): {detail}")


class AgentTransientError(RuntimeError):
    """Raised for network errors or 5xx responses eligible for exponential backoff."""


def validate_agent_path(raw_path: str) -> str:
    """Allow only relative /agent/... paths; reject full URLs, foreign hosts, and traversal."""
    cleaned = (raw_path or "").strip()
    if not cleaned:
        raise UnsafeUrlError("Empty agent request path rejected.")
    if cleaned.startswith("//") or "\\" in cleaned:
        raise UnsafeUrlError(f"Unsafe path rejected: '{raw_path}'.")

    parts = urlsplit(cleaned)
    if parts.scheme or parts.netloc:
        raise UnsafeUrlError(
            f"External or full URL rejected ('{raw_path}'); only relative /agent/ paths are permitted."
        )
    if not parts.path.startswith("/agent/"):
        raise UnsafeUrlError(
            f"Path outside /agent/ rejected ('{raw_path}'); only /agent/ endpoints are allowed."
        )
    if ".." in parts.path.split("/"):
        raise UnsafeUrlError(f"Path traversal rejected in '{raw_path}'.")

    return parts.path + (f"?{parts.query}" if parts.query else "")


def _extract_error_detail(res: httpx.Response) -> str:
    try:
        data = res.json()
        if isinstance(data, dict) and "detail" in data:
            return str(data["detail"])
    except Exception:
        pass
    return res.text[:200] if res.text else f"HTTP {res.status_code}"


class AgentApiClient:
    """HTTP client communicating strictly with /agent/ endpoints on the configured server."""

    def __init__(
        self,
        server_url: str,
        *,
        device_token: Optional[str] = None,
        timeout: float = 30.0,
        max_download_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.base_url = validate_server_url(server_url)
        self._base_parts = urlsplit(self.base_url)
        self.max_download_bytes = max_download_bytes
        headers: dict[str, str] = {"Accept": "application/json"}
        if device_token:
            TokenRedactingFilter.register_secret(device_token)
            headers["Authorization"] = f"Bearer {device_token}"

        client_kwargs: dict[str, Any] = {
            "base_url": self.base_url,
            "headers": headers,
            "timeout": timeout,
            "follow_redirects": False,
            "event_hooks": {"request": [self._guard_request]},
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        self._client = httpx.Client(**client_kwargs)

    def _guard_request(self, request: httpx.Request) -> None:
        target_host = (request.url.host or "").lower()
        base_host = (self._base_parts.hostname or "").lower()
        target_port = request.url.port
        base_port = self._base_parts.port
        if (
            request.url.scheme != self._base_parts.scheme
            or target_host != base_host
            or target_port != base_port
        ):
            request.headers.pop("Authorization", None)
            raise UnsafeUrlError(
                f"Blocked request to unauthorized host '{request.url.scheme}://{request.url.netloc}'."
            )
        if not request.url.path.startswith("/agent/"):
            request.headers.pop("Authorization", None)
            raise UnsafeUrlError(f"Blocked non-agent request path '{request.url.path}'.")

    def _build_url(self, raw_path: str) -> str:
        safe_path = validate_agent_path(raw_path)
        return f"{self.base_url}{safe_path}"

    def _check_response(self, res: httpx.Response) -> None:
        if res.is_redirect:
            location = res.headers.get("location", "")
            raise UnsafeUrlError(
                f"Blocked redirect response ({res.status_code}) to '{location}'."
            )
        if res.status_code in (401, 403):
            raise AgentAuthError(res.status_code, _extract_error_detail(res))
        if 400 <= res.status_code < 500:
            raise AgentPermanentApiError(res.status_code, _extract_error_detail(res))
        if res.status_code >= 500:
            raise AgentTransientError(f"Server error {res.status_code}: {_extract_error_detail(res)}")

    def close(self) -> None:
        self._client.close()

    def get_version(self) -> dict[str, Any]:
        url = self._build_url("/agent/version")
        try:
            res = self._client.get(url)
        except httpx.RequestError as exc:
            raise AgentTransientError(str(exc)) from exc
        self._check_response(res)
        return res.json()

    def pair(self, pairing_code: str) -> dict[str, Any]:
        url = self._build_url("/agent/pair")
        try:
            res = self._client.post(url, json={"pairing_code": pairing_code})
        except httpx.RequestError as exc:
            raise AgentTransientError(str(exc)) from exc
        self._check_response(res)
        return res.json()

    def heartbeat(
        self,
        printers: list[str],
        selected_printer: Optional[str] = None,
    ) -> dict[str, Any]:
        url = self._build_url("/agent/heartbeat")
        try:
            res = self._client.post(
                url,
                json={"printers": printers[:20], "selected_printer": selected_printer},
            )
        except httpx.RequestError as exc:
            raise AgentTransientError(str(exc)) from exc
        self._check_response(res)
        return res.json()

    def get_next_job(self) -> Optional[dict[str, Any]]:
        url = self._build_url("/agent/jobs/next")
        try:
            res = self._client.get(url)
        except httpx.RequestError as exc:
            raise AgentTransientError(str(exc)) from exc
        self._check_response(res)
        if res.status_code == 204 or not res.content.strip():
            return None
        return res.json()

    def download_job_file(self, download_path: str, dest_path: Path) -> None:
        url = self._build_url(download_path)
        try:
            with self._client.stream("GET", url) as res:
                self._check_response(res)
                content_len_hdr = res.headers.get("content-length")
                if content_len_hdr and content_len_hdr.isdigit():
                    if int(content_len_hdr) > self.max_download_bytes:
                        raise DownloadLimitError(
                            f"File size ({content_len_hdr} bytes) exceeds {self.max_download_bytes} byte limit."
                        )

                total_bytes = 0
                with dest_path.open("wb") as handle:
                    for chunk in res.iter_bytes():
                        total_bytes += len(chunk)
                        if total_bytes > self.max_download_bytes:
                            raise DownloadLimitError(
                                f"Download exceeded maximum size of {self.max_download_bytes} bytes."
                            )
                        handle.write(chunk)
        except httpx.RequestError as exc:
            dest_path.unlink(missing_ok=True)
            raise AgentTransientError(str(exc)) from exc
        except Exception:
            dest_path.unlink(missing_ok=True)
            raise

    def report_result(
        self,
        job_id: str,
        status: str,
        error_message: Optional[str] = None,
    ) -> dict[str, Any]:
        url = self._build_url(f"/agent/jobs/{job_id}/result")
        payload: dict[str, Any] = {"status": status}
        if error_message is not None:
            payload["error_message"] = error_message[:1000]
        try:
            res = self._client.post(url, json=payload)
        except httpx.RequestError as exc:
            raise AgentTransientError(str(exc)) from exc
        self._check_response(res)
        return res.json()
