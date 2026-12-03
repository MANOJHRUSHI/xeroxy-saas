from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import get_settings


def _is_enabled() -> bool:
    return get_settings().rate_limit_enabled


def get_client_ip(request: Request) -> str:
    """Resolve client IP from X-Forwarded-For only when TRUSTED_PROXY_COUNT > 0."""
    proxy_count = get_settings().trusted_proxy_count
    if proxy_count > 0:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            entries = [part.strip() for part in xff.split(",") if part.strip()]
            if len(entries) >= proxy_count:
                return entries[-proxy_count]
    return get_remote_address(request)


limiter = Limiter(key_func=get_client_ip, enabled=_is_enabled())
