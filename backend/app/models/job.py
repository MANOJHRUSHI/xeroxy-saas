from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional
import uuid

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ActorType, ColorMode, DuplexMode, JobStatus, OrderStatus, PaperSize


class Order(Base, TimestampMixin):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    shop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), index=True, nullable=False
    )
    customer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    print_job_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("print_jobs.id", ondelete="SET NULL"), unique=True, index=True, nullable=True
    )
    status: Mapped[OrderStatus] = mapped_column(
        Enum(OrderStatus, native_enum=False, length=32),
        default=OrderStatus.PENDING_PAYMENT,
        index=True,
        nullable=False,
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)

    items = relationship("PrintJobItem", back_populates="order")
    payments = relationship("Payment", back_populates="order", cascade="all, delete-orphan")
    print_job = relationship("PrintJob", back_populates="order", foreign_keys=[print_job_id])


class PrintJob(Base, TimestampMixin):
    __tablename__ = "print_jobs"
    __table_args__ = (
        UniqueConstraint(
            "shop_id",
            "job_number_date",
            "job_number",
            name="uq_print_jobs_shop_date_number",
        ),
        Index("ix_print_jobs_file_deleted_status", "file_deleted", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    job_number: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    job_number_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    shop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), index=True, nullable=False
    )
    customer_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    customer_phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    status_token_hash: Mapped[Optional[str]] = mapped_column(
        String(64), unique=True, index=True, nullable=True
    )
    claimed_by_device_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL"), index=True, nullable=True
    )
    status: Mapped[JobStatus] = mapped_column(
        Enum(JobStatus, native_enum=False, length=32),
        default=JobStatus.PENDING,
        index=True,
        nullable=False,
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    page_count_estimated: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    file_deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lock_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    file_delete_attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    failure_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    order = relationship("Order", back_populates="print_job", uselist=False, foreign_keys="Order.print_job_id")
    items = relationship("PrintJobItem", back_populates="print_job", cascade="all, delete-orphan")
    logs = relationship("PrintJobLog", back_populates="print_job", cascade="all, delete-orphan")
    payments = relationship("Payment", back_populates="print_job", cascade="all, delete-orphan")


class PrintJobItem(Base, TimestampMixin):
    __tablename__ = "print_job_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="SET NULL"), index=True, nullable=True
    )
    print_job_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("print_jobs.id", ondelete="CASCADE"), index=True, nullable=True
    )
    shop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), index=True, nullable=False
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    total_pdf_pages: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    page_range_spec: Mapped[str] = mapped_column(String(120), default="ALL", nullable=False)
    selected_page_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    color_mode: Mapped[ColorMode] = mapped_column(
        Enum(ColorMode, native_enum=False, length=16), default=ColorMode.BW, nullable=False
    )
    duplex_mode: Mapped[DuplexMode] = mapped_column(
        Enum(DuplexMode, native_enum=False, length=16), default=DuplexMode.SINGLE, nullable=False
    )
    paper_size: Mapped[PaperSize] = mapped_column(
        Enum(PaperSize, native_enum=False, length=16), default=PaperSize.A4, nullable=False
    )
    copies: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    calculated_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    file_deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    order = relationship("Order", back_populates="items")
    print_job = relationship("PrintJob", back_populates="items")


class PrintJobLog(Base):
    __tablename__ = "print_job_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    print_job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("print_jobs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    actor_type: Mapped[ActorType] = mapped_column(
        Enum(ActorType, native_enum=False, length=24), nullable=False
    )
    actor_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    previous_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    print_job = relationship("PrintJob", back_populates="logs")
