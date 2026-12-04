from datetime import datetime
import logging
from pathlib import Path
import random
import shutil
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Optional
import uuid

from xeroxy_agent.client import AgentAuthError, AgentPermanentApiError
from xeroxy_agent.config import AgentConfig
from xeroxy_agent.converter import convert_to_pdf
from xeroxy_agent.errors import format_user_error
from xeroxy_agent.printer_runner import print_pdf
from xeroxy_agent.printers import list_printers
from xeroxy_agent.state import AgentStateStore

ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".jpg", ".jpeg", ".png"}
logger = logging.getLogger("xeroxy_agent.worker")


def _safe_ext(original_name: str) -> str:
    ext = Path(original_name or "").suffix.lower()
    return ext if ext in ALLOWED_EXTENSIONS else ".pdf"


class AgentRunner:
    """Main poll/heartbeat/print worker loop with crash recovery, backoff, and safety caps."""

    RESULT_RETRY_BASE_SECONDS = 2.0
    RESULT_RETRY_MAX_SECONDS = 300.0
    POLL_RETRY_MAX_SECONDS = 300.0

    def __init__(
        self,
        *,
        config: AgentConfig,
        api_client: Any,
        state_store: AgentStateStore,
        heartbeat_interval: float = 30.0,
        active_poll_interval: float = 5.0,
        idle_poll_interval: float = 30.0,
        on_status_change: Optional[Callable[[], None]] = None,
    ) -> None:
        self.config = config
        self.api = api_client
        self.state = state_store
        self.heartbeat_interval = heartbeat_interval
        self.active_poll_interval = active_poll_interval
        self.idle_poll_interval = idle_poll_interval
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.is_printing = threading.Event()
        self.on_status_change = on_status_change
        self.is_online: bool = False
        self.auth_revoked: bool = False
        self.last_error: Optional[str] = None
        self.last_job_code: Optional[str] = None
        self.last_job_status: Optional[str] = None
        self.last_job_at: Optional[str] = None
        self._last_heartbeat_at = 0.0
        self._poll_error_streak = 0

        recovered = self.state.recover_interrupted_jobs()
        for job_id in recovered:
            logger.warning(
                "Recovered interrupted STARTED job_id=%s; queued FAILED report after restart.",
                job_id,
            )

    def _notify_status(self) -> None:
        if self.on_status_change is not None:
            try:
                self.on_status_change()
            except Exception:
                pass

    @property
    def is_paused(self) -> bool:
        return self.pause_event.is_set()

    @property
    def is_job_printing(self) -> bool:
        return self.is_printing.is_set()

    def pause(self) -> None:
        self.pause_event.set()
        self._notify_status()

    def resume(self) -> None:
        self.pause_event.clear()
        self._notify_status()

    def _handle_revoked_auth(self, exc: AgentAuthError) -> None:
        msg = (
            f"Authentication rejected by server ({exc.status_code}): {exc.detail}. "
            "This device may be revoked or the shop subscription is inactive. Stopping agent."
        )
        logger.error(msg)
        print(msg, file=sys.stderr)
        self.is_online = False
        self.auth_revoked = True
        self.last_error = format_user_error(exc)
        self.stop_event.set()
        self._notify_status()

    def _try_report_now(
        self,
        job_id: str,
        *,
        status: str,
        error_message: Optional[str],
        attempts: int,
    ) -> None:
        try:
            self.api.report_result(job_id, status, error_message=error_message)
            self.state.mark_reported(job_id, result_status=status)
            logger.info("Reported job_id=%s status=%s", job_id, status)
        except AgentAuthError as exc:
            self.state.mark_report_rejected(job_id, error_message=str(exc))
            self._handle_revoked_auth(exc)
        except AgentPermanentApiError as exc:
            logger.error(
                "Permanent %s error reporting job_id=%s (%s); marking REPORT_REJECTED.",
                exc.status_code,
                job_id,
                exc.detail,
            )
            self.state.mark_report_rejected(job_id, error_message=exc.detail)
        except Exception as exc:
            next_attempts = attempts + 1
            backoff = min(
                self.RESULT_RETRY_MAX_SECONDS,
                self.RESULT_RETRY_BASE_SECONDS * (2 ** (next_attempts - 1)),
            )
            jitter = random.uniform(0.0, min(5.0, backoff * 0.2))
            next_retry_at = time.monotonic() + backoff + jitter
            self.state.schedule_retry(job_id, attempts=next_attempts, next_retry_at=next_retry_at)
            logger.warning(
                "Result report failed for job_id=%s (attempt %d, retry in %.1fs): %s",
                job_id,
                next_attempts,
                backoff + jitter,
                exc,
            )

    def _flush_pending_results(self) -> None:
        now = time.monotonic()
        for job_id, pending in self.state.pending_items():
            if self.stop_event.is_set():
                return
            if now < float(pending.get("next_retry_at", 0.0)):
                continue
            self._try_report_now(
                job_id,
                status=pending["status"],
                error_message=pending.get("error_message"),
                attempts=int(pending.get("attempts", 0)),
            )

    def _submit_result(
        self,
        job_id: str,
        *,
        status: str,
        error_message: Optional[str] = None,
    ) -> None:
        self.state.set_pending_result(
            job_id,
            status=status,
            error_message=error_message,
            attempts=0,
            next_retry_at=0.0,
        )
        self._try_report_now(job_id, status=status, error_message=error_message, attempts=0)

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
        server_retry = int(job.get("retry_count", 0))

        if self.state.should_skip_job(job_id, server_retry_count=server_retry):
            logger.info("Skipping duplicate job_id=%s (retry_count=%d).", job_id, server_retry)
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

        self.state.start_job(job_id, retry_count=server_retry)
        self.is_printing.set()
        self._notify_status()
        work_dir = Path(tempfile.mkdtemp(prefix="xeroxy_job_"))
        try:
            for item in items:
                item_id = str(item.get("id") or "")
                if item_id and self.state.is_item_printed(job_id, item_id):
                    logger.info(
                        "Skipping already printed item_id=%s for retried job_id=%s.",
                        item_id,
                        job_id,
                    )
                    continue

                if item_id:
                    self.state.mark_item_started(job_id, item_id)

                ext = _safe_ext(item.get("name") or item.get("original_filename") or "")
                random_src = work_dir / f"{uuid.uuid4().hex}{ext}"
                dl_path = item.get("download_path") or f"/agent/jobs/{job_id}/files/{item_id}"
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
                    max_copies=self.config.max_copies,
                    color_mode=item.get("color_mode", job.get("color_mode", "BW")),
                    duplex_mode=item.get("duplex_mode", job.get("duplex_mode", "SINGLE")),
                    page_range=item.get("page_range")
                    or item.get("page_range_spec")
                    or job.get("page_range", "ALL"),
                )
                if item_id:
                    self.state.mark_item_printed(job_id, item_id)

            self._submit_result(job_id, status="PRINTED")
            logger.info("Printed job_id=%s successfully.", job_id)
            self.last_job_code = str(job.get("job_code") or job_id)
            self.last_job_status = "PRINTED"
            self.last_job_at = datetime.now().strftime("%H:%M:%S")
            self.last_error = None
            self._notify_status()
        except AgentAuthError as exc:
            self._handle_revoked_auth(exc)
        except Exception as exc:
            err_msg = str(exc) or exc.__class__.__name__
            logger.error("Failed printing job_id=%s: %s", job_id, err_msg)
            self._submit_result(job_id, status="FAILED", error_message=err_msg)
            self.last_job_code = str(job.get("job_code") or job_id)
            self.last_job_status = "FAILED"
            self.last_job_at = datetime.now().strftime("%H:%M:%S")
            self.last_error = format_user_error(exc)
            self._notify_status()
        finally:
            self.is_printing.clear()
            shutil.rmtree(work_dir, ignore_errors=True)
            self._notify_status()

    def compute_next_wait_on_error(self) -> float:
        self._poll_error_streak += 1
        base = min(
            self.POLL_RETRY_MAX_SECONDS,
            self.active_poll_interval * (2 ** (self._poll_error_streak - 1)),
        )
        jitter = random.uniform(0.0, 2.0)
        return base + jitter

    def run_once(self) -> bool:
        """Execute one heartbeat/pending-flush/poll cycle. Returns True if a job was processed."""
        if self.stop_event.is_set():
            return False

        self._flush_pending_results()
        if self.stop_event.is_set():
            return False

        available_printers = list_printers()

        # Heartbeat runs independently so transient heartbeat failures never block job polling
        try:
            self._maybe_send_heartbeat(available_printers)
        except AgentAuthError as exc:
            self._handle_revoked_auth(exc)
            return False
        except Exception as exc:
            logger.warning("Heartbeat failed (continuing job polling): %s", exc)

        try:
            job = self.api.get_next_job()
            self._poll_error_streak = 0
            was_offline = not self.is_online or self.last_error is not None
            self.is_online = True
            self.last_error = None
            if was_offline:
                self._notify_status()
        except AgentAuthError as exc:
            self._handle_revoked_auth(exc)
            return False

        if not job:
            return False

        self.process_job(job, available_printers)
        return True

    def run_forever(self) -> None:
        while not self.stop_event.is_set():
            if self.pause_event.is_set():
                self.stop_event.wait(timeout=1.0)
                continue
            try:
                did_work = self.run_once()
                if self.stop_event.is_set():
                    break
                if did_work:
                    current_wait = self.active_poll_interval
                else:
                    current_wait = self.idle_poll_interval + random.uniform(0.0, 2.0)
            except Exception as exc:
                logger.error("Agent poll error: %s", exc)
                self.is_online = False
                self.last_error = format_user_error(exc)
                self._notify_status()
                current_wait = self.compute_next_wait_on_error()

            self.stop_event.wait(timeout=current_wait)
