from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine
from app.models.enums import ActorType, JobStatus
from app.models.job import PrintJob, PrintJobItem, PrintJobLog

logger = logging.getLogger(__name__)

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


def cleanup_expired_files(db: Session, *, now: Optional[datetime] = None) -> int:
    """
    Safely clean up stored print files:
    - Never delete files for ACCEPTED, PRINTING, or READY jobs, or non-expired PENDING jobs.
    - For PENDING jobs older than PENDING_JOB_EXPIRY_HOURS, mark EXPIRED first, then delete file.
    - For COMPLETED/CANCELLED/REJECTED jobs older than FILE_RETENTION_DAYS (or past expires_at),
      and EXPIRED jobs, delete file and set file_deleted=True.
    Idempotent.
    """
    settings = get_settings()
    current_time = now or datetime.now(timezone.utc)
    retention_cutoff = current_time - timedelta(days=settings.file_retention_days)
    pending_cutoff = current_time - timedelta(hours=settings.pending_job_expiry_hours)
    uploads_root = settings.uploads_dir.resolve()

    jobs = db.scalars(
        select(PrintJob).where(PrintJob.file_deleted.is_(False))
    ).all()

    deleted_jobs = 0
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
            file_path = Path(item.storage_path).resolve()
            if file_path.is_relative_to(uploads_root):
                file_path.unlink(missing_ok=True)
            if item.file_deleted_at is None:
                item.file_deleted_at = current_time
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
    return deleted_jobs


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
        with SessionFactory() as db:
            count = cleanup_expired_files(db)
    finally:
        engine.dispose()

    print(f"Cleaned up files for {count} job(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
