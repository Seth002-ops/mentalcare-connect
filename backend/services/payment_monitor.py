# backend/services/payment_monitor.py
import atexit
import logging
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from filelock import FileLock, Timeout

from database import SessionLocal
from models import PaymentTransaction

logger = logging.getLogger(__name__)

# Shared by every worker process on the same host (Render runs workers in one container).
LOCK_FILE = os.path.join(tempfile.gettempdir(), "mafo_payment_monitor.lock")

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
        except Exception:
            pass


atexit.register(_release_leader_lock)


def check_stuck_payments():
    """
    Scans for pending transactions older than 5 minutes.
    In MVP, this logs them. Later, it will trigger reconciliation APIs.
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
                logger.info(f"   - ID: {txn.id}, Ref: {txn.provider_reference}, Amount: {txn.amount}")
                # TODO: Add logic to call Paystack/Daraja API here later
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
        except Exception:
            pass
    if target is _scheduler:
        _scheduler = None
    _release_leader_lock()
