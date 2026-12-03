from email.message import EmailMessage
import logging
import smtplib
from typing import Optional

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.billing import EmailLog

logger = logging.getLogger(__name__)


def _send_via_http_api(
    *,
    api_url: str,
    api_key: Optional[str],
    from_address: str,
    to_address: str,
    subject: str,
    body: str,
) -> None:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    response = httpx.post(
        api_url,
        json={
            "from": from_address,
            "to": to_address,
            "subject": subject,
            "text": body,
        },
        headers=headers,
        timeout=10.0,
    )
    response.raise_for_status()


def _send_via_smtp(
    *,
    host: str,
    port: int,
    username: Optional[str],
    password: Optional[str],
    use_tls: bool,
    from_address: str,
    to_address: str,
    subject: str,
    body: str,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_address
    msg["To"] = to_address
    msg.set_content(body)

    with smtplib.SMTP(host, port, timeout=10) as client:
        if use_tls:
            client.starttls()
        if username and password:
            client.login(username, password)
        client.send_message(msg)


def send_email(
    db: Session,
    *,
    to_address: str,
    subject: str,
    template: str,
    link: Optional[str] = None,
    body: Optional[str] = None,
    commit: bool = True,
) -> EmailLog:
    """Send an email via SMTP/API in production or print the link in dev mode, logging every email to email_log."""
    settings = get_settings()
    rendered_body = body or (f"{subject}\n\n{link}" if link else subject)
    error_message: Optional[str] = None

    if not settings.is_production:
        print(f"[DEV EMAIL] to={to_address} template={template} link={link or ''}")
        delivery_status = "DEV_PRINTED"
    else:
        try:
            if settings.email_api_url:
                _send_via_http_api(
                    api_url=settings.email_api_url,
                    api_key=settings.email_api_key,
                    from_address=settings.email_from,
                    to_address=to_address,
                    subject=subject,
                    body=rendered_body,
                )
                delivery_status = "SENT"
            elif settings.smtp_host:
                _send_via_smtp(
                    host=settings.smtp_host,
                    port=settings.smtp_port,
                    username=settings.smtp_username,
                    password=settings.smtp_password,
                    use_tls=settings.smtp_use_tls,
                    from_address=settings.email_from,
                    to_address=to_address,
                    subject=subject,
                    body=rendered_body,
                )
                delivery_status = "SENT"
            else:
                delivery_status = "FAILED"
                error_message = "No email transport configured (SMTP_HOST or EMAIL_API_URL is required in production)."
                logger.error(
                    "Email delivery failed for template=%s to=%s: %s",
                    template,
                    to_address,
                    error_message,
                )
        except Exception as exc:
            delivery_status = "FAILED"
            error_message = f"{type(exc).__name__}: {exc}"
            logger.error(
                "Email delivery failed for template=%s to=%s: %s",
                template,
                to_address,
                error_message,
            )

    log_entry = EmailLog(
        to_address=to_address,
        template=template,
        status=delivery_status,
        error_message=error_message,
    )
    db.add(log_entry)
    if commit:
        db.commit()
        db.refresh(log_entry)
    else:
        db.flush()
    return log_entry
