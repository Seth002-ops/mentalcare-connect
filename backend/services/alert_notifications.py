# backend/services/alert_notifications.py
"""Email and SMS delivery for crisis alerts and escalations.

Only alert metadata is sent (alert ID, user ID, categories, timestamps).
Message text is never included in any notification.
"""
import base64
import html
import json
import logging
import os
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request as URLRequest
from urllib.request import urlopen

from models import PlatformConfig, User

logger = logging.getLogger(__name__)

RETRY_DELAYS = (0.5, 1.0)  # first attempt plus two retries
REQUEST_TIMEOUT_SECONDS = 15

SMS_PROVIDERS = ("none", "africastalking", "twilio")
DEFAULT_SMS_PROVIDER = "none"

SETTING_SMS_PROVIDER = "sms_provider"
SETTING_FALLBACK_EMAIL = "crisis_fallback_email"
SETTING_FALLBACK_PHONE = "crisis_fallback_phone"

DEFAULT_FROM_EMAIL = "Afya Connect <onboarding@resend.dev>"
RESEND_API_URL = "https://api.resend.com/emails"
AFRICASTALKING_API_URL = "https://api.africastalking.com/version1/messaging"


def _setting_value(db, key: str) -> str:
    row = db.query(PlatformConfig).filter(PlatformConfig.key == key).first()
    if row is None or row.value is None:
        return ""
    return str(row.value).strip()


def normalize_sms_provider(value: str | None) -> str:
    provider = (value or "").strip().lower()
    return provider if provider in SMS_PROVIDERS else DEFAULT_SMS_PROVIDER


def get_notification_settings(db) -> dict:
    """Read saved delivery settings, with environment values as a fallback."""
    sms_provider = normalize_sms_provider(
        _setting_value(db, SETTING_SMS_PROVIDER) or os.getenv("SMS_PROVIDER")
    )
    fallback_email = (
        _setting_value(db, SETTING_FALLBACK_EMAIL)
        or os.getenv("CRISIS_FALLBACK_EMAIL", "")
        or os.getenv("ADMIN_EMAIL", "")
    ).strip()
    fallback_phone = (
        _setting_value(db, SETTING_FALLBACK_PHONE)
        or os.getenv("CRISIS_FALLBACK_PHONE", "")
        or os.getenv("ADMIN_PHONE_NUMBER", "")
    ).strip()
    return {
        "sms_provider": sms_provider,
        "fallback_email": fallback_email,
        "fallback_phone": fallback_phone,
    }


def _normalize_phone(phone: str | None) -> str | None:
    value = re.sub(r"[\s\-()]", "", str(phone or ""))
    if not value:
        return None
    if value.startswith("0") and len(value) == 10:
        value = "+254" + value[1:]
    return value


def _with_retries(send_fn, *args, label: str, alert_id: int) -> bool:
    attempts = len(RETRY_DELAYS) + 1
    for attempt in range(1, attempts + 1):
        try:
            send_fn(*args)
            return True
        except Exception as exc:
            logger.warning(
                "CRISIS delivery: %s failed for alert %s (attempt %s/%s): %s",
                label,
                alert_id,
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                time.sleep(RETRY_DELAYS[attempt - 1])
    return False


def _send_email_resend(to_email: str, subject: str, html_body: str) -> None:
    api_key = os.getenv("RESEND_API_KEY")
    if not api_key:
        raise RuntimeError("RESEND_API_KEY is not set")
    payload = {
        "from": os.getenv("RESEND_FROM_EMAIL") or DEFAULT_FROM_EMAIL,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
    }
    request = URLRequest(
        RESEND_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            response.read()
    except HTTPError as exc:
        raise RuntimeError(f"Resend HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Resend request failed: {exc}") from exc


def _send_sms_twilio(to_phone: str, message: str) -> None:
    account_sid = os.getenv("TWILIO_ACCOUNT_SID")
    auth_token = os.getenv("TWILIO_AUTH_TOKEN")
    from_number = os.getenv("TWILIO_FROM_NUMBER")
    if not all((account_sid, auth_token, from_number)):
        raise RuntimeError("Twilio credentials are not set")
    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    data = urlencode({"From": from_number, "To": to_phone, "Body": message}).encode("utf-8")
    credentials = base64.b64encode(f"{account_sid}:{auth_token}".encode("utf-8")).decode("ascii")
    request = URLRequest(
        url,
        data=data,
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            response.read()
    except HTTPError as exc:
        raise RuntimeError(f"Twilio HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Twilio request failed: {exc}") from exc


def _send_sms_africastalking(to_phone: str, message: str) -> None:
    username = os.getenv("AFRICASTALKING_USERNAME")
    api_key = os.getenv("AFRICASTALKING_API_KEY")
    if not all((username, api_key)):
        raise RuntimeError("Africa's Talking credentials are not set")
    form = {"username": username, "to": to_phone, "message": message}
    sender_id = os.getenv("AFRICASTALKING_SENDER_ID")
    if sender_id:
        form["from"] = sender_id
    request = URLRequest(
        AFRICASTALKING_API_URL,
        data=urlencode(form).encode("utf-8"),
        headers={
            "apiKey": api_key,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            response.read()
    except HTTPError as exc:
        raise RuntimeError(f"Africa's Talking HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Africa's Talking request failed: {exc}") from exc


def _send_sms(provider: str, to_phone: str, message: str) -> None:
    if provider == "twilio":
        _send_sms_twilio(to_phone, message)
    elif provider == "africastalking":
        _send_sms_africastalking(to_phone, message)
    else:
        raise RuntimeError(f"SMS provider '{provider}' is not supported")


def _build_message(alert, kind: str) -> tuple[str, str, str]:
    """Return subject, HTML body and short SMS text. No message text is included."""
    alert_id = alert.id
    user_id = alert.client_id
    categories = alert.categories or "high risk"
    created_at = getattr(alert, "created_at", None)
    created_text = created_at.strftime("%Y-%m-%d %H:%M UTC") if created_at else "unknown"

    if kind == "escalation":
        subject = f"ESCALATED: crisis alert #{alert_id} is still unacknowledged"
        sms = (
            f"Afya Connect ESCALATED ALERT #{alert_id}: still unacknowledged after 3 hours. "
            f"User ID {user_id}. Act now."
        )
        intro = (
            f"Crisis alert #{alert_id} (user ID {user_id}) has stayed unacknowledged for "
            "more than 3 hours and is now ESCALATED."
        )
    else:
        subject = f"Crisis alert #{alert_id}: high-risk message detected"
        sms = (
            f"Afya Connect CRISIS ALERT #{alert_id}: {categories}. "
            f"User ID {user_id}. Open the admin dashboard now."
        )
        intro = (
            f"A high-risk chat message was detected. Crisis alert #{alert_id} is open and "
            "needs review."
        )

    frontend_url = os.getenv("FRONTEND_URL", "").rstrip("/")
    dashboard_link = (
        f'<p><a href="{html.escape(frontend_url)}">Open the admin dashboard</a></p>'
        if frontend_url
        else ""
    )
    html_body = (
        f"<h2>Afya Connect crisis notification</h2>"
        f"<p>{html.escape(intro)}</p>"
        f"<ul>"
        f"<li>Alert ID: {html.escape(str(alert_id))}</li>"
        f"<li>User ID: {html.escape(str(user_id))}</li>"
        f"<li>Categories: {html.escape(categories)}</li>"
        f"<li>Created: {html.escape(created_text)}</li>"
        f"</ul>"
        f"{dashboard_link}"
        f"<p>Message text is not included in this notification. Review the alert in the "
        f"admin dashboard.</p>"
    )
    return subject, html_body, sms


def _primary_recipients(db, alert, kind: str) -> list[dict]:
    user_ids: list[int] = [row[0] for row in db.query(User.id).filter(User.user_type == "admin").all()]
    if kind != "escalation" and alert.therapist_id:
        user_ids.append(alert.therapist_id)

    recipients: list[dict] = []
    seen: set[int] = set()
    for user_id in user_ids:
        if user_id in seen:
            continue
        seen.add(user_id)
        user = db.query(User).filter(User.id == user_id).first()
        if not user or not getattr(user, "is_active", True):
            continue
        recipients.append(
            {
                "user_id": user.id,
                "email": (user.email or "").strip(),
                "phone": _normalize_phone(getattr(user, "phone_number", None)),
            }
        )
    return recipients


def _deliver_email(db, alert, subject: str, html_body: str, kind: str) -> int:
    settings = get_notification_settings(db)
    fallback_email = settings["fallback_email"].strip()
    recipients = _primary_recipients(db, alert, kind)

    attempted: set[str] = set()
    delivered = 0
    for recipient in recipients:
        email = recipient["email"]
        if not email or email.lower() in attempted:
            continue
        attempted.add(email.lower())
        if _with_retries(
            _send_email_resend,
            email,
            subject,
            html_body,
            label=f"email to user {recipient['user_id']}",
            alert_id=alert.id,
        ):
            delivered += 1

    if delivered == 0 and fallback_email and fallback_email.lower() not in attempted:
        if _with_retries(
            _send_email_resend,
            fallback_email,
            subject,
            html_body,
            label="email to fallback contact",
            alert_id=alert.id,
        ):
            delivered += 1
    return delivered


def _deliver_sms(db, alert, sms_text: str, kind: str) -> int:
    settings = get_notification_settings(db)
    provider = settings["sms_provider"]
    if provider == "none":
        logger.info("CRISIS delivery: SMS skipped for alert %s (sms_provider is none).", alert.id)
        return 0

    fallback_phone = _normalize_phone(settings["fallback_phone"])
    recipients = _primary_recipients(db, alert, kind)

    attempted: set[str] = set()
    delivered = 0
    for recipient in recipients:
        phone = recipient["phone"]
        if not phone or phone in attempted:
            continue
        attempted.add(phone)
        if _with_retries(
            _send_sms,
            provider,
            phone,
            sms_text,
            label=f"SMS ({provider}) to user {recipient['user_id']}",
            alert_id=alert.id,
        ):
            delivered += 1

    if delivered == 0 and fallback_phone and fallback_phone not in attempted:
        if _with_retries(
            _send_sms,
            provider,
            fallback_phone,
            sms_text,
            label=f"SMS ({provider}) to fallback contact",
            alert_id=alert.id,
        ):
            delivered += 1
    return delivered


def send_alert_notifications(db, alert, kind: str = "alert") -> dict:
    """Send email and SMS for an alert. Returns delivery counts.

    Failures are retried and logged. If no primary recipient receives a channel,
    the saved fallback contact is tried for that channel.
    """
    subject, html_body, sms_text = _build_message(alert, kind)
    result = {"email": 0, "sms": 0}
    try:
        result["email"] = _deliver_email(db, alert, subject, html_body, kind)
    except Exception as exc:
        logger.warning("CRISIS delivery: email delivery error for alert %s: %s", alert.id, exc)
    try:
        result["sms"] = _deliver_sms(db, alert, sms_text, kind)
    except Exception as exc:
        logger.warning("CRISIS delivery: SMS delivery error for alert %s: %s", alert.id, exc)
    logger.info(
        "CRISIS delivery: alert %s (%s) delivered email=%s sms=%s",
        alert.id,
        kind,
        result["email"],
        result["sms"],
    )
    return result


def send_payment_failure_alert(db, txn) -> bool:
    """Email admins when a pending payment is still unresolved after repeated checks.

    Uses ADMIN_EMAIL when set, then active admin emails, then the fallback
    contact. Returns True if at least one email was delivered.
    """
    reference = (
        getattr(txn, "provider_reference", None)
        or getattr(txn, "idempotency_key", None)
        or f"#{getattr(txn, 'id', '?')}"
    )
    amount = getattr(txn, "amount", 0)
    provider = getattr(txn, "provider", "") or "unknown"
    attempts = getattr(txn, "check_attempts", 0) or 0
    subject = f"Payment stuck: Ref {reference}"
    frontend_url = os.getenv("FRONTEND_URL", "").rstrip("/")
    dashboard_link = (
        f'<p><a href="{html.escape(frontend_url)}">Open the admin dashboard</a></p>'
        if frontend_url
        else ""
    )
    html_body = (
        "<h2>Afya Connect payment alert</h2>"
        f"<p>Payment transaction #{html.escape(str(getattr(txn, 'id', '?')))} has stayed "
        f"pending after {html.escape(str(attempts))} monitor checks.</p>"
        "<ul>"
        f"<li>Reference: {html.escape(str(reference))}</li>"
        f"<li>Provider: {html.escape(str(provider))}</li>"
        f"<li>Amount: KSh {html.escape(str(amount))}</li>"
        "</ul>"
        f"{dashboard_link}"
        "<p>Please check the payment in the provider dashboard and the admin "
        "dashboard.</p>"
    )

    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add_candidate(email: str | None, label: str) -> None:
        value = (email or "").strip()
        if value and value.lower() not in seen:
            seen.add(value.lower())
            candidates.append((value, label))

    add_candidate(os.getenv("ADMIN_EMAIL"), "email to ADMIN_EMAIL")
    for row in (
        db.query(User.email)
        .filter(User.user_type == "admin", User.is_active == True)  # noqa: E712
        .all()
    ):
        add_candidate(row[0], "email to admin")

    delivered = 0
    for email, label in candidates:
        if _with_payment_retries(
            _send_email_resend, email, subject, html_body, label=label, txn_id=txn.id
        ):
            delivered += 1

    if delivered == 0:
        fallback_email = get_notification_settings(db)["fallback_email"].strip()
        if fallback_email and fallback_email.lower() not in seen:
            if _with_payment_retries(
                _send_email_resend,
                fallback_email,
                subject,
                html_body,
                label="email to fallback contact",
                txn_id=txn.id,
            ):
                delivered += 1

    logger.info(
        "MAFO delivery: payment failure alert for transaction %s delivered email=%s",
        getattr(txn, "id", "?"),
        delivered,
    )
    return delivered > 0


def _with_payment_retries(send_fn, *args, label: str, txn_id: int) -> bool:
    attempts = len(RETRY_DELAYS) + 1
    for attempt in range(1, attempts + 1):
        try:
            send_fn(*args)
            return True
        except Exception as exc:
            logger.warning(
                "MAFO delivery: %s failed for transaction %s (attempt %s/%s): %s",
                label,
                txn_id,
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                time.sleep(RETRY_DELAYS[attempt - 1])
    return False
