from dataclasses import dataclass
import secrets
from typing import Optional

from app.core.config import get_settings


@dataclass(frozen=True)
class ProviderOrder:
    provider: str
    provider_order_id: str
    amount_paise: int
    currency: str


@dataclass(frozen=True)
class ProviderVerification:
    verified: bool
    provider_payment_id: str


@dataclass(frozen=True)
class ProviderRefund:
    provider_refund_id: str
    demo: bool


class PaymentProvider:
    name: str

    def create_order(self, *, amount_paise: int, currency: str, receipt: str) -> ProviderOrder:
        raise NotImplementedError

    def verify_payment(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: Optional[str] = None,
        signature: Optional[str] = None,
    ) -> ProviderVerification:
        raise NotImplementedError

    def refund(self, *, provider_payment_id: str, amount_paise: int) -> ProviderRefund:
        raise NotImplementedError


class DemoProvider(PaymentProvider):
    name = "demo"

    def create_order(self, *, amount_paise: int, currency: str, receipt: str) -> ProviderOrder:
        token = secrets.token_hex(8)
        return ProviderOrder(
            provider=self.name,
            provider_order_id=f"demo_order_{token}",
            amount_paise=amount_paise,
            currency=currency,
        )

    def verify_payment(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: Optional[str] = None,
        signature: Optional[str] = None,
    ) -> ProviderVerification:
        pay_id = provider_payment_id or f"demo_pay_{secrets.token_hex(8)}"
        return ProviderVerification(verified=True, provider_payment_id=pay_id)

    def refund(self, *, provider_payment_id: str, amount_paise: int) -> ProviderRefund:
        return ProviderRefund(
            provider_refund_id=f"demo_refund_{secrets.token_hex(8)}",
            demo=True,
        )


class RazorpayProvider(PaymentProvider):
    name = "razorpay"

    def create_order(self, *, amount_paise: int, currency: str, receipt: str) -> ProviderOrder:
        raise NotImplementedError("Razorpay provider is not yet implemented; external payments are disabled.")

    def verify_payment(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: Optional[str] = None,
        signature: Optional[str] = None,
    ) -> ProviderVerification:
        raise NotImplementedError("Razorpay payment verification is not yet implemented.")

    def refund(self, *, provider_payment_id: str, amount_paise: int) -> ProviderRefund:
        raise NotImplementedError("Razorpay refund is not yet implemented.")


def get_payment_provider(provider_name: Optional[str] = None) -> PaymentProvider:
    selected = provider_name or get_settings().payments_provider
    if selected == "demo":
        return DemoProvider()
    if selected == "razorpay":
        return RazorpayProvider()
    raise ValueError(f"Unsupported PAYMENTS_PROVIDER: {selected}")
