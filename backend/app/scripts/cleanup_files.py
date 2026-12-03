from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.db.session import create_db_engine
from app.models.enums import JobStatus
from app.models.job import PrintJob, PrintJobItem

logger = logging.getLogger(__name__)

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
    """Delete files for old terminal jobs or expired items; mark jobs file_deleted=True. Idempotent."""
    settings = get_settings()
    current_time = now or datetime.now(timezone.utc)
    retention_cutoff = current_time - timedelta(days=settings.file_retention_days)
    uploads_root = settings.uploads_dir.resolve()

    jobs = db.scalars(
        select(PrintJob).where(PrintJob.file_deleted.is_(False))
    ).all()

    deleted_jobs = 0
    for job in jobs:
        items = db.scalars(
            select(PrintJobItem).where(PrintJobItem.print_job_id == job.id)
        ).all()
        if not items:
            continue

        is_old_terminal = (
            job.status in TERMINAL_CLEANUP_STATUSES
            and _to_utc(job.updated_at) <= retention_cutoff
        )
        has_expired_item = any(_to_utc(item.expires_at) <= current_time for item in items)

        if not (is_old_terminal or has_expired_item):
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
