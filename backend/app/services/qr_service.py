from pathlib import Path

import qrcode

from app.core.config import get_settings


def build_shop_customer_url(shop_code: str) -> str:
    settings = get_settings()
    return f"{settings.frontend_base_url}/shop/{shop_code}"


def generate_shop_qr_png(shop_code: str) -> tuple[str, Path]:
    """Generate and persist a QR code PNG for the given shop code."""
    settings = get_settings()
    settings.qr_dir.mkdir(parents=True, exist_ok=True)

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
    output_path = settings.qr_dir / f"{shop_code}.png"
    img.save(output_path)
    return target_url, output_path
