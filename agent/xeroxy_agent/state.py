import json
import os
from pathlib import Path
from typing import Any, Optional


class AgentStateStore:
    """Crash-safe atomic state store tracking job & per-item print progress and result retries."""

    MAX_STORED_JOBS = 500

    def __init__(self, state_path: Path) -> None:
        self.state_path = state_path
        self._jobs: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.state_path.is_file():
            self._jobs = {}
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            raw_jobs = data.get("jobs", {})
            if isinstance(raw_jobs, dict):
                self._jobs = raw_jobs
                return
            # Backward-compatibility migration from legacy pending_results shape
            self._jobs = {}
            for job_id, info in (data.get("pending_results") or {}).items():
                self._jobs[str(job_id)] = {
                    "job_id": str(job_id),
                    "state": "FAILED" if info.get("status") == "FAILED" else "PRINTED",
                    "retry_count": 0,
                    "items": {},
                    "pending_result": {
                        "status": info.get("status", "FAILED"),
                        "error_message": info.get("error_message"),
                        "attempts": 0,
                        "next_retry_at": 0.0,
                    },
                }
        except Exception:
            self._jobs = {}

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        if len(self._jobs) > self.MAX_STORED_JOBS:
            # Keep active/pending jobs and most recent completed records
            removable = [
                jid
                for jid, rec in self._jobs.items()
                if not rec.get("pending_result") and rec.get("state") in {"REPORTED", "REPORT_REJECTED"}
            ]
            excess = len(self._jobs) - self.MAX_STORED_JOBS
            for jid in removable[: max(0, excess)]:
                self._jobs.pop(jid, None)

        tmp_path = self.state_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps({"jobs": self._jobs}, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.state_path)

    def get_job_record(self, job_id: str) -> Optional[dict[str, Any]]:
        return self._jobs.get(job_id)

    def recover_interrupted_jobs(self) -> list[str]:
        """Convert any STARTED job from a prior crash into a pending FAILED report without reprinting."""
        recovered: list[str] = []
        for job_id, rec in self._jobs.items():
            if rec.get("state") == "STARTED":
                rec["state"] = "FAILED"
                rec["pending_result"] = {
                    "status": "FAILED",
                    "error_message": "agent restarted during printing, check the printer",
                    "attempts": 0,
                    "next_retry_at": 0.0,
                }
                recovered.append(job_id)
        if recovered:
            self._save()
        return recovered

    def start_job(self, job_id: str, *, retry_count: int = 0) -> None:
        existing = self._jobs.get(job_id)
        items = dict(existing.get("items", {})) if existing else {}
        self._jobs[job_id] = {
            "job_id": job_id,
            "state": "STARTED",
            "retry_count": retry_count,
            "items": items,
            "pending_result": None,
        }
        self._save()

    def mark_item_started(self, job_id: str, item_id: str) -> None:
        rec = self._jobs.setdefault(
            job_id,
            {"job_id": job_id, "state": "STARTED", "retry_count": 0, "items": {}, "pending_result": None},
        )
        rec.setdefault("items", {})[item_id] = "STARTED"
        self._save()

    def mark_item_printed(self, job_id: str, item_id: str) -> None:
        rec = self._jobs.setdefault(
            job_id,
            {"job_id": job_id, "state": "STARTED", "retry_count": 0, "items": {}, "pending_result": None},
        )
        rec.setdefault("items", {})[item_id] = "PRINTED_FILE"
        self._save()

    def is_item_printed(self, job_id: str, item_id: str) -> bool:
        rec = self._jobs.get(job_id)
        if not rec:
            return False
        return rec.get("items", {}).get(item_id) == "PRINTED_FILE"

    def set_pending_result(
        self,
        job_id: str,
        *,
        status: str,
        error_message: Optional[str] = None,
        attempts: int = 0,
        next_retry_at: float = 0.0,
    ) -> None:
        rec = self._jobs.setdefault(
            job_id,
            {"job_id": job_id, "state": status, "retry_count": 0, "items": {}, "pending_result": None},
        )
        rec["state"] = status
        rec["pending_result"] = {
            "status": status,
            "error_message": error_message,
            "attempts": attempts,
            "next_retry_at": next_retry_at,
        }
        self._save()

    def schedule_retry(self, job_id: str, *, attempts: int, next_retry_at: float) -> None:
        rec = self._jobs.get(job_id)
        if rec and isinstance(rec.get("pending_result"), dict):
            rec["pending_result"]["attempts"] = attempts
            rec["pending_result"]["next_retry_at"] = next_retry_at
            self._save()

    def mark_reported(self, job_id: str, *, result_status: str) -> None:
        rec = self._jobs.setdefault(
            job_id,
            {"job_id": job_id, "state": "REPORTED", "retry_count": 0, "items": {}, "pending_result": None},
        )
        rec["state"] = "REPORTED"
        rec["last_reported_status"] = result_status
        rec["pending_result"] = None
        self._save()

    def mark_report_rejected(self, job_id: str, *, error_message: Optional[str] = None) -> None:
        rec = self._jobs.setdefault(
            job_id,
            {"job_id": job_id, "state": "REPORT_REJECTED", "retry_count": 0, "items": {}, "pending_result": None},
        )
        rec["state"] = "REPORT_REJECTED"
        rec["reject_reason"] = error_message
        rec["pending_result"] = None
        self._save()

    def has_pending_result(self, job_id: str) -> bool:
        rec = self._jobs.get(job_id)
        return bool(rec and isinstance(rec.get("pending_result"), dict))

    def should_skip_job(self, job_id: str, *, server_retry_count: int = 0) -> bool:
        rec = self._jobs.get(job_id)
        if not rec:
            return False
        if isinstance(rec.get("pending_result"), dict):
            return True
        state = rec.get("state")
        if state == "REPORTED":
            if rec.get("last_reported_status") == "PRINTED":
                return True
            if server_retry_count <= int(rec.get("retry_count", 0)):
                return True
        if state == "REPORT_REJECTED" and server_retry_count <= int(rec.get("retry_count", 0)):
            return True
        return False

    def pending_items(self) -> list[tuple[str, dict[str, Any]]]:
        result: list[tuple[str, dict[str, Any]]] = []
        for job_id, rec in self._jobs.items():
            pending = rec.get("pending_result")
            if isinstance(pending, dict):
                result.append((job_id, pending))
        return result
