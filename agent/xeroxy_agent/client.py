from pathlib import Path
from typing import Any, Optional

import httpx

from xeroxy_agent.config import validate_server_url
from xeroxy_agent.logging_utils import TokenRedactingFilter


class AgentApiClient:
    """HTTP client communicating with the Xeroxy backend over HTTPS (or localhost in dev)."""

    def __init__(
        self,
        server_url: str,
        *,
        device_token: Optional[str] = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = validate_server_url(server_url)
        headers: dict[str, str] = {"Accept": "application/json"}
        if device_token:
            TokenRedactingFilter.register_secret(device_token)
            headers["Authorization"] = f"Bearer {device_token}"
        self._client = httpx.Client(base_url=self.base_url, headers=headers, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def pair(self, pairing_code: str) -> dict[str, Any]:
        res = self._client.post("/agent/pair", json={"pairing_code": pairing_code})
        res.raise_for_status()
        return res.json()

    def heartbeat(
        self,
        printers: list[str],
        selected_printer: Optional[str] = None,
    ) -> dict[str, Any]:
        res = self._client.post(
            "/agent/heartbeat",
            json={"printers": printers[:20], "selected_printer": selected_printer},
        )
        res.raise_for_status()
        return res.json()

    def get_next_job(self) -> Optional[dict[str, Any]]:
        res = self._client.get("/agent/jobs/next")
        res.raise_for_status()
        return res.json()

    def download_job_file(self, download_path: str, dest_path: Path) -> None:
        with self._client.stream("GET", download_path) as res:
            res.raise_for_status()
            with dest_path.open("wb") as handle:
                for chunk in res.iter_bytes():
                    handle.write(chunk)

    def report_result(
        self,
        job_id: str,
        status: str,
        error_message: Optional[str] = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"status": status}
        if error_message is not None:
            payload["error_message"] = error_message[:1000]
        res = self._client.post(f"/agent/jobs/{job_id}/result", json=payload)
        res.raise_for_status()
        return res.json()
