from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session

from app.models.billing import Plan
from app.models.enums import JobStatus, PlanPeriod, SubscriptionStatus, UserRole

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _make_alembic_config(db_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["database_url"] = db_url
    return cfg


def test_alembic_upgrade_head_on_empty_db_and_seed_plans(tmp_path: Path) -> None:
    db_file = tmp_path / "upgrade_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _make_alembic_config(db_url)

    command.upgrade(cfg, "head")
    command.check(cfg)

    engine = create_engine(db_url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())

        expected_tables = {
            "users",
            "shops",
            "shop_staff",
            "shop_pricing",
            "qr_codes",
            "devices",
            "orders",
            "print_jobs",
            "print_job_items",
            "print_job_logs",
            "payments",
            "payment_events",
            "refunds",
            "audit_logs",
            "subscriptions",
            "subscription_payments",
            "plans",
            "subscription_events",
            "email_log",
        }
        assert expected_tables.issubset(tables)

        tenant_tables = {
            "shop_staff",
            "shop_pricing",
            "qr_codes",
            "devices",
            "orders",
            "print_jobs",
            "print_job_items",
            "payments",
            "refunds",
            "audit_logs",
            "subscriptions",
            "subscription_payments",
        }
        for table_name in tenant_tables:
            column_names = {col["name"] for col in inspector.get_columns(table_name)}
            assert "shop_id" in column_names, f"{table_name} must carry shop_id"

        assert {col["name"] for col in inspector.get_columns("plans")} == {
            "id",
            "code",
            "name",
            "price_inr",
            "price_paise",
            "period",
            "billing_period_days",
            "max_devices",
            "max_staff",
            "max_orders_per_month",
            "max_jobs_per_month",
            "features_json",
            "is_active",
        }
        assert {col["name"] for col in inspector.get_columns("subscription_events")} == {
            "id",
            "subscription_id",
            "event_type",
            "payload_json",
            "created_at",
        }
        assert {col["name"] for col in inspector.get_columns("email_log")} == {
            "id",
            "to_address",
            "template",
            "status",
            "error_message",
            "created_at",
        }

        with Session(engine) as session:
            active_plans = {
                plan.code: plan
                for plan in session.scalars(select(Plan).where(Plan.is_active.is_(True))).all()
            }

        assert set(active_plans.keys()) == {"BASIC", "STANDARD", "PRO"}
        assert active_plans["BASIC"].price_paise == 29900
        assert active_plans["BASIC"].max_devices == 1
        assert active_plans["BASIC"].max_jobs_per_month == 300
        assert active_plans["STANDARD"].price_paise == 59900
        assert active_plans["STANDARD"].max_devices == 2
        assert active_plans["STANDARD"].max_jobs_per_month == 1500
        assert active_plans["PRO"].price_paise == 99900
        assert active_plans["PRO"].max_devices == 5
        assert active_plans["PRO"].max_jobs_per_month is None

        assert {r.value for r in UserRole} == {"CUSTOMER", "SHOP_OWNER", "STAFF", "SUPER_ADMIN"}
        assert {s.value for s in SubscriptionStatus} == {
            "TRIAL",
            "ACTIVE",
            "GRACE",
            "PAST_DUE",
            "EXPIRED",
            "SUSPENDED",
            "CANCELLED",
        }
        assert {j.value for j in JobStatus} == {
            "PENDING",
            "ACCEPTED",
            "REJECTED",
            "PRINTING",
            "READY",
            "PAYMENT_PENDING",
            "PAID",
            "QUEUED",
            "PROCESSING",
            "SUBMITTED_TO_SPOOLER",
            "COMPLETED",
            "FAILED",
            "CANCELLED",
            "EXPIRED",
            "NEEDS_MANUAL_CHECK",
        }
    finally:
        engine.dispose()


def test_alembic_downgrade_base_works(tmp_path: Path) -> None:
    db_file = tmp_path / "downgrade_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _make_alembic_config(db_url)

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    engine = create_engine(db_url)
    try:
        inspector = inspect(engine)
        remaining_tables = set(inspector.get_table_names()) - {"alembic_version"}
        assert remaining_tables == set()
    finally:
        engine.dispose()

    # Re-upgrading after downgrade should also succeed cleanly
    command.upgrade(cfg, "head")
