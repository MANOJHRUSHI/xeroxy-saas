import enum


class UserRole(str, enum.Enum):
    CUSTOMER = "CUSTOMER"
    SHOP_OWNER = "SHOP_OWNER"
    STAFF = "STAFF"
    SUPER_ADMIN = "SUPER_ADMIN"


class JobStatus(str, enum.Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    PRINTING = "PRINTING"
    READY = "READY"
    PAYMENT_PENDING = "PAYMENT_PENDING"
    PAID = "PAID"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    SUBMITTED_TO_SPOOLER = "SUBMITTED_TO_SPOOLER"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    NEEDS_MANUAL_CHECK = "NEEDS_MANUAL_CHECK"


class ColorMode(str, enum.Enum):
    BW = "BW"
    COLOR = "COLOR"


class DuplexMode(str, enum.Enum):
    SINGLE = "SINGLE"
    DOUBLE = "DOUBLE"


class PaperSize(str, enum.Enum):
    A4 = "A4"
    A3 = "A3"


class DeviceStatus(str, enum.Enum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"


class OrderStatus(str, enum.Enum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PAID = "PAID"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"


class PaymentMode(str, enum.Enum):
    DEMO = "DEMO"
    RAZORPAY = "RAZORPAY"
    CASH = "CASH"


class PaymentStatus(str, enum.Enum):
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REFUND_PENDING = "REFUND_PENDING"


class RefundStatus(str, enum.Enum):
    REQUESTED = "REQUESTED"
    CASH_REFUND_DUE = "CASH_REFUND_DUE"
    CASH_RETURNED = "CASH_RETURNED"
    DEMO_REFUNDED = "DEMO_REFUNDED"
    REFUNDED = "REFUNDED"
    FAILED = "FAILED"


class SubscriptionStatus(str, enum.Enum):
    TRIAL = "TRIAL"
    ACTIVE = "ACTIVE"
    GRACE = "GRACE"
    PAST_DUE = "PAST_DUE"
    EXPIRED = "EXPIRED"
    SUSPENDED = "SUSPENDED"
    CANCELLED = "CANCELLED"


class SubscriptionPaymentStatus(str, enum.Enum):
    CREATED = "CREATED"
    PAID = "PAID"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PlanPeriod(str, enum.Enum):
    TRIAL = "trial"
    MONTHLY = "monthly"
    YEARLY = "yearly"


class ActorType(str, enum.Enum):
    SYSTEM = "SYSTEM"
    CUSTOMER = "CUSTOMER"
    SHOP_OWNER = "SHOP_OWNER"
    STAFF = "STAFF"
    AGENT = "AGENT"
    SUPER_ADMIN = "SUPER_ADMIN"
