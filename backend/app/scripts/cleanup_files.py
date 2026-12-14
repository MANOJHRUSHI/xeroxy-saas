import argparse
from datetime import datetime, timedelta, timezone
import logging
import threading
import time
from typing import Optional

from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine
from app.models.enums import ActorType, JobStatus
from app.models.job import PrintJob, PrintJobItem, PrintJobLog
from app.services.storage_service import StorageBackend, StorageError, get_storage_backend

logger = logging.getLogger(__name__)

# Fixed advisory lock key for multi-instance PostgreSQL cleanup coordination
CLEANUP_ADVISORY_LOCK_ID = 73910421
MAX_FILE_DELETE_ATTEMPTS = 5
CLEANUP_BATCH_SIZE = 500
_local_cleanup_lock = threading.Lock()

ACTIVE_PROTECTED_STATUSES = {
    JobStatus.ACCEPTED,
    JobStatus.PRINTING,
    JobStatus.READY,
}

TERMINAL_CLEANUP_STATUSES = {
    JobStatus.COMPLETED,
    JobStatus.CANCELLED,
    JobStatus.REJECTED,
}


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def cleanup_expired_files(
    db: Session,
    *,
    now: Optional[datetime] = None,
    storage: Optional[StorageBackend] = None,
    dry_run: bool = False,
    limit: int = CLEANUP_BATCH_SIZE,
) -> int:
    """
    Safely clean up stored print files using the configured StorageBackend:
    - Never delete files for ACCEPTED, PRINTING, or READY jobs, or non-expired PENDING jobs.
    - For PENDING jobs older than PENDING_JOB_EXPIRY_HOURS, mark EXPIRED first, then delete file.
    - For COMPLETED/CANCELLED/REJECTED jobs older than FILE_RETENTION_DAYS (or past expires_at),
      and EXPIRED jobs, delete file and set file_deleted=True.
    - When dry_run=True, evaluate and return the cleanable job count without deleting files or mutating DB.
    Idempotent. Returns the number of jobs whose files were (or would be) cleaned up.
    """
    started = time.monotonic()
    settings = get_settings()
    backend = None if dry_run else (storage or get_storage_backend(settings))
    current_time = _to_utc(now) if now is not None else datetime.now(timezone.utc)
    retention_cutoff = current_time - timedelta(days=settings.file_retention_days)
    pending_cutoff = current_time - timedelta(hours=settings.pending_job_expiry_hours)

    jobs = db.scalars(
        select(PrintJob)
        .options(selectinload(PrintJob.items))
        .where(
            PrintJob.file_deleted.is_(False),
            PrintJob.file_delete_attempts < MAX_FILE_DELETE_ATTEMPTS,
            PrintJob.status.notin_(ACTIVE_PROTECTED_STATUSES),
            PrintJob.items.any(),
            or_(
                and_(
                    PrintJob.status == JobStatus.PENDING,
                    PrintJob.created_at <= pending_cutoff,
                ),
                PrintJob.status == JobStatus.EXPIRED,
                and_(
                    PrintJob.status.in_(TERMINAL_CLEANUP_STATUSES),
                    or_(
                        PrintJob.updated_at <= retention_cutoff,
                        PrintJob.items.any(PrintJobItem.expires_at <= current_time),
                    ),
                ),
            ),
        )
        .order_by(PrintJob.created_at, PrintJob.id)
        .limit(limit)
    ).all()

    jobs_examined = len(jobs)
    deleted_jobs = 0
    jobs_failed = 0
    deleted_files = 0
    failed_files = 0
    has_db_changes = False

    for job in jobs:
        if job.status in ACTIVE_PROTECTED_STATUSES:
            continue

        items = list(job.items)
        if not items:
            continue

        original_status = job.status
        if job.status == JobStatus.PENDING:
            if _to_utc(job.created_at) > pending_cutoff:
                continue
            if not dry_run:
                # First mark the job EXPIRED, then delete its file
                job.status = JobStatus.EXPIRED
                db.add(
                    PrintJobLog(
                        print_job_id=job.id,
                        actor_type=ActorType.SYSTEM,
                        actor_id=None,
                        previous_status=JobStatus.PENDING.value,
                        new_status=JobStatus.EXPIRED.value,
                        message="Pending job expired after retention window.",
                    )
                )
                has_db_changes = True
            should_delete = True
        elif job.status == JobStatus.EXPIRED:
            should_delete = True
        elif job.status in TERMINAL_CLEANUP_STATUSES:
            is_old_terminal = _to_utc(job.updated_at) <= retention_cutoff
            has_expired_item = any(_to_utc(item.expires_at) <= current_time for item in items)
            should_delete = is_old_terminal or has_expired_item
        else:
            should_delete = False

        if not should_delete:
            continue

        if dry_run:
            deleted_files += sum(1 for item in items if item.file_deleted_at is None)
            deleted_jobs += 1
            continue

        assert backend is not None
        job_had_failure = False
        failed_items_info: list[tuple[str, str]] = []
        for item in items:
            try:
                backend.delete(item.storage_path)
            except (StorageError, Exception) as exc:
                failed_files += 1
                job_had_failure = True
                error_type = type(exc).__name__
                failed_items_info.append((item.stored_filename, error_type))
                logger.warning(
                    "Failed to delete file %s for job %s (%s): %s",
                    item.stored_filename,
                    job.job_code,
                    error_type,
                    exc,
                )
                continue

            if item.file_deleted_at is None:
                item.file_deleted_at = current_time
                has_db_changes = True
                deleted_files += 1
            logger.info(
                "Deleted file %s for job %s (status=%s)",
                item.stored_filename,
                job.job_code,
                job.status.value,
            )

        if job_had_failure:
            jobs_failed += 1
            job.file_delete_attempts = min(
                job.file_delete_attempts + 1,
                MAX_FILE_DELETE_ATTEMPTS,
            )
            has_db_changes = True
            if job.file_delete_attempts >= MAX_FILE_DELETE_ATTEMPTS:
                failed_summary = ", ".join(
                    f"{fname} ({err})" for fname, err in failed_items_info
                )
                cap_msg = (
                    f"Permanent file deletion failure for job {job.job_code} "
                    f"after {job.file_delete_attempts} attempts: "
                    f"failed files [{failed_summary}]."
                )
                db.add(
                    PrintJobLog(
                        print_job_id=job.id,
                        actor_type=ActorType.SYSTEM,
                        actor_id=None,
                        previous_status=original_status.value,
                        new_status=job.status.value,
                        message=cap_msg,
                    )
                )
                logger.error(cap_msg)
        else:
            job.file_deleted = True
            has_db_changes = True
            deleted_jobs += 1

    if has_db_changes and not dry_run:
        db.commit()

    duration_s = time.monotonic() - started
    logger.info(
        "Cleanup %ssummary: jobs_examined=%d, jobs_cleaned=%d, jobs_failed=%d, files_deleted=%d, files_failed=%d, zero_item_jobs=excluded_in_sql, duration=%.3fs.",
        "(dry-run) " if dry_run else "",
        jobs_examined,
        deleted_jobs,
        jobs_failed,
        deleted_files,
        failed_files,
        duration_s,
    )
    return deleted_jobs


def run_cleanup_with_lock(
    session_factory: sessionmaker[Session],
    *,
    now: Optional[datetime] = None,
    storage: Optional[StorageBackend] = None,
    dry_run: bool = False,
) -> Optional[int]:
    """
    Execute cleanup_expired_files guarded by a non-blocking process lock and, on PostgreSQL,
    a session-level advisory lock so multiple app instances do not collide.
    Returns deleted job count, or None if another worker holds the lock.
    """
    if not _local_cleanup_lock.acquire(blocking=False):
        logger.info("Cleanup skipped: local cleanup lock is already held.")
        return None

    advisory_acquired = False
    try:
        with session_factory() as db:
            bind = db.get_bind()
            is_postgres = bind is not None and bind.dialect.name == "postgresql"
            if is_postgres:
                advisory_acquired = bool(
                    db.scalar(
                        text("SELECT pg_try_advisory_lock(:lock_id)"),
                        {"lock_id": CLEANUP_ADVISORY_LOCK_ID},
                    )
                )
                if not advisory_acquired:
                    logger.info("Cleanup skipped: another instance holds the PostgreSQL advisory lock.")
                    return None
            try:
                return cleanup_expired_files(db, now=now, storage=storage, dry_run=dry_run)
            finally:
                if is_postgres and advisory_acquired:
                    try:
                        db.execute(
                            text("SELECT pg_advisory_unlock(:lock_id)"),
                            {"lock_id": CLEANUP_ADVISORY_LOCK_ID},
                        )
                    except Exception:
                        pass
    finally:
        _local_cleanup_lock.release()


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean up expired print job files.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report how many jobs would be cleaned up without deleting files or modifying the database.",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    get_settings.cache_clear()
    settings = Settings()
    engine = create_db_engine(settings.database_url)
    SessionFactory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        count = run_cleanup_with_lock(
            SessionFactory,
            storage=get_storage_backend(settings),
            dry_run=args.dry_run,
        )
    finally:
        engine.dispose()

    if count is None:
        print("Cleanup skipped because another worker holds the lock.")
    elif args.dry_run:
        print(f"Dry run: would clean up {count} job(s)")
    else:
        print(f"Cleaned up files for {count} job(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
