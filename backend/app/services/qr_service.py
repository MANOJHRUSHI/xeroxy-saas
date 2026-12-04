from io import BytesIO
from typing import Optional

import qrcode

from app.core.config import get_settings
from app.services.storage_service import StorageBackend, get_storage_backend


def build_shop_customer_url(shop_code: str) -> str:
    settings = get_settings()
    return f"{settings.frontend_base_url}/shop/{shop_code}"


def generate_shop_qr_png(
    shop_code: str,
    *,
    storage: Optional[StorageBackend] = None,
) -> tuple[str, str]:
    """Generate and persist a QR code PNG via the configured StorageBackend."""
    target_url = build_shop_customer_url(shop_code)
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)

    img = qr.make_image(fill_color="#0f172a", back_color="#ffffff")
    buf = BytesIO()
    img.save(buf, format="PNG")

    backend = storage or get_storage_backend()
    stored_ref = backend.save(
        f"qr_codes/{shop_code}.png",
        buf.getvalue(),
        content_type="image/png",
    )
    return target_url, stored_ref
