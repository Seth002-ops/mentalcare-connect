# backend/services/payment_monitor.py
import atexit
import base64
import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request as URLRequest
from urllib.request import urlopen

from apscheduler.schedulers.background import BackgroundScheduler
from filelock import FileLock, Timeout

from crud import add_to_wallet, create_notification
from database import SessionLocal
from models import PaymentTransaction, SessionBooking

logger = logging.getLogger(__name__)

# Shared by every worker process on the same host (Render runs workers in one container).
LOCK_FILE = os.path.join(tempfile.gettempdir(), "mafo_payment_monitor.lock")

PLATFORM_COMMISSION_RATE = 0.15
PROVIDER_TIMEOUT_SECONDS = 15

_scan_lock = threading.Lock()
_start_guard = threading.Lock()
_scheduler = None
_leader_lock = None


def _try_acquire_leader_lock() -> bool:
    """Let only one worker process hold the scheduler lock."""
    global _leader_lock
    if _leader_lock is not None:
        return True
    lock = FileLock(LOCK_FILE)
    try:
        lock.acquire(timeout=0)
    except Timeout:
        return False
    _leader_lock = lock
    return True


def _release_leader_lock() -> None:
    global _leader_lock
    lock = _leader_lock
    _leader_lock = None
    if lock is not None:
        try:
            lock.release()
        except Exception as exc:
            logger.debug("MAFO: could not release leader lock: %s", exc)


atexit.register(_release_leader_lock)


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


def check_stuck_payments():
    """
    Scans for pending transactions older than 5 minutes.
    Asks Paystack or Daraja for the real status and updates the row.
    """
    if not _scan_lock.acquire(blocking=False):
        logger.debug("MAFO: previous scan still running; skipping this run.")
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
                except Exception as exc:
                    db.rollback()
                    logger.error("❌ Error checking payment %s: %s", txn.id, exc)
                    continue

                if status is None:
                    logger.info("   - Payment %s is still pending at the provider.", txn.id)
                    continue

                try:
                    _reconcile_transaction(db, txn, status)
                except Exception as exc:
                    db.rollback()
                    logger.error("❌ Error reconciling payment %s: %s", txn.id, exc)
        else:
            logger.debug("✅ All payments healthy.")

    except Exception as e:
        logger.error(f"❌ Error during payment monitoring: {e}")
    finally:
        db.close()
        _scan_lock.release()


def start_scheduler():
    """Initializes and starts the background scheduler in one worker only."""
    global _scheduler

    with _start_guard:
        if _scheduler is not None and _scheduler.running:
            return _scheduler

        if not _try_acquire_leader_lock():
            logger.info("MAFO: another worker process already runs the monitor; skipping start.")
            return None

        scheduler = BackgroundScheduler()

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
            _release_leader_lock()
        except Exception:
            _release_leader_lock()
            raise

        return _scheduler


def stop_scheduler(scheduler=None):
    """Stops the scheduler and releases the leader lock."""
    global _scheduler
    target = scheduler or _scheduler
    if target is not None and target.running:
        try:
            target.shutdown(wait=False)
        except Exception as exc:
            logger.warning("MAFO: could not stop scheduler cleanly: %s", exc)
    if target is _scheduler:
        _scheduler = None
    _release_leader_lock()
