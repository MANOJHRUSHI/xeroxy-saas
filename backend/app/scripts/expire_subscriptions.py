from datetime import datetime, timezone
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.db.session import create_db_engine
from app.models.enums import SubscriptionStatus
from app.models.shop import Subscription
from app.services.subscription_service import evaluate_subscription_state

logger = logging.getLogger(__name__)


def expire_due_subscriptions(db: Session, *, now: datetime | None = None) -> int:
    """Transition due TRIAL / paid subscriptions past grace to EXPIRED. Idempotent to re-run."""
    current = now or datetime.now(timezone.utc)
    candidates = db.scalars(
        select(Subscription).where(
            Subscription.status.in_(
                [
                    SubscriptionStatus.TRIAL,
                    SubscriptionStatus.ACTIVE,
                    SubscriptionStatus.PAST_DUE,
                    SubscriptionStatus.GRACE,
                ]
            )
        )
    ).all()

    expired_count = 0
    for sub in candidates:
        before = sub.status
        eff_status, _, _, _, _ = evaluate_subscription_state(
            db, sub, now=current, commit_if_changed=False
        )
        if before != SubscriptionStatus.EXPIRED and eff_status == SubscriptionStatus.EXPIRED:
            expired_count += 1
            logger.info("Expired subscription id=%s shop_id=%s", sub.id, sub.shop_id)

    db.commit()
    return expired_count


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings()
    engine = create_db_engine(settings.database_url)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    try:
        with SessionLocal() as db:
            count = expire_due_subscriptions(db)
            logger.info("Expired %d subscription(s).", count)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
