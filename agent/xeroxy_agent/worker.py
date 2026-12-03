import logging
from pathlib import Path
import random
import shutil
import tempfile
import threading
import time
from typing import Any, Optional
import uuid

from xeroxy_agent.config import AgentConfig
from xeroxy_agent.converter import convert_to_pdf
from xeroxy_agent.printer_runner import PrintExecutionError, print_pdf
from xeroxy_agent.printers import list_printers
from xeroxy_agent.state import AgentStateStore

ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png"}
logger = logging.getLogger("xeroxy_agent.worker")


def _safe_ext(original_name: str) -> str:
    ext = Path(original_name or "").suffix.lower()
    return ext if ext in ALLOWED_EXTENSIONS else ".pdf"


class AgentRunner:
    """Main poll/heartbeat/print worker loop with local idempotency and temp cleanup."""

    def __init__(
        self,
        *,
        config: AgentConfig,
        api_client: Any,
        state_store: AgentStateStore,
        heartbeat_interval: float = 30.0,
        active_poll_interval: float = 5.0,
        idle_poll_interval: float = 30.0,
    ) -> None:
        self.config = config
        self.api = api_client
        self.state = state_store
        self.heartbeat_interval = heartbeat_interval
        self.active_poll_interval = active_poll_interval
        self.idle_poll_interval = idle_poll_interval
        self.stop_event = threading.Event()
        self._last_heartbeat_at = 0.0

    def _flush_pending_results(self) -> None:
        for job_id, info in self.state.pending_items():
            try:
                self.api.report_result(
                    job_id,
                    info["status"],
                    error_message=info.get("error_message"),
                )
                self.state.clear_pending_result(job_id)
                logger.info("Accepted delayed result for job_id=%s status=%s", job_id, info["status"])
            except Exception as exc:
                logger.warning("Retry pending result failed for job_id=%s: %s", job_id, exc)

    def _submit_result(
        self,
        job_id: str,
        *,
        status: str,
        error_message: Optional[str] = None,
    ) -> None:
        self.state.mark_pending_result(job_id, status=status, error_message=error_message)
        try:
            self.api.report_result(job_id, status, error_message=error_message)
            self.state.clear_pending_result(job_id)
        except Exception as exc:
            logger.warning(
                "Could not submit result for job_id=%s (will retry next cycle): %s",
                job_id,
                exc,
            )

    def _maybe_send_heartbeat(self, available_printers: list[str]) -> None:
        now = time.monotonic()
        if (now - self._last_heartbeat_at) >= self.heartbeat_interval:
            self.api.heartbeat(
                printers=available_printers[:20],
                selected_printer=self.config.default_printer,
            )
            self._last_heartbeat_at = now

    def process_job(self, job: dict[str, Any], available_printers: list[str]) -> None:
        job_id = str(job["job_id"])
        if self.state.was_handled(job_id):
            logger.info("Skipping duplicate print for job_id=%s.", job_id)
            if self.state.has_pending_result(job_id):
                self._flush_pending_results()
            return

        printer_name = (self.config.default_printer or "").strip()
        if not printer_name:
            self._submit_result(
                job_id,
                status="FAILED",
                error_message="No default printer configured on agent.",
            )
            return
        if printer_name not in available_printers:
            self._submit_result(
                job_id,
                status="FAILED",
                error_message=f"Configured printer '{printer_name}' is missing or offline.",
            )
            return

        items = job.get("files") or job.get("items") or []
        if not items and job.get("download_path"):
            items = [
                {
                    "id": job_id,
                    "name": "document.pdf",
                    "download_path": job["download_path"],
                    "copies": job.get("copies", 1),
                    "color_mode": job.get("color_mode", "BW"),
                    "duplex_mode": job.get("duplex_mode", "SINGLE"),
                    "page_range": job.get("page_range", "ALL"),
                }
            ]

        work_dir = Path(tempfile.mkdtemp(prefix="xeroxy_job_"))
        try:
            for item in items:
                ext = _safe_ext(item.get("name") or item.get("original_filename") or "")
                random_src = work_dir / f"{uuid.uuid4().hex}{ext}"
                dl_path = item.get("download_path") or f"/agent/jobs/{job_id}/files/{item['id']}"
                self.api.download_job_file(dl_path, random_src)

                pdf_to_print = convert_to_pdf(
                    random_src,
                    work_dir,
                    libreoffice_path=self.config.libreoffice_path,
                )
                print_pdf(
                    sumatra_path=self.config.sumatra_pdf_path,
                    printer_name=printer_name,
                    pdf_path=pdf_to_print,
                    copies=int(item.get("copies", job.get("copies", 1))),
                    color_mode=item.get("color_mode", job.get("color_mode", "BW")),
                    duplex_mode=item.get("duplex_mode", job.get("duplex_mode", "SINGLE")),
                    page_range=item.get("page_range")
                    or item.get("page_range_spec")
                    or job.get("page_range", "ALL"),
                )

            self._submit_result(job_id, status="PRINTED")
            logger.info("Printed job_id=%s successfully.", job_id)
        except Exception as exc:
            err_msg = str(exc) or exc.__class__.__name__
            logger.error("Failed printing job_id=%s: %s", job_id, err_msg)
            self._submit_result(job_id, status="FAILED", error_message=err_msg)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def run_once(self) -> bool:
        """Execute one heartbeat/pending-flush/poll cycle. Returns True if a job was processed."""
        self._flush_pending_results()
        available_printers = list_printers()
        self._maybe_send_heartbeat(available_printers)

        job = self.api.get_next_job()
        if not job:
            return False

        self.process_job(job, available_printers)
        return True

    def run_forever(self) -> None:
        current_wait = self.active_poll_interval
        while not self.stop_event.is_set():
            try:
                did_work = self.run_once()
                if did_work:
                    current_wait = self.active_poll_interval
                else:
                    current_wait = self.idle_poll_interval
            except Exception as exc:
                logger.error("Agent loop error: %s", exc)
                current_wait = self.idle_poll_interval

            jitter = random.uniform(0.0, 2.0) if current_wait >= self.idle_poll_interval else 0.0
            self.stop_event.wait(timeout=current_wait + jitter)
