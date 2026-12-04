from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import logging
import secrets
from typing import Optional
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.enums import (
    ActorType,
    JobStatus,
    OrderStatus,
    PaymentMode,
    PaymentStatus,
    RefundStatus,
    UserRole,
)
from app.models.job import Order, PrintJob, PrintJobItem, PrintJobLog
from app.models.payment import Payment, PaymentEvent, Refund
from app.models.shop import Shop
from app.models.user import User
from app.schemas.payments import (
    DemoPaymentConfirmRequest,
    DemoPaymentFailRequest,
    OwnerPaymentResponse,
    PayJobResponse,
    PaymentVerifyRequest,
    RefundResponse,
)
from app.services.audit_service import record_audit
from app.services.payment_provider import get_payment_provider

logger = logging.getLogger(__name__)


def _to_paise(amount: Decimal) -> int:
    return int((amount * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _record_payment_event(
    db: Session,
    *,
    payment: Payment,
    event_type: str,
    payload: dict,
    signature_valid: bool = True,
    processed_at: Optional[datetime] = None,
) -> None:
    db.add(
        PaymentEvent(
            payment_id=payment.payment_id,
            event_id=f"{event_type.lower()}_{secrets.token_hex(8)}",
            event_type=event_type,
            signature_valid=signature_valid,
            payload_sanitized_json=payload,
            processed_at=processed_at or datetime.now(timezone.utc),
        )
    )


def _generate_order_code(db: Session) -> str:
    for _ in range(10):
        candidate = f"ORD-{secrets.token_hex(4).upper()}"
        exists = db.scalar(select(Order.id).where(Order.order_code == candidate))
        if not exists:
            return candidate
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Could not generate unique order code.",
    )


def ensure_job_has_known_price_or_pages(db: Session, job: PrintJob) -> None:
    """Reject payment or acceptance when a job has unknown page count and no owner-set price."""
    items = db.scalars(select(PrintJobItem).where(PrintJobItem.print_job_id == job.id)).all()
    has_unknown_pages = any(item.total_pdf_pages is None for item in items)
    if has_unknown_pages and job.total_amount <= Decimal("0.00"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Job page count is unknown. Shop owner must set pages or price before payment or acceptance.",
        )
    if job.total_amount <= Decimal("0.00"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Job amount must be greater than zero before payment or acceptance.",
        )


def _build_pay_response(payment: Payment, order: Order, job: PrintJob) -> PayJobResponse:
    return PayJobResponse(
        payment_id=payment.payment_id,
        order_id=order.id,
        order_code=order.order_code,
        job_id=job.id,
        job_code=job.job_code,
        provider=payment.provider,
        provider_order_id=payment.provider_order_id,
        amount=payment.amount,
        amount_paise=payment.amount_paise,
        currency=payment.currency,
        payment_status=payment.payment_status,
        job_status=job.status,
    )


def create_or_reuse_job_payment(
    db: Session,
    *,
    customer: User,
    job_id: uuid.UUID,
    ip_address: Optional[str] = None,
) -> PayJobResponse:
    job = db.scalar(select(PrintJob).where(PrintJob.id == job_id, PrintJob.customer_id == customer.id))
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    if job.status != JobStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot initiate payment when job status is {job.status.value}.",
        )

    ensure_job_has_known_price_or_pages(db, job)

    amount_rupees = job.total_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    amount_paise = _to_paise(amount_rupees)

    existing_order = db.scalar(select(Order).where(Order.print_job_id == job.id))
    existing_payment = db.scalar(select(Payment).where(Payment.print_job_id == job.id))

    if existing_order and existing_payment:
        if existing_payment.payment_status == PaymentStatus.SUCCESS:
            return _build_pay_response(existing_payment, existing_order, job)

        existing_payment.amount = amount_rupees
        existing_payment.amount_paise = amount_paise
        existing_order.total_amount = amount_rupees
        if existing_payment.payment_status == PaymentStatus.FAILED:
            existing_payment.payment_status = PaymentStatus.PENDING
            existing_order.status = OrderStatus.PENDING_PAYMENT
        if not existing_payment.provider_order_id:
            provider_order = get_payment_provider().create_order(
                amount_paise=amount_paise,
                currency=job.currency,
                receipt=job.job_code,
            )
            existing_payment.provider = provider_order.provider
            existing_payment.provider_order_id = provider_order.provider_order_id

        db.commit()
        db.refresh(existing_payment)
        db.refresh(existing_order)
        return _build_pay_response(existing_payment, existing_order, job)

    provider = get_payment_provider()
    provider_order = provider.create_order(
        amount_paise=amount_paise,
        currency=job.currency,
        receipt=job.job_code,
    )

    order = Order(
        order_code=_generate_order_code(db),
        shop_id=job.shop_id,
        customer_id=customer.id,
        print_job_id=job.id,
        status=OrderStatus.PENDING_PAYMENT,
        total_amount=amount_rupees,
        currency=job.currency,
    )
    db.add(order)
    db.flush()

    payment_mode = PaymentMode.DEMO if provider_order.provider == "demo" else PaymentMode.RAZORPAY
    payment = Payment(
        order_id=order.id,
        print_job_id=job.id,
        shop_id=job.shop_id,
        provider=provider_order.provider,
        provider_order_id=provider_order.provider_order_id,
        payment_method="ONLINE",
        payment_status=PaymentStatus.PENDING,
        amount=amount_rupees,
        amount_paise=amount_paise,
        currency=job.currency,
        payment_mode=payment_mode,
    )
    db.add(payment)
    db.flush()

    _record_payment_event(
        db,
        payment=payment,
        event_type="ORDER_CREATED",
        payload={
            "provider": provider_order.provider,
            "provider_order_id": provider_order.provider_order_id,
            "amount_paise": amount_paise,
            "currency": job.currency,
        },
    )
    record_audit(
        db,
        action="PAYMENT_ORDER_CREATED",
        resource_type="payment",
        resource_id=str(payment.payment_id),
        user_id=customer.id,
        shop_id=job.shop_id,
        ip_address=ip_address,
        metadata={
            "job_id": str(job.id),
            "provider": provider_order.provider,
            "provider_order_id": provider_order.provider_order_id,
            "amount_paise": amount_paise,
        },
    )
    db.commit()
    db.refresh(payment)
    db.refresh(order)
    return _build_pay_response(payment, order, job)


def _find_customer_payment(
    db: Session,
    *,
    customer: User,
    provider_order_id: Optional[str],
    job_id: Optional[uuid.UUID],
    payment_id: Optional[uuid.UUID],
    lock: bool = True,
) -> tuple[Payment, Order, PrintJob]:
    if not any((provider_order_id, job_id, payment_id)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide provider_order_id, job_id, or payment_id.",
        )

    stmt = (
        select(Payment.payment_id, Order.id, PrintJob.id)
        .join(Order, Payment.order_id == Order.id)
        .join(PrintJob, Payment.print_job_id == PrintJob.id)
        .where(PrintJob.customer_id == customer.id)
    )
    if provider_order_id is not None:
        stmt = stmt.where(Payment.provider_order_id == provider_order_id)
    if job_id is not None:
        stmt = stmt.where(Payment.print_job_id == job_id)
    if payment_id is not None:
        stmt = stmt.where(Payment.payment_id == payment_id)

    row = db.execute(stmt).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found.")

    p_id, o_id, j_id = row[0], row[1], row[2]
    if lock:
        # Lock Job -> Payment -> Order in consistent order inside the transaction
        job = db.scalar(select(PrintJob).where(PrintJob.id == j_id).with_for_update())
        payment = db.scalar(select(Payment).where(Payment.payment_id == p_id).with_for_update())
        order = db.scalar(select(Order).where(Order.id == o_id).with_for_update())
    else:
        job = db.scalar(select(PrintJob).where(PrintJob.id == j_id))
        payment = db.scalar(select(Payment).where(Payment.payment_id == p_id))
        order = db.scalar(select(Order).where(Order.id == o_id))

    if not job or not payment or not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found.")
    return payment, order, job


def _finalize_payment_success(
    db: Session,
    *,
    customer: User,
    payment: Payment,
    order: Order,
    job: PrintJob,
    provider_payment_id: Optional[str] = None,
    signature: Optional[str] = None,
    event_type: str = "DEMO_PAYMENT_CONFIRMED",
    audit_action: str = "PAYMENT_DEMO_CONFIRMED",
    ip_address: Optional[str] = None,
) -> PayJobResponse:
    # Re-check status after locking
    if payment.payment_status == PaymentStatus.SUCCESS:
        return _build_pay_response(payment, order, job)

    if job.status != JobStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot confirm payment when job status is {job.status.value}.",
        )

    ensure_job_has_known_price_or_pages(db, job)

    amount_rupees = job.total_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    amount_paise = _to_paise(amount_rupees)
    provider_impl = get_payment_provider(payment.provider)
    try:
        verification = provider_impl.verify_payment(
            provider_order_id=payment.provider_order_id or "",
            provider_payment_id=provider_payment_id,
            signature=signature,
        )
    except NotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc

    now = datetime.now(timezone.utc)
    payment.amount = amount_rupees
    payment.amount_paise = amount_paise
    payment.payment_status = PaymentStatus.SUCCESS
    payment.transaction_id = payment.transaction_id or verification.provider_payment_id
    payment.verified_at = now
    order.status = OrderStatus.PAID
    order.total_amount = amount_rupees

    prev_status = job.status.value
    job.status = JobStatus.PAID

    _record_payment_event(
        db,
        payment=payment,
        event_type=event_type,
        payload={
            "transaction_id": payment.transaction_id,
            "amount_paise": amount_paise,
            "currency": job.currency,
        },
        processed_at=now,
    )
    db.add(
        PrintJobLog(
            print_job_id=job.id,
            actor_type=ActorType.CUSTOMER,
            actor_id=str(customer.id),
            previous_status=prev_status,
            new_status=JobStatus.PAID.value,
            message=f"Payment confirmed via {payment.provider} provider.",
        )
    )
    record_audit(
        db,
        action=audit_action,
        resource_type="payment",
        resource_id=str(payment.payment_id),
        user_id=customer.id,
        shop_id=job.shop_id,
        ip_address=ip_address,
        metadata={"job_id": str(job.id), "amount_paise": amount_paise},
    )
    db.commit()
    db.refresh(payment)
    db.refresh(order)
    db.refresh(job)
    return _build_pay_response(payment, order, job)


def confirm_demo_payment(
    db: Session,
    *,
    customer: User,
    payload: DemoPaymentConfirmRequest,
    ip_address: Optional[str] = None,
) -> PayJobResponse:
    if get_settings().payments_provider != "demo":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")

    payment, order, job = _find_customer_payment(
        db,
        customer=customer,
        provider_order_id=payload.provider_order_id,
        job_id=payload.job_id,
        payment_id=payload.payment_id,
        lock=True,
    )

    if payment.provider != "demo":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payment is not a demo payment.")

    return _finalize_payment_success(
        db,
        customer=customer,
        payment=payment,
        order=order,
        job=job,
        event_type="DEMO_PAYMENT_CONFIRMED",
        audit_action="PAYMENT_DEMO_CONFIRMED",
        ip_address=ip_address,
    )


def verify_customer_payment(
    db: Session,
    *,
    customer: User,
    payload: PaymentVerifyRequest,
    ip_address: Optional[str] = None,
) -> PayJobResponse:
    payment, order, job = _find_customer_payment(
        db,
        customer=customer,
        provider_order_id=payload.provider_order_id,
        job_id=payload.job_id,
        payment_id=payload.payment_id,
        lock=True,
    )
    return _finalize_payment_success(
        db,
        customer=customer,
        payment=payment,
        order=order,
        job=job,
        provider_payment_id=payload.provider_payment_id,
        signature=payload.signature,
        event_type="PAYMENT_VERIFIED",
        audit_action="PAYMENT_VERIFIED",
        ip_address=ip_address,
    )


def fail_demo_payment(
    db: Session,
    *,
    customer: User,
    payload: DemoPaymentFailRequest,
    ip_address: Optional[str] = None,
) -> PayJobResponse:
    if get_settings().payments_provider != "demo":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")

    payment, order, job = _find_customer_payment(
        db,
        customer=customer,
        provider_order_id=payload.provider_order_id,
        job_id=payload.job_id,
        payment_id=payload.payment_id,
        lock=True,
    )

    if payment.provider != "demo":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payment is not a demo payment.")

    # Re-check status after locking
    if payment.payment_status == PaymentStatus.SUCCESS or job.status == JobStatus.PAID:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Completed payment cannot be marked as failed.",
        )
    if payment.payment_status == PaymentStatus.FAILED and job.status == JobStatus.PENDING:
        return _build_pay_response(payment, order, job)
    if job.status != JobStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot fail payment when job status is {job.status.value}.",
        )

    now = datetime.now(timezone.utc)
    payment.payment_status = PaymentStatus.FAILED
    order.status = OrderStatus.FAILED

    _record_payment_event(
        db,
        payment=payment,
        event_type="DEMO_PAYMENT_FAILED",
        payload={"reason": payload.reason or "Simulated failure"},
        processed_at=now,
    )
    record_audit(
        db,
        action="PAYMENT_DEMO_FAILED",
        resource_type="payment",
        resource_id=str(payment.payment_id),
        user_id=customer.id,
        shop_id=job.shop_id,
        ip_address=ip_address,
        metadata={"job_id": str(job.id), "reason": payload.reason},
    )
    db.commit()
    db.refresh(payment)
    db.refresh(order)
    db.refresh(job)
    return _build_pay_response(payment, order, job)


def mark_job_cash_paid(
    db: Session,
    *,
    user: User,
    shop: Shop,
    job_id: uuid.UUID,
    ip_address: Optional[str] = None,
) -> PrintJob:
    job = db.scalar(
        select(PrintJob).where(PrintJob.id == job_id, PrintJob.shop_id == shop.id).with_for_update()
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found.")

    if not shop.allow_cash and job.customer_id is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cash payments are disabled for this shop.",
        )

    if job.status != JobStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only PENDING jobs can be marked cash paid (current status: {job.status.value}).",
        )

    ensure_job_has_known_price_or_pages(db, job)

    amount_rupees = job.total_amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    amount_paise = _to_paise(amount_rupees)
    now = datetime.now(timezone.utc)

    order = db.scalar(select(Order).where(Order.print_job_id == job.id))
    if not order:
        order = Order(
            order_code=_generate_order_code(db),
            shop_id=shop.id,
            customer_id=job.customer_id,
            print_job_id=job.id,
            status=OrderStatus.PAID,
            total_amount=amount_rupees,
            currency=job.currency,
        )
        db.add(order)
        db.flush()
    else:
        order.status = OrderStatus.PAID
        order.total_amount = amount_rupees

    payment = db.scalar(select(Payment).where(Payment.print_job_id == job.id))
    if not payment:
        payment = Payment(
            order_id=order.id,
            print_job_id=job.id,
            shop_id=shop.id,
            provider="cash",
            provider_order_id=None,
            transaction_id=f"cash_{secrets.token_hex(6)}",
            payment_method="CASH",
            payment_status=PaymentStatus.SUCCESS,
            amount=amount_rupees,
            amount_paise=amount_paise,
            currency=job.currency,
            payment_mode=PaymentMode.CASH,
            verified_at=now,
        )
        db.add(payment)
        db.flush()
    else:
        payment.provider = "cash"
        payment.payment_method = "CASH"
        payment.payment_mode = PaymentMode.CASH
        payment.payment_status = PaymentStatus.SUCCESS
        payment.amount = amount_rupees
        payment.amount_paise = amount_paise
        payment.transaction_id = payment.transaction_id or f"cash_{secrets.token_hex(6)}"
        payment.verified_at = now

    prev_status = job.status.value
    job.status = JobStatus.PAID

    _record_payment_event(
        db,
        payment=payment,
        event_type="CASH_PAID",
        payload={
            "transaction_id": payment.transaction_id,
            "amount_paise": amount_paise,
            "marked_by": str(user.id),
        },
        processed_at=now,
    )
    actor_type = ActorType.SHOP_OWNER if user.role == UserRole.SHOP_OWNER else ActorType.STAFF
    db.add(
        PrintJobLog(
            print_job_id=job.id,
            actor_type=actor_type,
            actor_id=str(user.id),
            previous_status=prev_status,
            new_status=JobStatus.PAID.value,
            message="Marked as paid in cash by shop.",
        )
    )
    record_audit(
        db,
        action="PAYMENT_MARK_CASH_PAID",
        resource_type="print_job",
        resource_id=str(job.id),
        user_id=user.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"payment_id": str(payment.payment_id), "amount_paise": amount_paise},
    )
    db.commit()
    db.refresh(job)
    return job


def refund_paid_job_on_reject(
    db: Session,
    *,
    job: PrintJob,
    reason: Optional[str],
    user: User,
    ip_address: Optional[str] = None,
) -> Optional[Refund]:
    """Create a Refund row in the same transaction when a PAID job is rejected."""
    payment = db.scalar(
        select(Payment).where(Payment.print_job_id == job.id).with_for_update()
    )
    if not payment or payment.payment_status != PaymentStatus.SUCCESS:
        return None

    existing_refund = db.scalar(select(Refund).where(Refund.payment_id == payment.payment_id))
    if existing_refund:
        return existing_refund

    is_cash = payment.payment_mode == PaymentMode.CASH or payment.provider == "cash"
    initial_status = RefundStatus.CASH_REFUND_DUE if is_cash else RefundStatus.REQUESTED

    refund = Refund(
        payment_id=payment.payment_id,
        print_job_id=job.id,
        shop_id=job.shop_id,
        amount=payment.amount,
        amount_paise=payment.amount_paise,
        currency=payment.currency,
        provider=payment.provider,
        status=initial_status,
        reason=reason or "Job rejected by shop",
    )
    try:
        with db.begin_nested():
            db.add(refund)
            db.flush()
    except IntegrityError:
        existing_refund = db.scalar(select(Refund).where(Refund.payment_id == payment.payment_id))
        if existing_refund:
            return existing_refund
        raise

    now = datetime.now(timezone.utc)
    if not is_cash:
        settings = get_settings()
        provider_impl = (
            get_payment_provider()
            if payment.provider == settings.payments_provider
            else get_payment_provider(payment.provider)
        )
        try:
            provider_refund = provider_impl.refund(
                provider_payment_id=payment.transaction_id or payment.provider_order_id or str(payment.payment_id),
                amount_paise=payment.amount_paise,
            )
            refund.provider_refund_id = provider_refund.provider_refund_id
            refund.status = (
                RefundStatus.DEMO_REFUNDED
                if getattr(provider_refund, "demo", False)
                else RefundStatus.REFUNDED
            )
        except Exception as exc:
            logger.error(
                "Refund provider call failed for payment_id=%s job_id=%s provider=%s: %s",
                payment.payment_id,
                job.id,
                payment.provider,
                exc,
            )
            refund.status = RefundStatus.REQUESTED
            refund.error_message = str(exc) or exc.__class__.__name__

    payment.payment_status = PaymentStatus.REFUND_PENDING
    order = db.scalar(select(Order).where(Order.id == payment.order_id).with_for_update())
    if order:
        order.status = OrderStatus.CANCELLED

    _record_payment_event(
        db,
        payment=payment,
        event_type="REFUND_CREATED",
        payload={
            "refund_id": str(refund.id),
            "provider_refund_id": refund.provider_refund_id,
            "status": refund.status.value,
            "amount_paise": refund.amount_paise,
            "error_message": refund.error_message,
        },
        processed_at=now,
    )
    record_audit(
        db,
        action="PAYMENT_REFUND_ON_REJECT",
        resource_type="refund",
        resource_id=str(refund.id),
        user_id=user.id,
        shop_id=job.shop_id,
        ip_address=ip_address,
        metadata={
            "job_id": str(job.id),
            "status": refund.status.value,
            "error_message": refund.error_message,
        },
    )
    return refund


def mark_cash_refund_returned(
    db: Session,
    *,
    user: User,
    shop: Shop,
    refund_id: uuid.UUID,
    ip_address: Optional[str] = None,
) -> RefundResponse:
    refund = db.scalar(
        select(Refund).where(Refund.id == refund_id, Refund.shop_id == shop.id).with_for_update()
    )
    if not refund:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Refund not found.")

    if refund.status == RefundStatus.CASH_RETURNED:
        return RefundResponse.model_validate(refund, from_attributes=True)

    if refund.status != RefundStatus.CASH_REFUND_DUE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only CASH_REFUND_DUE refunds can be marked returned (current status: {refund.status.value}).",
        )

    payment = db.scalar(
        select(Payment).where(Payment.payment_id == refund.payment_id).with_for_update()
    )
    refund.status = RefundStatus.CASH_RETURNED
    if payment is not None:
        payment.payment_status = PaymentStatus.CANCELLED
        _record_payment_event(
            db,
            payment=payment,
            event_type="CASH_REFUND_RETURNED",
            payload={"refund_id": str(refund.id), "marked_by": str(user.id)},
        )

    record_audit(
        db,
        action="REFUND_CASH_RETURNED",
        resource_type="refund",
        resource_id=str(refund.id),
        user_id=user.id,
        shop_id=shop.id,
        ip_address=ip_address,
        metadata={"print_job_id": str(refund.print_job_id), "amount_paise": refund.amount_paise},
    )
    db.commit()
    db.refresh(refund)
    return RefundResponse.model_validate(refund, from_attributes=True)


def list_shop_payments(db: Session, *, shop: Shop) -> list[OwnerPaymentResponse]:
    rows = db.execute(
        select(Payment, Refund)
        .outerjoin(Refund, Refund.payment_id == Payment.payment_id)
        .where(Payment.shop_id == shop.id)
        .order_by(Payment.created_at.desc())
    ).all()
    return [
        OwnerPaymentResponse(
            payment_id=payment.payment_id,
            order_id=payment.order_id,
            print_job_id=payment.print_job_id,
            amount=payment.amount,
            amount_paise=payment.amount_paise,
            currency=payment.currency,
            payment_status=payment.payment_status,
            payment_method=payment.payment_method,
            provider=payment.provider,
            provider_order_id=payment.provider_order_id,
            refund_id=refund.id if refund else None,
            refund_status=refund.status if refund else None,
            refund_error_message=refund.error_message if refund else None,
            created_at=payment.created_at,
        )
        for payment, refund in rows
    ]
