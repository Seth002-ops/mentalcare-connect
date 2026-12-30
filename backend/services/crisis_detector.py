# backend/services/crisis_detector.py
"""Crisis Detection Agent.

Scans chat messages from the last hour for high-risk language and creates an
alert for each match. Raw message text is never written to logs or the alerts
table: only a SHA-256 hash and a masked excerpt are stored.
"""
import hashlib
import logging
import re
import threading
from datetime import datetime, timedelta, timezone

from apscheduler.events import EVENT_JOB_ERROR
from apscheduler.schedulers.background import BackgroundScheduler
from cryptography.fernet import InvalidToken

from crud import cipher_suite, create_notification
from database import SessionLocal
from models import CrisisAlert, Message, SessionBooking, User
from services.alert_notifications import send_alert_notifications
from services.scheduler_lock import DatabaseLease

logger = logging.getLogger(__name__)

# Database leases shared by all app instances (Render instances included).
CRISIS_SCAN_LOCK_NAME = "mafo_crisis_scan"
CRISIS_ESCALATION_LOCK_NAME = "mafo_crisis_escalation"
CRISIS_SCAN_LEASE_SECONDS = 600
CRISIS_ESCALATION_LEASE_SECONDS = 300

SCAN_WINDOW_MINUTES = 60
SCAN_INTERVAL_MINUTES = 5
ESCALATION_AFTER_HOURS = 3
ESCALATION_INTERVAL_MINUTES = 15
EXCERPT_MAX_LENGTH = 80
RISK_LEVEL = "high"

# Keyword groups. Patterns are matched case-insensitively on word boundaries
# to limit false positives (for example "kill time" does not match).
RISK_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "suicide": [
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\bsuicid(?:e|al)\b",
            r"\bkill\s+myself\b",
            r"\bend\s+my\s+life\b",
            r"\bend\s+it\s+all\b",
            r"\btake\s+my\s+life\b",
            r"\bwant\s+to\s+die\b",
            r"\bwanna\s+die\b",
            r"\bdon'?t\s+want\s+to\s+live\b",
            r"\bno\s+reason\s+to\s+live\b",
            r"\bbetter\s+off\s+dead\b",
            r"\bjump\s+off\b",
        )
    ],
    "self_harm": [
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\bself[\s-]?harm(?:ing)?\b",
            r"\bhurt\s+myself\b",
            r"\bcut(?:ting)?\s+myself\b",
            r"\bburn(?:ing)?\s+myself\b",
            r"\boverdos(?:e|ing)\b",
            r"\bstarve\s+myself\b",
        )
    ],
    "abuse": [
        re.compile(pattern, re.IGNORECASE)
        for pattern in (
            r"\babus(?:e|ed|ive)\b",
            r"\bbeat(?:s|ing)?\s+me\b",
            r"\bbeaten\b",
            r"\bhits?\s+me\b",
            r"\bhurts?\s+me\b",
            r"\bassault(?:ed)?\b",
            r"\brap(?:e|ed)\b",
            r"\bmolest(?:ed|ing)\b",
            r"\bharass(?:ed|ing|ment)\b",
            r"\bthreaten(?:s|ed|ing)?\s+me\b",
            r"\bkill\s+me\b",
        )
    ],
}

_scan_lock = threading.Lock()
_escalation_lock = threading.Lock()
_start_guard = threading.Lock()
_scheduler = None


def _mask_and_hash(text: str) -> tuple[set[str], str, str]:
    """Return risk categories, a masked excerpt and a SHA-256 hash of the text."""
    spans: list[tuple[int, int, str]] = []
    for category, patterns in RISK_PATTERNS.items():
        for pattern in patterns:
            for match in pattern.finditer(text):
                if match.end() > match.start():
                    spans.append((match.start(), match.end(), category))

    if not spans:
        return set(), "", ""

    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end, _ in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    parts: list[str] = []
    cursor = 0
    for start, end in merged:
        parts.append(text[cursor:start])
        parts.append("[REDACTED]")
        cursor = end
    parts.append(text[cursor:])
    masked = " ".join("".join(parts).split())

    if len(masked) > EXCERPT_MAX_LENGTH:
        masked = masked[: EXCERPT_MAX_LENGTH - 3].rstrip() + "..."

    categories = {category for _, _, category in spans}
    content_hash = hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()
    return categories, masked, content_hash


def _decrypt_message(message) -> str | None:
    raw = message.encrypted_content or ""
    if not raw:
        return None
    if not getattr(message, "is_encrypted", True):
        return raw
    try:
        return cipher_suite.decrypt(raw.encode("utf-8")).decode("utf-8", "replace")
    except (InvalidToken, ValueError, TypeError):
        return None


def _notify_alert(db, alert: CrisisAlert) -> None:
    """Create in-app notifications and send email/SMS to admins and the therapist."""
    target_ids: set[int] = {
        row[0] for row in db.query(User.id).filter(User.user_type == "admin").all()
    }
    if alert.therapist_id:
        target_ids.add(alert.therapist_id)

    delivered = 0
    for user_id in sorted(target_ids):
        try:
            create_notification(
                db,
                user_id=user_id,
                message=(
                    f"Crisis alert #{alert.id}: high-risk language was detected in a chat "
                    "message. Please review the alert and act now."
                ),
                type="crisis_alert",
            )
            delivered += 1
        except Exception as exc:
            db.rollback()
            logger.warning(
                "CRISIS: could not notify user %s for alert %s: %s", user_id, alert.id, exc
            )

    delivery = {"email": 0, "sms": 0}
    try:
        delivery = send_alert_notifications(db, alert, kind="alert")
    except Exception as exc:
        # Delivery failures are already logged by the delivery helper.
        logger.warning("CRISIS: external notification failed for alert %s: %s", alert.id, exc)

    try:
        alert.notified = delivered > 0 or delivery["email"] > 0 or delivery["sms"] > 0
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("CRISIS: could not mark alert %s as notified: %s", alert.id, exc)


def check_crisis_messages() -> int:
    """Scan chat messages from the last hour and create alerts for high-risk text."""
    if not _scan_lock.acquire(blocking=False):
        logger.debug("CRISIS: previous scan is still running; skipping this cycle.")
        return 0

    scan_lease = DatabaseLease(
        CRISIS_SCAN_LOCK_NAME, ttl_seconds=CRISIS_SCAN_LEASE_SECONDS
    )
    if not scan_lease.acquire():
        logger.info("CRISIS: another instance is running the scan; skipping this cycle.")
        _scan_lock.release()
        return 0

    db = SessionLocal()
    created = 0
    try:
        cutoff_time = datetime.now(timezone.utc) - timedelta(minutes=SCAN_WINDOW_MINUTES)
        recent_messages = (
            db.query(Message)
            .filter(Message.timestamp >= cutoff_time)
            .order_by(Message.id.asc())
            .all()
        )

        for message in recent_messages:
            try:
                already_alerted = (
                    db.query(CrisisAlert.id)
                    .filter(CrisisAlert.message_id == message.id)
                    .first()
                )
                if already_alerted:
                    continue

                text = _decrypt_message(message)
                if not text:
                    continue

                categories, masked_excerpt, content_hash = _mask_and_hash(text)
                if not categories:
                    continue

                booking = (
                    db.query(SessionBooking)
                    .filter(SessionBooking.id == message.room_id)
                    .first()
                )
                alert = CrisisAlert(
                    message_id=message.id,
                    room_id=message.room_id,
                    booking_id=booking.id if booking else None,
                    client_id=booking.client_id if booking else None,
                    therapist_id=booking.therapist_id if booking else None,
                    sender_type=message.sender_type,
                    risk_level=RISK_LEVEL,
                    categories=", ".join(sorted(categories)),
                    content_hash=content_hash,
                    masked_excerpt=masked_excerpt,
                    status="open",
                    notified=False,
                )
                db.add(alert)
                db.commit()
                db.refresh(alert)
                created += 1

                logger.warning(
                    "CRISIS ALERT: high-risk message detected (alert id %s, room %s, "
                    "categories: %s).",
                    alert.id,
                    alert.room_id,
                    alert.categories,
                )
                _notify_alert(db, alert)
            except Exception as exc:
                db.rollback()
                # Never log message text here.
                logger.error(
                    "CRISIS: failed to scan message %s: %s",
                    getattr(message, "id", "?"),
                    type(exc).__name__,
                )

        if created:
            logger.info("CRISIS: scan complete; %s new alert(s) created.", created)
        else:
            logger.debug("CRISIS: scan complete; no new high-risk messages.")
        return created
    except Exception:
        logger.exception("CRISIS: scan failed")
        return created
    finally:
        db.close()
        scan_lease.release()
        _scan_lock.release()


def check_escalations() -> int:
    """Escalate high-risk alerts that stay open for more than 3 hours.

    Escalation only references the alert ID and user ID. Message content is
    never included in escalation notifications or logs.
    """
    if not _escalation_lock.acquire(blocking=False):
        logger.debug("CRISIS: previous escalation check is still running; skipping this cycle.")
        return 0

    escalation_lease = DatabaseLease(
        CRISIS_ESCALATION_LOCK_NAME, ttl_seconds=CRISIS_ESCALATION_LEASE_SECONDS
    )
    if not escalation_lease.acquire():
        logger.info("CRISIS: another instance is running the escalation check; skipping this cycle.")
        _escalation_lock.release()
        return 0

    db = SessionLocal()
    escalated = 0
    try:
        cutoff_time = datetime.now(timezone.utc) - timedelta(hours=ESCALATION_AFTER_HOURS)
        overdue_alerts = (
            db.query(CrisisAlert)
            .filter(
                CrisisAlert.risk_level == RISK_LEVEL,
                CrisisAlert.status == "open",
                CrisisAlert.escalated_at.is_(None),
                CrisisAlert.created_at <= cutoff_time,
            )
            .order_by(CrisisAlert.id.asc())
            .all()
        )
        if not overdue_alerts:
            logger.debug("CRISIS: escalation check complete; no alerts need escalation.")
            return 0

        admin_ids = [
            row[0] for row in db.query(User.id).filter(User.user_type == "admin").all()
        ]

        for alert in overdue_alerts:
            try:
                alert.status = "escalated"
                alert.escalated_at = datetime.now(timezone.utc)
                db.commit()
                db.refresh(alert)
                escalated += 1

                logger.warning(
                    "CRISIS ESCALATION: alert %s (user ID %s) is still unacknowledged "
                    "after %s hours. Sending high-priority notifications.",
                    alert.id,
                    alert.client_id,
                    ESCALATION_AFTER_HOURS,
                )

                # In-app notification for admins. It references only the alert ID
                # and user ID, never message text.
                for admin_id in admin_ids:
                    try:
                        create_notification(
                            db,
                            user_id=admin_id,
                            message=(
                                f"ESCALATED: crisis alert #{alert.id} "
                                f"(user ID {alert.client_id}) is still unacknowledged "
                                f"after {ESCALATION_AFTER_HOURS} hours. Please act now."
                            ),
                            type="crisis_escalation",
                        )
                    except Exception as exc:
                        db.rollback()
                        logger.warning(
                            "CRISIS: could not notify admin %s about escalation %s: %s",
                            admin_id,
                            alert.id,
                            exc,
                        )

                try:
                    send_alert_notifications(db, alert, kind="escalation")
                except Exception as exc:
                    logger.warning(
                        "CRISIS: external escalation notification failed for alert %s: %s",
                        alert.id,
                        exc,
                    )
            except Exception as exc:
                db.rollback()
                logger.error(
                    "CRISIS: failed to escalate alert %s: %s",
                    getattr(alert, "id", "?"),
                    type(exc).__name__,
                )

        logger.info("CRISIS: escalation check complete; %s alert(s) escalated.", escalated)
        return escalated
    except Exception:
        logger.exception("CRISIS: escalation check failed")
        return escalated
    finally:
        db.close()
        escalation_lease.release()
        _escalation_lock.release()


def _on_job_error(event) -> None:
    exc = getattr(event, "exception", None)
    job_id = getattr(event, "job_id", "?")
    if exc is not None:
        logger.error(
            "CRISIS scheduler job %s failed: %s",
            job_id,
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
    else:
        logger.error("CRISIS scheduler job %s failed", job_id)


def is_scheduler_running() -> bool:
    """Return True when this process has a running crisis scheduler."""
    return bool(_scheduler is not None and _scheduler.running)


def start_crisis_scheduler():
    """Start the scanner scheduler. Each run takes a database lease."""
    global _scheduler

    with _start_guard:
        if _scheduler is not None and _scheduler.running:
            return _scheduler

        scheduler = BackgroundScheduler()
        scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)
        scheduler.add_job(
            check_crisis_messages,
            "interval",
            minutes=SCAN_INTERVAL_MINUTES,
            id="mafo_crisis_scan",
            next_run_time=datetime.now(timezone.utc),
            max_instances=1,
            coalesce=True,
        )
        scheduler.add_job(
            check_escalations,
            "interval",
            minutes=ESCALATION_INTERVAL_MINUTES,
            id="mafo_crisis_escalation",
            next_run_time=datetime.now(timezone.utc) + timedelta(seconds=30),
            max_instances=1,
            coalesce=True,
        )

        try:
            scheduler.start()
            _scheduler = scheduler
            logger.info("Crisis Scanner Active.")
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()
        except Exception:
            raise

        return _scheduler


def stop_crisis_scheduler(scheduler=None):
    """Stop the scanner scheduler."""
    global _scheduler
    target = scheduler or _scheduler
    if target is not None and target.running:
        try:
            target.shutdown(wait=False)
        except Exception as exc:
            logger.warning("CRISIS: could not stop scheduler cleanly: %s", exc)
    if target is _scheduler:
        _scheduler = None
