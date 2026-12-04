from datetime import datetime, timedelta, timezone
import logging
import threading
from typing import Optional

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine
from app.models.enums import ActorType, JobStatus
from app.models.job import PrintJob, PrintJobItem, PrintJobLog
from app.services.storage_service import StorageBackend, get_storage_backend

logger = logging.getLogger(__name__)

# Fixed advisory lock key for multi-instance PostgreSQL cleanup coordination
CLEANUP_ADVISORY_LOCK_ID = 73910421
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
) -> int:
    """
    Safely clean up stored print files using the configured StorageBackend:
    - Never delete files for ACCEPTED, PRINTING, or READY jobs, or non-expired PENDING jobs.
    - For PENDING jobs older than PENDING_JOB_EXPIRY_HOURS, mark EXPIRED first, then delete file.
    - For COMPLETED/CANCELLED/REJECTED jobs older than FILE_RETENTION_DAYS (or past expires_at),
      and EXPIRED jobs, delete file and set file_deleted=True.
    Idempotent. Returns the number of jobs whose files were cleaned up.
    """
    settings = get_settings()
    backend = storage or get_storage_backend(settings)
    current_time = now or datetime.now(timezone.utc)
    retention_cutoff = current_time - timedelta(days=settings.file_retention_days)
    pending_cutoff = current_time - timedelta(hours=settings.pending_job_expiry_hours)

    jobs = db.scalars(
        select(PrintJob).where(PrintJob.file_deleted.is_(False))
    ).all()

    deleted_jobs = 0
    deleted_files = 0
    for job in jobs:
        if job.status in ACTIVE_PROTECTED_STATUSES:
            continue

        items = db.scalars(
            select(PrintJobItem).where(PrintJobItem.print_job_id == job.id)
        ).all()
        if not items:
            continue

        if job.status == JobStatus.PENDING:
            if _to_utc(job.created_at) > pending_cutoff:
                continue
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

        for item in items:
            backend.delete(item.storage_path)
            if item.file_deleted_at is None:
                item.file_deleted_at = current_time
            deleted_files += 1
            logger.info(
                "Deleted file %s for job %s (status=%s)",
                item.stored_filename,
                job.job_code,
                job.status.value,
            )

        job.file_deleted = True
        deleted_jobs += 1

    if deleted_jobs > 0:
        db.commit()

    logger.info("Cleanup finished: deleted %d file(s) across %d job(s).", deleted_files, deleted_jobs)
    return deleted_jobs


def run_cleanup_with_lock(
    session_factory: sessionmaker[Session],
    *,
    now: Optional[datetime] = None,
    storage: Optional[StorageBackend] = None,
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
                return cleanup_expired_files(db, now=now, storage=storage)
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
        count = run_cleanup_with_lock(SessionFactory, storage=get_storage_backend(settings))
    finally:
        engine.dispose()

    if count is None:
        print("Cleanup skipped because another worker holds the lock.")
    else:
        print(f"Cleaned up files for {count} job(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
