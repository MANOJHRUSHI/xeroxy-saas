from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
from typing import Optional
import uuid
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.billing import Plan, SubscriptionEvent, SubscriptionPayment
from app.models.device import Device
from app.models.enums import JobStatus, SubscriptionPaymentStatus, SubscriptionStatus
from app.models.job import PrintJob
from app.models.shop import Shop, Subscription
from app.models.user import User
from app.schemas.subscriptions import (
    AdminPlanUpdateRequest,
    AdminShopResponse,
    AdminSubscriptionResponse,
    PublicPlanResponse,
    SubscriptionCheckoutResponse,
    SubscriptionConfirmResponse,
    SubscriptionDemoConfirmRequest,
    SubscriptionDetailResponse,
    SubscriptionVerifyRequest,
)
from app.services.audit_service import record_audit
from app.services.payment_provider import DemoProvider, get_payment_provider

NON_COUNTED_JOB_STATUSES = (
    JobStatus.REJECTED,
    JobStatus.CANCELLED,
    JobStatus.EXPIRED,
    JobStatus.PAYMENT_PENDING,
)


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _shop_month_bounds_utc(now: Optional[datetime] = None) -> tuple[datetime, datetime, str]:
    """Compute [month_start_utc, month_end_utc) for the current calendar month in SHOP_TIMEZONE."""
    tz_name = get_settings().shop_timezone
    tz = ZoneInfo(tz_name)
    ref_utc = _utc(now) if now is not None else datetime.now(timezone.utc)
    local_now = ref_utc.astimezone(tz)
    local_month_start = datetime(local_now.year, local_now.month, 1, 0, 0, 0, tzinfo=tz)
    if local_now.month == 12:
        next_month_start = datetime(local_now.year + 1, 1, 1, 0, 0, 0, tzinfo=tz)
    else:
        next_month_start = datetime(local_now.year, local_now.month + 1, 1, 0, 0, 0, tzinfo=tz)
    return (
        local_month_start.astimezone(timezone.utc),
        next_month_start.astimezone(timezone.utc),
        tz_name,
    )


def evaluate_subscription_state(
    db: Session,
    sub: Subscription,
    *,
    now: Optional[datetime] = None,
    commit_if_changed: bool = True,
) -> tuple[SubscriptionStatus, bool, int, int, Optional[str]]:
    """
    Lazily compute and persist subscription lifecycle transitions
    (TRIAL, ACTIVE, PAST_DUE, EXPIRED, SUSPENDED, CANCELLED) and scheduled downgrades.
    Returns (effective_status, in_grace, days_left, grace_days_left, warning).
    """
    current = _utc(now) if now is not None else datetime.now(timezone.utc)
    settings = get_settings()

    if sub.status == SubscriptionStatus.SUSPENDED:
        return (
            SubscriptionStatus.SUSPENDED,
            False,
            0,
            0,
            "Your shop subscription is suspended. Please contact support.",
        )

    if sub.status in (SubscriptionStatus.EXPIRED, SubscriptionStatus.CANCELLED):
        return (
            sub.status,
            False,
            0,
            0,
            "Your shop subscription or trial has expired. Please renew your plan.",
        )

    if sub.ends_at is None:
        return sub.status, False, 0, 0, None

    ends_at = _utc(sub.ends_at)
    if current < ends_at:
        days_left = max(1, math.ceil((ends_at - current).total_seconds() / 86400))
        warning = None
        if sub.cancel_at_period_end:
            warning = "Subscription is scheduled to cancel at period end."
        elif sub.next_plan_code:
            warning = f"Subscription will switch to {sub.next_plan_code} at period end."
        return sub.status, False, days_left, 0, warning

    # If a paid downgrade was scheduled via next_plan_code and period ended, activate it cleanly
    is_trial = sub.status == SubscriptionStatus.TRIAL or (
        sub.plan_code == "FREE_TRIAL" and sub.plan_name == "FREE_TRIAL"
    )
    if not is_trial and not sub.cancel_at_period_end and sub.next_plan_code:
        next_plan = db.scalar(select(Plan).where(Plan.code == sub.next_plan_code))
        if next_plan is not None:
            period_delta = timedelta(days=next_plan.billing_period_days)
            proposed_end = ends_at + period_delta
            if proposed_end <= current:
                # If evaluation runs late and old_ends_at + period would already be in the past,
                # start the downgraded period from now so a paid shop never falls into grace/EXPIRED.
                new_start = current
                new_end = current + period_delta
            else:
                new_start = ends_at
                new_end = proposed_end
            sub.plan_id = next_plan.id
            sub.plan_code = next_plan.code
            sub.plan_name = next_plan.code
            sub.next_plan_code = None
            sub.starts_at = new_start
            sub.ends_at = new_end
            sub.status = SubscriptionStatus.ACTIVE
            db.add(
                SubscriptionEvent(
                    subscription_id=sub.id,
                    event_type="SCHEDULED_DOWNGRADE_ACTIVATED",
                    payload_json={
                        "plan_code": next_plan.code,
                        "starts_at": new_start.isoformat(),
                        "ends_at": new_end.isoformat(),
                    },
                )
            )
            ends_at = _utc(new_end)
            if current < ends_at:
                days_left = max(1, math.ceil((ends_at - current).total_seconds() / 86400))
                if commit_if_changed:
                    db.commit()
                return SubscriptionStatus.ACTIVE, False, days_left, 0, None

    # Period ended: trials and cancel_at_period_end expire immediately without grace
    if is_trial or sub.cancel_at_period_end:
        event_name = "TRIAL_EXPIRED" if is_trial else "SUBSCRIPTION_EXPIRED"
        sub.status = SubscriptionStatus.EXPIRED
        sub.next_plan_code = None
        db.add(
            SubscriptionEvent(
                subscription_id=sub.id,
                event_type=event_name,
                payload_json={"ends_at": ends_at.isoformat()},
            )
        )
        if commit_if_changed:
            db.commit()
        return (
            SubscriptionStatus.EXPIRED,
            False,
            0,
            0,
            "Your shop subscription or trial has expired. Please renew your plan.",
        )

    # Paid period ended without cancel_at_period_end -> GRACE_DAYS window
    grace_ends_at = ends_at + timedelta(days=settings.grace_days)
    if settings.grace_days > 0 and current < grace_ends_at:
        grace_left = max(1, math.ceil((grace_ends_at - current).total_seconds() / 86400))
        changed = False
        if sub.status != SubscriptionStatus.PAST_DUE:
            sub.status = SubscriptionStatus.PAST_DUE
            db.add(
                SubscriptionEvent(
                    subscription_id=sub.id,
                    event_type="ENTERED_GRACE",
                    payload_json={
                        "ends_at": ends_at.isoformat(),
                        "grace_ends_at": grace_ends_at.isoformat(),
                    },
                )
            )
            changed = True
        if changed and commit_if_changed:
            db.commit()
        return (
            SubscriptionStatus.PAST_DUE,
            True,
            0,
            grace_left,
            f"Subscription period ended; in {settings.grace_days}-day grace period "
            f"({grace_left} day(s) remaining). Please renew to avoid service interruption.",
        )

    # Grace exhausted -> EXPIRED
    sub.status = SubscriptionStatus.EXPIRED
    db.add(
        SubscriptionEvent(
            subscription_id=sub.id,
            event_type="SUBSCRIPTION_EXPIRED",
            payload_json={"ends_at": ends_at.isoformat(), "grace_ended": True},
        )
    )
    if commit_if_changed:
        db.commit()
    return (
        SubscriptionStatus.EXPIRED,
        False,
        0,
        0,
        "Your shop subscription has expired. Please renew your plan.",
    )


def get_plan_limits_for_subscription(
    db: Session,
    sub: Optional[Subscription],
) -> tuple[Optional[Plan], int, Optional[int]]:
    """Resolve active Plan row and limits (max_devices, max_jobs_per_month) dynamically from DB/config."""
    settings = get_settings()
    plan: Optional[Plan] = None
    if sub is not None:
        if sub.plan_id is not None:
            plan = db.scalar(select(Plan).where(Plan.id == sub.plan_id))
        if plan is None and sub.plan_code:
            plan = db.scalar(select(Plan).where(Plan.code == sub.plan_code))
        if plan is None and sub.plan_name:
            plan = db.scalar(select(Plan).where(Plan.code == sub.plan_name))

    if plan is not None and plan.code != "FREE_TRIAL":
        return plan, plan.max_devices, plan.max_jobs_per_month

    return plan, settings.trial_max_devices, settings.trial_max_jobs_per_month


def get_shop_usage(
    db: Session,
    shop_id: uuid.UUID,
    *,
    now: Optional[datetime] = None,
    exclude_device_id: Optional[uuid.UUID] = None,
) -> tuple[int, int]:
    """
    Return (active_devices_count, billable_jobs_in_shop_month).
    Counts only jobs created in the current calendar month in SHOP_TIMEZONE,
    and excludes REJECTED, CANCELLED, EXPIRED, and unpaid PAYMENT_PENDING jobs so
    failed/aborted/unpaid jobs do not consume the shop's monthly plan quota.
    """
    device_conditions = [
        Device.shop_id == shop_id,
        Device.is_active.is_(True),
        Device.revoked_at.is_(None),
    ]
    if exclude_device_id is not None:
        device_conditions.append(Device.id != exclude_device_id)
    devices_used = (
        db.scalar(select(func.count(Device.id)).where(*device_conditions)) or 0
    )
    month_start_utc, month_end_utc, _ = _shop_month_bounds_utc(now)
    # Count only jobs that are NOT REJECTED, CANCELLED, EXPIRED, PAYMENT_PENDING,
    # and exclude unaccepted anonymous public QR PENDING jobs so unauthenticated spam
    # cannot exhaust a shop's monthly plan quota before counter payment/acceptance.
    jobs_this_month = (
        db.scalar(
            select(func.count(PrintJob.id)).where(
                PrintJob.shop_id == shop_id,
                PrintJob.created_at >= month_start_utc,
                PrintJob.created_at < month_end_utc,
                PrintJob.status.notin_(NON_COUNTED_JOB_STATUSES),
                or_(
                    PrintJob.status != JobStatus.PENDING,
                    PrintJob.customer_id.is_not(None),
                ),
            )
        )
        or 0
    )
    return int(devices_used), int(jobs_this_month)


def enforce_device_limit(
    db: Session,
    shop_id: uuid.UUID,
    *,
    exclude_device_id: Optional[uuid.UUID] = None,
) -> None:
    # Lock the Shop row (FOR UPDATE in PostgreSQL) while counting devices and inserting;
    # note SQLite ignores FOR UPDATE locks at runtime, so race serialization is enforced in Postgres.
    shop = db.scalar(select(Shop).where(Shop.id == shop_id).with_for_update())
    if not shop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found.")

    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop_id))
    _, max_devices, _ = get_plan_limits_for_subscription(db, sub)
    devices_used, _ = get_shop_usage(db, shop_id, exclude_device_id=exclude_device_id)
    if devices_used >= max_devices:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Device limit reached for your current plan ({max_devices} device(s)). "
            "Upgrade your plan or revoke an existing device.",
        )


def enforce_monthly_job_limit(db: Session, shop_id: uuid.UUID) -> None:
    # Lock the Shop row (FOR UPDATE in PostgreSQL) while counting monthly jobs and inserting;
    # note SQLite ignores FOR UPDATE locks at runtime, so race serialization is enforced in Postgres.
    shop = db.scalar(select(Shop).where(Shop.id == shop_id).with_for_update())
    if not shop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found.")

    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop_id))
    _, _, max_jobs = get_plan_limits_for_subscription(db, sub)
    if max_jobs is None:
        return
    _, jobs_this_month = get_shop_usage(db, shop_id)
    if jobs_this_month >= max_jobs:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Monthly print job limit reached for this shop's plan "
            f"({max_jobs} jobs/month in {get_settings().shop_timezone}).",
        )


def list_active_plans(db: Session) -> list[PublicPlanResponse]:
    plans = db.scalars(
        select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.price_paise.asc())
    ).all()
    return [PublicPlanResponse.model_validate(plan) for plan in plans]


def get_owner_subscription_detail(db: Session, shop: Shop) -> SubscriptionDetailResponse:
    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found.")

    eff_status, in_grace, days_left, grace_days_left, warning = evaluate_subscription_state(db, sub)
    plan, max_devices, max_jobs = get_plan_limits_for_subscription(db, sub)
    devices_used, jobs_this_month = get_shop_usage(db, shop.id)
    devices_over_limit = devices_used > max_devices
    if devices_over_limit:
        over_limit_msg = (
            f"Active devices ({devices_used}) exceed your plan limit ({max_devices}). "
            "New device pairings are blocked until you revoke extra devices or upgrade."
        )
        warning = f"{warning} {over_limit_msg}" if warning else over_limit_msg

    return SubscriptionDetailResponse(
        id=sub.id,
        shop_id=sub.shop_id,
        plan_code=sub.plan_code,
        next_plan_code=sub.next_plan_code,
        plan_name=sub.plan_name,
        plan=PublicPlanResponse.model_validate(plan) if plan else None,
        status=eff_status,
        starts_at=sub.starts_at,
        ends_at=sub.ends_at,
        cancel_at_period_end=sub.cancel_at_period_end,
        days_left=days_left,
        in_grace=in_grace,
        grace_days_left=grace_days_left,
        warning=warning,
        devices_used=devices_used,
        max_devices=max_devices,
        devices_over_limit=devices_over_limit,
        jobs_used_this_month=jobs_this_month,
        max_jobs_per_month=max_jobs,
        usage_period=get_settings().shop_timezone,
    )


def _ensure_not_suspended(shop: Shop, sub: Optional[Subscription] = None) -> None:
    if shop.suspended_reason is not None or (
        sub is not None and sub.status == SubscriptionStatus.SUSPENDED
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your shop is suspended, contact support.",
        )


def checkout_subscription(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    plan_code: str,
    ip_address: Optional[str] = None,
) -> SubscriptionCheckoutResponse:
    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
    _ensure_not_suspended(shop, sub)

    normalized_code = plan_code.strip().upper()
    plan = db.scalar(
        select(Plan).where(Plan.code == normalized_code, Plan.is_active.is_(True))
    )
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found or inactive.")

    provider_name = get_settings().payments_provider
    existing = db.scalar(
        select(SubscriptionPayment).where(
            SubscriptionPayment.shop_id == shop.id,
            SubscriptionPayment.plan_id == plan.id,
            SubscriptionPayment.provider == provider_name,
            SubscriptionPayment.status == SubscriptionPaymentStatus.CREATED,
        )
    )
    if existing:
        if (
            existing.amount_paise == plan.price_paise
            and existing.billing_period_days == plan.billing_period_days
        ):
            return SubscriptionCheckoutResponse(
                payment_id=existing.id,
                shop_id=shop.id,
                plan_code=plan.code,
                plan_name=plan.name,
                amount_paise=existing.amount_paise,
                currency=existing.currency,
                provider=existing.provider,
                provider_order_id=existing.provider_order_id,
                status=existing.status,
                billing_period_days=existing.billing_period_days,
            )
        # Plan price or period changed since unpaid checkout was created: cancel old order and create a new one
        existing.status = SubscriptionPaymentStatus.CANCELLED
        db.flush()

    provider = get_payment_provider()
    provider_order = provider.create_order(
        amount_paise=plan.price_paise,
        currency="INR",
        receipt=f"SUB-{shop.shop_code}-{plan.code}",
    )

    sub_payment = SubscriptionPayment(
        shop_id=shop.id,
        plan_id=plan.id,
        plan_code=plan.code,
        amount_paise=plan.price_paise,
        currency="INR",
        provider=provider_order.provider,
        provider_order_id=provider_order.provider_order_id,
        status=SubscriptionPaymentStatus.CREATED,
        billing_period_days=plan.billing_period_days,
    )
    db.add(sub_payment)
    db.flush()

    record_audit(
        db,
        action="SUBSCRIPTION_CHECKOUT_CREATED",
        resource_type="subscription_payment",
        resource_id=str(sub_payment.id),
        user_id=owner.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={
            "plan_code": plan.code,
            "amount_paise": plan.price_paise,
            "provider": provider_order.provider,
        },
    )
    db.commit()
    db.refresh(sub_payment)

    return SubscriptionCheckoutResponse(
        payment_id=sub_payment.id,
        shop_id=shop.id,
        plan_code=plan.code,
        plan_name=plan.name,
        amount_paise=sub_payment.amount_paise,
        currency=sub_payment.currency,
        provider=sub_payment.provider,
        provider_order_id=sub_payment.provider_order_id,
        status=sub_payment.status,
        billing_period_days=sub_payment.billing_period_days,
    )


def _find_locked_shop_subscription_payment(
    db: Session,
    *,
    shop: Shop,
    payment_id: Optional[uuid.UUID],
    provider_order_id: Optional[str],
) -> tuple[SubscriptionPayment, Subscription, Plan]:
    if payment_id is None and provider_order_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide payment_id or provider_order_id.",
        )

    stmt = select(SubscriptionPayment).where(SubscriptionPayment.shop_id == shop.id)
    if payment_id is not None:
        stmt = stmt.where(SubscriptionPayment.id == payment_id)
    if provider_order_id is not None:
        stmt = stmt.where(SubscriptionPayment.provider_order_id == provider_order_id)

    sub_payment = db.scalar(stmt.with_for_update())
    if not sub_payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription payment not found.",
        )

    sub = db.scalar(
        select(Subscription).where(Subscription.shop_id == shop.id).with_for_update()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found.")

    plan = db.scalar(select(Plan).where(Plan.id == sub_payment.plan_id))
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    return sub_payment, sub, plan


def _activate_or_extend_subscription(
    db: Session,
    *,
    sub_payment: SubscriptionPayment,
    sub: Subscription,
    plan: Plan,
    provider_payment_id: str,
    owner: User,
    ip_address: Optional[str],
    audit_action: str,
) -> SubscriptionConfirmResponse:
    now = datetime.now(timezone.utc)

    # Idempotent guard after row locking: never double-extend
    if sub_payment.status == SubscriptionPaymentStatus.PAID:
        days_left = (
            max(0, math.ceil((_utc(sub.ends_at) - now).total_seconds() / 86400))
            if sub.ends_at and _utc(sub.ends_at) > now
            else 0
        )
        return SubscriptionConfirmResponse(
            payment_id=sub_payment.id,
            payment_status=sub_payment.status,
            plan_code=sub.plan_code,
            next_plan_code=sub.next_plan_code,
            subscription_status=sub.status,
            starts_at=sub.starts_at,
            ends_at=sub.ends_at,
            days_left=days_left,
        )

    if sub_payment.status != SubscriptionPaymentStatus.CREATED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Subscription payment cannot be confirmed in state {sub_payment.status.value}.",
        )

    sub_payment.status = SubscriptionPaymentStatus.PAID
    sub_payment.provider_payment_id = sub_payment.provider_payment_id or provider_payment_id
    sub_payment.verified_at = now

    # Admin-suspended shops NEVER become ACTIVE through payment; mark payment PAID with needs_refund=True and keep SUSPENDED.
    if sub.status == SubscriptionStatus.SUSPENDED:
        sub_payment.needs_refund = True
        db.add(
            SubscriptionEvent(
                subscription_id=sub.id,
                event_type="PAYMENT_RECEIVED_WHILE_SUSPENDED",
                payload_json={
                    "payment_id": str(sub_payment.id),
                    "plan_code": plan.code,
                    "amount_paise": sub_payment.amount_paise,
                    "needs_refund": True,
                },
            )
        )
        record_audit(
            db,
            action=audit_action,
            resource_type="subscription_payment",
            resource_id=str(sub_payment.id),
            user_id=owner.id,
            shop_id=sub.shop_id,
            ip_address=ip_address,
            metadata={"status": "PAID_WHILE_SUSPENDED", "needs_refund": True, "plan_code": plan.code},
        )
        db.commit()
        db.refresh(sub_payment)
        db.refresh(sub)
        return SubscriptionConfirmResponse(
            payment_id=sub_payment.id,
            payment_status=sub_payment.status,
            plan_code=sub.plan_code,
            next_plan_code=sub.next_plan_code,
            subscription_status=sub.status,
            starts_at=sub.starts_at,
            ends_at=sub.ends_at,
            days_left=0,
        )

    period_delta = timedelta(days=plan.billing_period_days)
    current_ends_at = _utc(sub.ends_at) if sub.ends_at is not None else None
    is_paid_active = (
        sub.plan_code != "FREE_TRIAL"
        and sub.status in (SubscriptionStatus.ACTIVE, SubscriptionStatus.PAST_DUE)
        and current_ends_at is not None
        and current_ends_at > now
    )

    if is_paid_active and current_ends_at is not None:
        current_plan = (
            db.scalar(select(Plan).where(Plan.id == sub.plan_id))
            if sub.plan_id is not None
            else db.scalar(select(Plan).where(Plan.code == sub.plan_code))
        )
        if sub.plan_code == plan.code:
            # Early renewal on same plan extends from existing ends_at and preserves pending downgrade
            sub.ends_at = current_ends_at + period_delta
        elif current_plan is not None and plan.price_paise < current_plan.price_paise:
            # Downgrade rule: keep the current higher plan until ends_at and schedule new plan via next_plan_code
            sub.next_plan_code = plan.code
        else:
            # Mid-period upgrade rule: new plan starts now and remaining unexpired time from
            # the old paid period is added on top of the new period.
            remaining = current_ends_at - now
            sub.plan_id = plan.id
            sub.plan_code = plan.code
            sub.plan_name = plan.code
            sub.next_plan_code = None
            sub.starts_at = now
            sub.ends_at = now + period_delta + remaining
    else:
        # Starting fresh from TRIAL, EXPIRED, CANCELLED, or past ends_at
        sub.plan_id = plan.id
        sub.plan_code = plan.code
        sub.plan_name = plan.code
        sub.next_plan_code = None
        sub.starts_at = now
        sub.ends_at = now + period_delta

    sub.status = SubscriptionStatus.ACTIVE
    sub.cancel_at_period_end = False

    db.add(
        SubscriptionEvent(
            subscription_id=sub.id,
            event_type="SUBSCRIPTION_PAID_ACTIVATED",
            payload_json={
                "payment_id": str(sub_payment.id),
                "plan_code": sub.plan_code,
                "next_plan_code": sub.next_plan_code,
                "amount_paise": sub_payment.amount_paise,
                "ends_at": _utc(sub.ends_at).isoformat() if sub.ends_at else None,
            },
        )
    )
    record_audit(
        db,
        action=audit_action,
        resource_type="subscription",
        resource_id=str(sub.id),
        user_id=owner.id,
        shop_id=sub.shop_id,
        ip_address=ip_address,
        metadata={
            "payment_id": str(sub_payment.id),
            "plan_code": sub.plan_code,
            "next_plan_code": sub.next_plan_code,
            "ends_at": _utc(sub.ends_at).isoformat() if sub.ends_at else None,
        },
    )
    db.commit()
    db.refresh(sub_payment)
    db.refresh(sub)

    days_left = (
        max(1, math.ceil((_utc(sub.ends_at) - now).total_seconds() / 86400))
        if sub.ends_at and _utc(sub.ends_at) > now
        else 0
    )
    return SubscriptionConfirmResponse(
        payment_id=sub_payment.id,
        payment_status=sub_payment.status,
        plan_code=sub.plan_code,
        next_plan_code=sub.next_plan_code,
        subscription_status=sub.status,
        starts_at=sub.starts_at,
        ends_at=sub.ends_at,
        days_left=days_left,
    )


def confirm_demo_subscription_payment(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    payload: SubscriptionDemoConfirmRequest,
    ip_address: Optional[str] = None,
) -> SubscriptionConfirmResponse:
    if get_settings().payments_provider != "demo":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")

    pre_sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
    _ensure_not_suspended(shop, pre_sub)

    sub_payment, sub, plan = _find_locked_shop_subscription_payment(
        db,
        shop=shop,
        payment_id=payload.payment_id,
        provider_order_id=payload.provider_order_id,
    )
    _ensure_not_suspended(shop, sub)
    if sub_payment.provider != "demo":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Subscription payment is not a demo payment.",
        )

    verification = DemoProvider().verify_payment(
        provider_order_id=sub_payment.provider_order_id or ""
    )
    return _activate_or_extend_subscription(
        db,
        sub_payment=sub_payment,
        sub=sub,
        plan=plan,
        provider_payment_id=verification.provider_payment_id,
        owner=owner,
        ip_address=ip_address,
        audit_action="SUBSCRIPTION_DEMO_CONFIRMED",
    )


def verify_subscription_payment(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    payload: SubscriptionVerifyRequest,
    ip_address: Optional[str] = None,
) -> SubscriptionConfirmResponse:
    pre_sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
    _ensure_not_suspended(shop, pre_sub)

    sub_payment, sub, plan = _find_locked_shop_subscription_payment(
        db,
        shop=shop,
        payment_id=payload.payment_id,
        provider_order_id=payload.provider_order_id,
    )
    _ensure_not_suspended(shop, sub)

    active_provider = get_settings().payments_provider
    if sub_payment.provider != active_provider:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Payment provider mismatch: payment was created with '{sub_payment.provider}', "
            f"but active provider is '{active_provider}'.",
        )

    if sub_payment.status == SubscriptionPaymentStatus.PAID:
        return _activate_or_extend_subscription(
            db,
            sub_payment=sub_payment,
            sub=sub,
            plan=plan,
            provider_payment_id=sub_payment.provider_payment_id or "",
            owner=owner,
            ip_address=ip_address,
            audit_action="SUBSCRIPTION_VERIFIED",
        )

    provider_impl = get_payment_provider()
    try:
        verification = provider_impl.verify_payment(
            provider_order_id=sub_payment.provider_order_id or "",
            provider_payment_id=payload.provider_payment_id,
            signature=payload.signature,
        )
    except NotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc

    return _activate_or_extend_subscription(
        db,
        sub_payment=sub_payment,
        sub=sub,
        plan=plan,
        provider_payment_id=verification.provider_payment_id,
        owner=owner,
        ip_address=ip_address,
        audit_action="SUBSCRIPTION_VERIFIED",
    )


def cancel_subscription(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    ip_address: Optional[str] = None,
) -> SubscriptionDetailResponse:
    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id).with_for_update())
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found.")

    eff_status, _, _, _, _ = evaluate_subscription_state(db, sub, commit_if_changed=False)
    if eff_status in (
        SubscriptionStatus.EXPIRED,
        SubscriptionStatus.CANCELLED,
        SubscriptionStatus.SUSPENDED,
    ):
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Subscription cannot be cancelled in state {eff_status.value}.",
        )

    if not sub.cancel_at_period_end:
        sub.cancel_at_period_end = True
        db.add(
            SubscriptionEvent(
                subscription_id=sub.id,
                event_type="CANCEL_AT_PERIOD_END",
                payload_json={"ends_at": sub.ends_at.isoformat() if sub.ends_at else None},
            )
        )
        record_audit(
            db,
            action="SUBSCRIPTION_CANCEL_AT_PERIOD_END",
            resource_type="subscription",
            resource_id=str(sub.id),
            user_id=owner.id,
            shop_id=shop.id,
            ip_address=ip_address,
        )
    db.commit()
    return get_owner_subscription_detail(db, shop)


def cancel_scheduled_downgrade(
    db: Session,
    *,
    owner: User,
    shop: Shop,
    ip_address: Optional[str] = None,
) -> SubscriptionDetailResponse:
    sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id).with_for_update())
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found.")

    if not sub.next_plan_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No scheduled downgrade to cancel.",
        )

    cancelled_plan = sub.next_plan_code
    sub.next_plan_code = None
    db.add(
        SubscriptionEvent(
            subscription_id=sub.id,
            event_type="SCHEDULED_DOWNGRADE_CANCELLED",
            payload_json={"cancelled_next_plan_code": cancelled_plan},
        )
    )
    record_audit(
        db,
        action="SUBSCRIPTION_DOWNGRADE_CANCELLED",
        resource_type="subscription",
        resource_id=str(sub.id),
        user_id=owner.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"cancelled_next_plan_code": cancelled_plan},
    )
    db.commit()
    return get_owner_subscription_detail(db, shop)


def _to_admin_shop_response(
    db: Session,
    shop: Shop,
    sub: Optional[Subscription],
    *,
    message: Optional[str] = None,
) -> AdminShopResponse:
    if sub:
        eff_status, _, _, _, _ = evaluate_subscription_state(db, sub, commit_if_changed=False)
        plan_code = sub.plan_code
        ends_at = sub.ends_at
    else:
        eff_status = SubscriptionStatus.EXPIRED
        plan_code = "NONE"
        ends_at = None
    devices_used, _ = get_shop_usage(db, shop.id)
    return AdminShopResponse(
        id=shop.id,
        shop_code=shop.shop_code,
        name=shop.name,
        email=shop.email,
        mobile=shop.mobile,
        is_active=shop.is_active,
        suspended_reason=shop.suspended_reason,
        message=message,
        owner_id=shop.owner_id,
        device_count=devices_used,
        plan_code=plan_code,
        subscription_status=eff_status,
        subscription_ends_at=ends_at,
        created_at=shop.created_at,
    )


def admin_list_shops(
    db: Session,
    *,
    status_filter: Optional[SubscriptionStatus] = None,
) -> list[AdminShopResponse]:
    shops = db.scalars(select(Shop).order_by(Shop.created_at.desc())).all()
    results: list[AdminShopResponse] = []
    for shop in shops:
        sub = db.scalar(select(Subscription).where(Subscription.shop_id == shop.id))
        in_grace = False
        if sub is not None:
            eff_status, in_grace, _, _, _ = evaluate_subscription_state(
                db, sub, commit_if_changed=False
            )
        else:
            eff_status = SubscriptionStatus.EXPIRED

        if status_filter is not None:
            if status_filter == SubscriptionStatus.GRACE:
                if eff_status != SubscriptionStatus.GRACE and not (
                    eff_status == SubscriptionStatus.PAST_DUE and in_grace
                ):
                    continue
            elif eff_status != status_filter:
                continue

        results.append(_to_admin_shop_response(db, shop, sub))
    db.commit()
    return results


def admin_list_subscriptions(db: Session) -> list[AdminSubscriptionResponse]:
    rows = db.execute(
        select(Subscription, Shop)
        .join(Shop, Subscription.shop_id == Shop.id)
        .order_by(Subscription.created_at.desc())
    ).all()
    refund_shop_ids = set(
        db.scalars(
            select(SubscriptionPayment.shop_id).where(SubscriptionPayment.needs_refund.is_(True))
        ).all()
    )
    results: list[AdminSubscriptionResponse] = []
    for sub, shop in rows:
        eff_status, in_grace, days_left, _, _ = evaluate_subscription_state(
            db, sub, commit_if_changed=False
        )
        results.append(
            AdminSubscriptionResponse(
                id=sub.id,
                shop_id=shop.id,
                shop_code=shop.shop_code,
                shop_name=shop.name,
                plan_code=sub.plan_code,
                next_plan_code=sub.next_plan_code,
                status=eff_status,
                starts_at=sub.starts_at,
                ends_at=sub.ends_at,
                cancel_at_period_end=sub.cancel_at_period_end,
                days_left=days_left,
                in_grace=in_grace,
                needs_refund=(shop.id in refund_shop_ids),
            )
        )
    db.commit()
    return results


def admin_suspend_shop(
    db: Session,
    *,
    admin: User,
    shop_id: uuid.UUID,
    reason: str,
    ip_address: Optional[str] = None,
) -> AdminShopResponse:
    shop = db.scalar(select(Shop).where(Shop.id == shop_id).with_for_update())
    if not shop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found.")

    sub = db.scalar(
        select(Subscription).where(Subscription.shop_id == shop_id).with_for_update()
    )
    cleaned_reason = reason.strip()
    if shop.suspended_reason is None and (
        sub is None or sub.status != SubscriptionStatus.SUSPENDED
    ):
        shop.previous_is_active = shop.is_active
    shop.suspended_reason = cleaned_reason
    shop.is_active = False
    if sub:
        sub.status = SubscriptionStatus.SUSPENDED
        db.add(
            SubscriptionEvent(
                subscription_id=sub.id,
                event_type="ADMIN_SHOP_SUSPENDED",
                payload_json={"reason": cleaned_reason, "admin_id": str(admin.id)},
            )
        )

    record_audit(
        db,
        action="ADMIN_SHOP_SUSPEND",
        resource_type="shop",
        resource_id=str(shop.id),
        user_id=admin.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"reason": cleaned_reason, "previous_is_active": shop.previous_is_active},
    )
    db.commit()
    db.refresh(shop)
    if sub:
        db.refresh(sub)
    return _to_admin_shop_response(db, shop, sub, message="Shop suspended.")


def admin_unsuspend_shop(
    db: Session,
    *,
    admin: User,
    shop_id: uuid.UUID,
    reason: str,
    ip_address: Optional[str] = None,
) -> AdminShopResponse:
    shop = db.scalar(select(Shop).where(Shop.id == shop_id).with_for_update())
    if not shop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found.")

    sub = db.scalar(
        select(Subscription).where(Subscription.shop_id == shop_id).with_for_update()
    )
    cleaned_reason = reason.strip()
    restored_active = shop.previous_is_active if shop.previous_is_active is not None else True
    shop.is_active = restored_active
    shop.previous_is_active = None
    shop.suspended_reason = None
    if sub and sub.status == SubscriptionStatus.SUSPENDED:
        sub.status = (
            SubscriptionStatus.TRIAL
            if sub.plan_code == "FREE_TRIAL"
            else SubscriptionStatus.ACTIVE
        )
        evaluate_subscription_state(db, sub, commit_if_changed=False)
        db.add(
            SubscriptionEvent(
                subscription_id=sub.id,
                event_type="ADMIN_SHOP_UNSUSPENDED",
                payload_json={
                    "reason": cleaned_reason,
                    "restored_is_active": restored_active,
                    "admin_id": str(admin.id),
                },
            )
        )

    record_audit(
        db,
        action="ADMIN_SHOP_UNSUSPEND",
        resource_type="shop",
        resource_id=str(shop.id),
        user_id=admin.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"reason": cleaned_reason, "restored_is_active": restored_active},
    )
    db.commit()
    db.refresh(shop)
    if sub:
        db.refresh(sub)
    msg = (
        "Shop unsuspended and active."
        if restored_active
        else "Shop unsuspended, but remains inactive because it was deactivated prior to suspension."
    )
    return _to_admin_shop_response(db, shop, sub, message=msg)


def admin_extend_subscription(
    db: Session,
    *,
    admin: User,
    shop_id: uuid.UUID,
    days: int,
    reason: str,
    ip_address: Optional[str] = None,
) -> AdminSubscriptionResponse:
    shop = db.scalar(select(Shop).where(Shop.id == shop_id))
    if not shop:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop not found.")

    sub = db.scalar(
        select(Subscription).where(Subscription.shop_id == shop_id).with_for_update()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subscription not found.")

    if sub.status == SubscriptionStatus.SUSPENDED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Suspended subscriptions cannot be extended; unsuspend the shop first.",
        )

    now = datetime.now(timezone.utc)
    base_end = _utc(sub.ends_at) if sub.ends_at and _utc(sub.ends_at) > now else now
    new_end = base_end + timedelta(days=days)
    sub.ends_at = new_end
    sub.cancel_at_period_end = False

    if sub.status == SubscriptionStatus.CANCELLED:
        sub.status = SubscriptionStatus.ACTIVE
    elif sub.status in (SubscriptionStatus.EXPIRED, SubscriptionStatus.PAST_DUE):
        sub.status = (
            SubscriptionStatus.TRIAL
            if sub.plan_code == "FREE_TRIAL"
            else SubscriptionStatus.ACTIVE
        )

    cleaned_reason = reason.strip()
    db.add(
        SubscriptionEvent(
            subscription_id=sub.id,
            event_type="ADMIN_EXTENDED",
            payload_json={
                "days": days,
                "reason": cleaned_reason,
                "new_ends_at": new_end.isoformat(),
                "admin_id": str(admin.id),
            },
        )
    )
    record_audit(
        db,
        action="ADMIN_SUBSCRIPTION_EXTEND",
        resource_type="subscription",
        resource_id=str(sub.id),
        user_id=admin.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"days": days, "reason": cleaned_reason, "new_ends_at": new_end.isoformat()},
    )
    db.commit()
    db.refresh(sub)

    days_left = max(1, math.ceil((new_end - now).total_seconds() / 86400))
    return AdminSubscriptionResponse(
        id=sub.id,
        shop_id=shop.id,
        shop_code=shop.shop_code,
        shop_name=shop.name,
        plan_code=sub.plan_code,
        next_plan_code=sub.next_plan_code,
        status=sub.status,
        starts_at=sub.starts_at,
        ends_at=sub.ends_at,
        cancel_at_period_end=sub.cancel_at_period_end,
        days_left=days_left,
        in_grace=False,
    )


def admin_update_plan(
    db: Session,
    *,
    admin: User,
    code: str,
    payload: AdminPlanUpdateRequest,
    ip_address: Optional[str] = None,
) -> PublicPlanResponse:
    normalized = code.strip().upper()
    plan = db.scalar(select(Plan).where(Plan.code == normalized).with_for_update())
    if not plan:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is not None:
        plan.name = changes["name"].strip()
    if "price_paise" in changes and changes["price_paise"] is not None:
        plan.price_paise = changes["price_paise"]
        plan.price_inr = (Decimal(changes["price_paise"]) / Decimal("100")).quantize(Decimal("0.01"))
    if "billing_period_days" in changes and changes["billing_period_days"] is not None:
        plan.billing_period_days = changes["billing_period_days"]
    if "max_devices" in changes and changes["max_devices"] is not None:
        plan.max_devices = changes["max_devices"]
    if "max_jobs_per_month" in changes:
        plan.max_jobs_per_month = changes["max_jobs_per_month"]
        plan.max_orders_per_month = changes["max_jobs_per_month"]
    if "is_active" in changes and changes["is_active"] is not None:
        plan.is_active = changes["is_active"]

    record_audit(
        db,
        action="ADMIN_PLAN_UPDATE",
        resource_type="plan",
        resource_id=str(plan.id),
        user_id=admin.id,
        ip_address=ip_address,
        metadata={"code": plan.code, "changes": changes},
    )
    db.commit()
    db.refresh(plan)
    return PublicPlanResponse.model_validate(plan)
