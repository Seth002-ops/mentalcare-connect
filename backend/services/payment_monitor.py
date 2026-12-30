# backend/services/payment_monitor.py
import base64
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request as URLRequest
from urllib.request import urlopen

from apscheduler.events import EVENT_JOB_ERROR
from apscheduler.schedulers.background import BackgroundScheduler

from crud import add_to_wallet, create_notification
from database import SessionLocal
from models import PaymentTransaction, SessionBooking
from services.alert_notifications import send_payment_failure_alert
from services.scheduler_lock import DatabaseLease

logger = logging.getLogger(__name__)

PLATFORM_COMMISSION_RATE = 0.15
PROVIDER_TIMEOUT_SECONDS = 15
PAYMENT_FAILURE_ATTEMPTS = 3

# Database lease shared by all app instances (Render instances included).
PAYMENT_SCAN_LOCK_NAME = "mafo_payment_scan"
PAYMENT_SCAN_LEASE_SECONDS = 600

_scan_lock = threading.Lock()
_start_guard = threading.Lock()
_scheduler = None


def _env(*names: str, default: str | None = None) -> str | None:
    """Return the first non-empty environment variable from names."""
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return default


def _reference_for(txn) -> str | None:
    """Provider reference, falling back to the idempotency key suffix."""
    ref = getattr(txn, "provider_reference", None)
    if ref:
        return str(ref)
    key = getattr(txn, "idempotency_key", None) or ""
    if ":" in key:
        suffix = key.split(":", 1)[1]
        if suffix and suffix != "unknown":
            return suffix
    return None


def _paystack_status(reference: str) -> str | None:
    """Ask Paystack for the transaction state. Returns success, failed or None (still pending)."""
    secret = os.getenv("PAYSTACK_SECRET_KEY")
    if not secret:
        logger.warning("MAFO: PAYSTACK_SECRET_KEY is not set; cannot verify %s", reference)
        return None

    url = f"https://api.paystack.co/transaction/verify/{quote(reference, safe='')}"
    request = URLRequest(
        url,
        headers={"Authorization": f"Bearer {secret}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urlopen(request, timeout=PROVIDER_TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        logger.warning("MAFO: Paystack verify failed for %s: HTTP %s", reference, exc.code)
        return None
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("MAFO: Paystack verify failed for %s: %s", reference, exc)
        return None

    if not body.get("status"):
        logger.warning(
            "MAFO: Paystack verify rejected for %s: %s",
            reference,
            body.get("message"),
        )
        return None

    data = body.get("data") or {}
    provider_state = str(data.get("status") or "").lower()

    if provider_state == "success":
        return "success"
    if provider_state in {"failed", "abandoned", "reversed"}:
        return "failed"
    if provider_state in {"pending", "ongoing", "processing", "queued"}:
        return None

    logger.warning(
        "MAFO: Paystack verify returned unknown state '%s' for %s",
        provider_state,
        reference,
    )
    return None


def _daraja_status(checkout_id: str) -> str | None:
    """Query a Daraja STK push. Returns success, failed or None (still pending)."""
    consumer_key = _env("MPESA_CONSUMER_KEY", "DARAJA_CONSUMER_KEY")
    consumer_secret = _env("MPESA_CONSUMER_SECRET", "DARAJA_CONSUMER_SECRET")
    shortcode = _env("MPESA_SHORTCODE", "DARAJA_SHORTCODE")
    passkey = _env("MPESA_PASSKEY", "DARAJA_PASSKEY")
    if not all((consumer_key, consumer_secret, shortcode, passkey)):
        logger.warning(
            "MAFO: M-Pesa Daraja credentials are not configured; cannot query %s",
            checkout_id,
        )
        return None

    environment = (_env("MPESA_ENVIRONMENT", "ENVIRONMENT", default="production") or "").lower()
    api_root = (
        "https://sandbox.safaricom.co.ke"
        if environment == "sandbox"
        else "https://api.safaricom.co.ke"
    )

    def read_json(url: str, headers: dict, payload: dict | None = None) -> dict:
        if payload is None:
            request = URLRequest(url, headers=headers, method="GET")
        else:
            request = URLRequest(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", **headers},
                method="POST",
            )
        with urlopen(request, timeout=PROVIDER_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        credentials = base64.b64encode(
            f"{consumer_key}:{consumer_secret}".encode("utf-8")
        ).decode("ascii")
        token_body = read_json(
            f"{api_root}/oauth/v1/generate?grant_type=client_credentials",
            {"Authorization": f"Basic {credentials}"},
        )
        access_token = token_body.get("access_token")
        if not access_token:
            logger.warning("MAFO: Daraja authorization failed for %s", checkout_id)
            return None

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        password = base64.b64encode(
            f"{shortcode}{passkey}{timestamp}".encode("utf-8")
        ).decode("ascii")
        body = read_json(
            f"{api_root}/mpesa/stkpushquery/v1/query",
            {"Authorization": f"Bearer {access_token}"},
            {
                "BusinessShortCode": shortcode,
                "Password": password,
                "Timestamp": timestamp,
                "CheckoutRequestID": checkout_id,
            },
        )
    except HTTPError as exc:
        logger.warning("MAFO: Daraja query failed for %s: HTTP %s", checkout_id, exc.code)
        return None
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("MAFO: Daraja query failed for %s: %s", checkout_id, exc)
        return None

    result_code = body.get("ResultCode")
    if result_code is not None:
        if str(result_code) == "0":
            return "success"
        logger.info(
            "MAFO: Daraja query for %s returned ResultCode %s (%s)",
            checkout_id,
            result_code,
            body.get("ResultDesc"),
        )
        return "failed"

    error_code = str(body.get("errorCode") or "")
    if error_code == "500.001.1001":
        # Safaricom says the transaction is still being processed.
        return None

    if str(body.get("ResponseCode")) == "0":
        # Query accepted; the final result still waits for the callback.
        return None

    logger.warning(
        "MAFO: Daraja query for %s returned no result: %s",
        checkout_id,
        body.get("errorMessage") or body.get("ResponseDescription") or body,
    )
    return None


def _provider_status(txn) -> str | None:
    provider = str(getattr(txn, "provider", "") or "").lower()
    reference = _reference_for(txn)
    if not reference:
        logger.warning("MAFO: payment %s has no provider reference; leaving pending", txn.id)
        return None

    if provider == "paystack":
        return _paystack_status(reference)
    if provider in {"daraja", "mpesa", "m-pesa"}:
        return _daraja_status(reference)

    logger.warning("MAFO: unsupported provider '%s' for payment %s", provider, txn.id)
    return None


def _apply_success_to_booking(db, booking) -> None:
    if booking is None or booking.payment_status == "completed":
        return
    amount = float(booking.amount or 0)
    platform_fee = int(amount * PLATFORM_COMMISSION_RATE)
    therapist_earning = amount - platform_fee
    booking.payment_status = "completed"
    booking.status = "confirmed"
    booking.platform_fee = platform_fee
    booking.therapist_earning = therapist_earning
    db.commit()
    try:
        add_to_wallet(db, booking.therapist_id, therapist_earning)
    except Exception:
        logger.exception("MAFO: wallet credit failed for booking %s", booking.id)
    try:
        create_notification(
            db,
            user_id=booking.client_id,
            message=f"Payment of KSh {amount} confirmed.",
            type="payment",
        )
        create_notification(
            db,
            user_id=booking.therapist_id,
            message=f"Earning added: KSh {therapist_earning}",
            type="payment",
        )
    except Exception:
        logger.exception("MAFO: payment notification failed for booking %s", booking.id)


def _reconcile_transaction(db, txn, status: str) -> None:
    txn.status = status
    txn.updated_at = datetime.now(timezone.utc)

    booking = None
    if status == "success":
        if txn.booking_id:
            booking = db.query(SessionBooking).filter(
                SessionBooking.id == txn.booking_id
            ).first()
        if booking is None and txn.provider_reference:
            booking = db.query(SessionBooking).filter(
                SessionBooking.mpesa_checkout_id == txn.provider_reference
            ).first()
            if booking is not None:
                txn.booking_id = booking.id
                if txn.user_id is None:
                    txn.user_id = booking.client_id

    db.commit()
    logger.info(
        "MAFO: payment %s (%s) reconciled to %s",
        txn.id,
        txn.provider,
        status,
    )

    if booking is not None:
        _apply_success_to_booking(db, booking)


def _record_pending_attempt(db, txn) -> None:
    """Count a check that ended with no final status. Alert admins after 3 attempts."""
    try:
        txn.check_attempts = int(getattr(txn, "check_attempts", 0) or 0) + 1
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("MAFO: could not update attempt count for payment %s", txn.id)
        return

    if (
        txn.check_attempts >= PAYMENT_FAILURE_ATTEMPTS
        and getattr(txn, "failure_alert_sent_at", None) is None
    ):
        try:
            sent = send_payment_failure_alert(db, txn)
        except Exception:
            logger.exception(
                "MAFO: payment failure alert crashed for transaction %s", txn.id
            )
            return
        if sent:
            try:
                txn.failure_alert_sent_at = datetime.now(timezone.utc)
                db.commit()
                logger.warning(
                    "MAFO: payment %s still pending after %s checks; admin alerted.",
                    txn.id,
                    txn.check_attempts,
                )
            except Exception:
                db.rollback()
                logger.exception(
                    "MAFO: could not mark failure alert sent for payment %s", txn.id
                )


def check_stuck_payments():
    """
    Scans for pending transactions older than 5 minutes.
    Asks Paystack or Daraja for the real status and updates the row.
    """
    if not _scan_lock.acquire(blocking=False):
        logger.debug("MAFO: previous scan still running; skipping this run.")
        return

    scan_lease = DatabaseLease(
        PAYMENT_SCAN_LOCK_NAME, ttl_seconds=PAYMENT_SCAN_LEASE_SECONDS
    )
    if not scan_lease.acquire():
        logger.info("MAFO: another instance is running the payment scan; skipping this run.")
        _scan_lock.release()
        return

    db = SessionLocal()
    try:
        cutoff_time = datetime.now(timezone.utc) - timedelta(minutes=5)

        # Query stuck transactions
        stuck_txns = db.query(PaymentTransaction)\
            .filter(
                PaymentTransaction.status == 'pending',
                PaymentTransaction.created_at < cutoff_time
            )\
            .all()

        if stuck_txns:
            logger.warning(f"🚨 MAFO ALERT: Found {len(stuck_txns)} stuck payment(s).")
            for txn in stuck_txns:
                logger.info(
                    f"   - ID: {txn.id}, Ref: {txn.provider_reference}, Amount: {txn.amount}"
                )
                try:
                    status = _provider_status(txn)
                except Exception:
                    db.rollback()
                    logger.exception("❌ Error checking payment %s", txn.id)
                    _record_pending_attempt(db, txn)
                    continue

                if status is None:
                    logger.info("   - Payment %s is still pending at the provider.", txn.id)
                    _record_pending_attempt(db, txn)
                    continue

                try:
                    _reconcile_transaction(db, txn, status)
                except Exception:
                    db.rollback()
                    logger.exception("❌ Error reconciling payment %s", txn.id)
        else:
            logger.debug("✅ All payments healthy.")

    except Exception:
        logger.exception("❌ Error during payment monitoring")
    finally:
        db.close()
        scan_lease.release()
        _scan_lock.release()


def _on_job_error(event) -> None:
    exc = getattr(event, "exception", None)
    job_id = getattr(event, "job_id", "?")
    if exc is not None:
        logger.error(
            "MAFO scheduler job %s failed: %s",
            job_id,
            exc,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
    else:
        logger.error("MAFO scheduler job %s failed", job_id)


def is_scheduler_running() -> bool:
    """Return True when this process has a running payment scheduler."""
    return bool(_scheduler is not None and _scheduler.running)


def start_scheduler():
    """Start the background scheduler. Each run takes a database lease."""
    global _scheduler

    with _start_guard:
        if _scheduler is not None and _scheduler.running:
            return _scheduler

        scheduler = BackgroundScheduler()
        scheduler.add_listener(_on_job_error, EVENT_JOB_ERROR)

        # Run every 5 minutes, and once on startup so a restart triggers a scan
        scheduler.add_job(
            check_stuck_payments,
            'interval',
            minutes=5,
            id='mafo_payment_check',
            next_run_time=datetime.now(timezone.utc),
            max_instances=1,
            coalesce=True,
        )

        try:
            scheduler.start()
            _scheduler = scheduler
            logger.info("🟢 MAFO Payment Monitor Started.")
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()
        except Exception:
            raise

        return _scheduler


def stop_scheduler(scheduler=None):
    """Stops the scheduler."""
    global _scheduler
    target = scheduler or _scheduler
    if target is not None and target.running:
        try:
            target.shutdown(wait=False)
        except Exception as exc:
            logger.warning("MAFO: could not stop scheduler cleanly: %s", exc)
    if target is _scheduler:
        _scheduler = None
