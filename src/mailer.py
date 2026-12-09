"""Email delivery module supporting Brevo and Resend zero-cost tiers."""

from __future__ import annotations

import logging
from typing import Any

import requests

logger = logging.getLogger(__name__)

BREVO_CAMPAIGNS_URL = "https://api.brevo.com/v3/emailCampaigns"
RESEND_BROADCASTS_URL = "https://api.resend.com/broadcasts"
RESEND_EMAILS_URL = "https://api.resend.com/emails"


class MailerError(RuntimeError):
    """Raised when email configuration or provider delivery fails."""


def _get_config_value(name: str, default: Any = None) -> Any:
    """Safely read a setting from src.config (module-level or Config object)."""
    try:
        from src import config as cfg
    except Exception:
        return default

    if hasattr(cfg, name):
        return getattr(cfg, name)
    config_obj = getattr(cfg, "Config", None) or getattr(cfg, "settings", None)
    if config_obj is not None and hasattr(config_obj, name):
        return getattr(config_obj, name)
    return default


def _sanitize_error_text(text: str, secret: str) -> str:
    """Ensure API keys never appear in logged or raised error messages."""
    if not text:
        return ""
    if secret:
        return text.replace(secret, "[REDACTED]")
    return text


def _extract_response_error(response: requests.Response, api_key: str) -> str:
    """Extract a concise, secret-free error message from an HTTP response."""
    detail = ""
    try:
        payload = response.json()
        if isinstance(payload, dict):
            detail = str(
                payload.get("message")
                or payload.get("error")
                or payload.get("code")
                or payload
            )
        else:
            detail = str(payload)
    except ValueError:
        detail = response.text.strip()[:300]

    detail = _sanitize_error_text(detail, api_key)
    return f"HTTP {response.status_code}: {detail}" if detail else f"HTTP {response.status_code}"


def _validate_delivery_settings(
    provider: str,
    api_key: str,
    sender_email: str,
    audience_id: str,
) -> None:
    missing: list[str] = []
    if not api_key:
        missing.append("EMAIL_API_KEY")
    if not sender_email:
        missing.append("SENDER_EMAIL")
    if not audience_id:
        missing.append("AUDIENCE_ID")
    if missing:
        raise MailerError(
            f"Missing required email configuration for provider '{provider}': {', '.join(missing)}"
        )


def _send_via_brevo(
    *,
    subject: str,
    html_body: str,
    api_key: str,
    sender_email: str,
    sender_name: str,
    audience_id: str,
    timeout: int,
) -> dict[str, Any]:
    """Create and immediately send a campaign using Brevo's Email Campaigns API."""
    try:
        list_id = int(str(audience_id).strip())
    except ValueError as exc:
        raise MailerError(
            f"Brevo requires a numeric list ID for AUDIENCE_ID, got: '{audience_id}'"
        ) from exc

    headers = {
        "api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    campaign_payload = {
        "name": f"Daily Radar - {subject[:80]}",
        "subject": subject,
        "sender": {
            "name": sender_name or "Daily Tech Radar",
            "email": sender_email,
        },
        "type": "classic",
        "htmlContent": html_body,
        "recipients": {"listIds": [list_id]},
    }

    try:
        create_resp = requests.post(
            BREVO_CAMPAIGNS_URL,
            json=campaign_payload,
            headers=headers,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise MailerError(
            f"Brevo campaign creation request failed: {_sanitize_error_text(str(exc), api_key)}"
        ) from exc

    if not create_resp.ok:
        err = _extract_response_error(create_resp, api_key)
        raise MailerError(f"Brevo campaign creation failed ({err})")

    try:
        create_data = create_resp.json()
        campaign_id = create_data["id"]
    except (ValueError, KeyError, TypeError) as exc:
        raise MailerError("Brevo campaign creation succeeded but returned no campaign id.") from exc

    send_url = f"{BREVO_CAMPAIGNS_URL}/{campaign_id}/sendNow"
    try:
        send_resp = requests.post(
            send_url,
            headers={"api-key": api_key, "Accept": "application/json"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise MailerError(
            f"Brevo sendNow request failed for campaign {campaign_id}: "
            f"{_sanitize_error_text(str(exc), api_key)}"
        ) from exc

    if not send_resp.ok:
        err = _extract_response_error(send_resp, api_key)
        raise MailerError(f"Brevo sendNow failed for campaign {campaign_id} ({err})")

    logger.info("Newsletter sent via Brevo campaign_id=%s", campaign_id)
    return {
        "status": "sent",
        "provider": "brevo",
        "subject": subject,
        "campaign_id": campaign_id,
    }


def _send_via_resend(
    *,
    subject: str,
    html_body: str,
    text_body: str,
    api_key: str,
    sender_email: str,
    sender_name: str,
    audience_id: str,
    timeout: int,
) -> dict[str, Any]:
    """Send newsletter via Resend Broadcasts API (or /emails for single-address test)."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    from_field = f"{sender_name} <{sender_email}>" if sender_name else sender_email

    # Single email address fallback for quick testing without an Audience ID.
    if "@" in audience_id:
        email_payload = {
            "from": from_field,
            "to": [audience_id.strip()],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
        try:
            resp = requests.post(
                RESEND_EMAILS_URL,
                json=email_payload,
                headers=headers,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise MailerError(
                f"Resend email request failed: {_sanitize_error_text(str(exc), api_key)}"
            ) from exc

        if not resp.ok:
            err = _extract_response_error(resp, api_key)
            raise MailerError(f"Resend single-email send failed ({err})")

        try:
            payload = resp.json()
            email_id = payload.get("id") if isinstance(payload, dict) else None
        except ValueError:
            email_id = None
        logger.info("Newsletter sent via Resend single email_id=%s", email_id)
        return {
            "status": "sent",
            "provider": "resend",
            "mode": "email",
            "subject": subject,
            "email_id": email_id,
        }

    broadcast_payload = {
        "audience_id": audience_id.strip(),
        "from": from_field,
        "subject": subject,
        "html": html_body,
        "text": text_body,
        "name": subject[:100],
    }
    try:
        create_resp = requests.post(
            RESEND_BROADCASTS_URL,
            json=broadcast_payload,
            headers=headers,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise MailerError(
            f"Resend broadcast creation request failed: {_sanitize_error_text(str(exc), api_key)}"
        ) from exc

    if not create_resp.ok:
        err = _extract_response_error(create_resp, api_key)
        raise MailerError(f"Resend broadcast creation failed ({err})")

    try:
        broadcast_id = create_resp.json()["id"]
    except (ValueError, KeyError, TypeError) as exc:
        raise MailerError("Resend broadcast creation succeeded but returned no broadcast id.") from exc

    send_url = f"{RESEND_BROADCASTS_URL}/{broadcast_id}/send"
    try:
        send_resp = requests.post(
            send_url,
            json={},
            headers=headers,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise MailerError(
            f"Resend broadcast send request failed for {broadcast_id}: "
            f"{_sanitize_error_text(str(exc), api_key)}"
        ) from exc

    if not send_resp.ok:
        err = _extract_response_error(send_resp, api_key)
        raise MailerError(f"Resend broadcast send failed for {broadcast_id} ({err})")

    logger.info("Newsletter sent via Resend broadcast_id=%s", broadcast_id)
    return {
        "status": "sent",
        "provider": "resend",
        "mode": "broadcast",
        "subject": subject,
        "broadcast_id": broadcast_id,
    }


def send_newsletter(
    subject: str,
    html_body: str,
    text_body: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Deliver the rendered newsletter via the configured zero-cost email provider.

    Args:
        subject: Email subject line.
        html_body: Rendered HTML email content.
        text_body: Rendered plain-text fallback content.
        dry_run: When True, skips external API requests and returns a dry-run status dict.

    Returns:
        Result metadata dictionary.
    """
    provider = str(_get_config_value("EMAIL_PROVIDER", "brevo") or "brevo").strip().lower()

    if dry_run:
        logger.info("Dry-run enabled; skipping email delivery (provider=%s, subject=%r)", provider, subject)
        return {
            "status": "dry_run",
            "provider": provider,
            "subject": subject,
        }

    api_key = str(_get_config_value("EMAIL_API_KEY", "") or "").strip()
    sender_email = str(_get_config_value("SENDER_EMAIL", "") or "").strip()
    sender_name = str(_get_config_value("SENDER_NAME", "Daily Tech Radar") or "").strip()
    audience_id = str(_get_config_value("AUDIENCE_ID", "") or "").strip()
    timeout = max(10, int(_get_config_value("HTTP_TIMEOUT_SECONDS", 15) or 15))

    _validate_delivery_settings(provider, api_key, sender_email, audience_id)

    if provider == "brevo":
        return _send_via_brevo(
            subject=subject,
            html_body=html_body,
            api_key=api_key,
            sender_email=sender_email,
            sender_name=sender_name,
            audience_id=audience_id,
            timeout=timeout,
        )
    if provider == "resend":
        return _send_via_resend(
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            api_key=api_key,
            sender_email=sender_email,
            sender_name=sender_name,
            audience_id=audience_id,
            timeout=timeout,
        )

    raise MailerError(f"Unsupported EMAIL_PROVIDER '{provider}'. Expected 'brevo' or 'resend'.")
