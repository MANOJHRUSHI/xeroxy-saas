import json
from pathlib import Path
from typing import Any, Optional


class AgentStateStore:
    """Persists completed job results locally until the server accepts /result (and guards duplicates)."""

    MAX_RECENT_ACCEPTED = 500

    def __init__(self, state_path: Path) -> None:
        self.state_path = state_path
        self._pending_results: dict[str, dict[str, Any]] = {}
        self._accepted_job_ids: list[str] = []
        self._load()

    def _load(self) -> None:
        if not self.state_path.is_file():
            self._pending_results = {}
            self._accepted_job_ids = []
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            raw = data.get("pending_results", {})
            raw_acc = data.get("accepted_job_ids", [])
            self._pending_results = raw if isinstance(raw, dict) else {}
            self._accepted_job_ids = [str(x) for x in raw_acc] if isinstance(raw_acc, list) else []
        except Exception:
            self._pending_results = {}
            self._accepted_job_ids = []

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.state_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(
                {
                    "pending_results": self._pending_results,
                    "accepted_job_ids": self._accepted_job_ids[-self.MAX_RECENT_ACCEPTED :],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        tmp_path.replace(self.state_path)

    def has_pending_result(self, job_id: str) -> bool:
        return job_id in self._pending_results

    def was_handled(self, job_id: str) -> bool:
        return job_id in self._pending_results or job_id in self._accepted_job_ids

    def mark_pending_result(
        self,
        job_id: str,
        *,
        status: str,
        error_message: Optional[str] = None,
    ) -> None:
        self._pending_results[job_id] = {
            "status": status,
            "error_message": error_message,
        }
        self._save()

    def clear_pending_result(self, job_id: str) -> None:
        changed = False
        if job_id in self._pending_results:
            self._pending_results.pop(job_id, None)
            changed = True
        if job_id not in self._accepted_job_ids:
            self._accepted_job_ids.append(job_id)
            if len(self._accepted_job_ids) > self.MAX_RECENT_ACCEPTED:
                self._accepted_job_ids = self._accepted_job_ids[-self.MAX_RECENT_ACCEPTED :]
            changed = True
        if changed:
            self._save()

    def pending_items(self) -> list[tuple[str, dict[str, Any]]]:
        return list(self._pending_results.items())
