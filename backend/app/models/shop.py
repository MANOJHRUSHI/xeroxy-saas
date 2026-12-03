from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import SubscriptionStatus


class Shop(Base, TimestampMixin):
    __tablename__ = "shops"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shop_code: Mapped[str] = mapped_column(String(24), unique=True, index=True, nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    mobile: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    previous_is_active: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    suspended_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    supports_a3: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    supports_color: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    supports_duplex: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allow_cash: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)

    owner = relationship("User", back_populates="owned_shops", foreign_keys=[owner_id])
    pricing = relationship("ShopPricing", back_populates="shop", uselist=False, cascade="all, delete-orphan")
    qr_code = relationship("QRCode", back_populates="shop", uselist=False, cascade="all, delete-orphan")
    staff_members = relationship("ShopStaff", back_populates="shop", cascade="all, delete-orphan")
    devices = relationship("Device", back_populates="shop", cascade="all, delete-orphan")
    subscription = relationship("Subscription", back_populates="shop", uselist=False, cascade="all, delete-orphan")


class ShopStaff(Base, TimestampMixin):
    __tablename__ = "shop_staff"
    __table_args__ = (UniqueConstraint("shop_id", "user_id", name="uq_shop_staff_shop_user"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    shop = relationship("Shop", back_populates="staff_members")
    user = relationship("User", back_populates="staff_assignments")


class ShopPricing(Base, TimestampMixin):
    __tablename__ = "shop_pricing"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    bw_per_page: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("2.00"), nullable=False)
    color_per_page: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("10.00"), nullable=False)
    single_sided_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    double_sided_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    a4_surcharge_per_page: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    a3_surcharge_per_page: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("5.00"), nullable=False)
    copy_handling_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("0.00"), nullable=False)
    minimum_order_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("5.00"), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)

    shop = relationship("Shop", back_populates="pricing")


class QRCode(Base, TimestampMixin):
    __tablename__ = "qr_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    target_url: Mapped[str] = mapped_column(String(500), nullable=False)
    image_path: Mapped[str] = mapped_column(String(500), nullable=False)

    shop = relationship("Shop", back_populates="qr_code")


class Subscription(Base, TimestampMixin):
    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    shop_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("shops.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    plan_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("plans.id", ondelete="SET NULL"), index=True, nullable=True
    )
    plan_code: Mapped[str] = mapped_column(
        String(32), default="FREE_TRIAL", server_default="FREE_TRIAL", nullable=False
    )
    next_plan_code: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    plan_name: Mapped[str] = mapped_column(String(64), default="FREE_TRIAL", nullable=False)
    status: Mapped[SubscriptionStatus] = mapped_column(
        Enum(SubscriptionStatus, native_enum=False, length=32),
        default=SubscriptionStatus.TRIAL,
        nullable=False,
    )
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )

    shop = relationship("Shop", back_populates="subscription")
    events = relationship("SubscriptionEvent", back_populates="subscription", cascade="all, delete-orphan")
