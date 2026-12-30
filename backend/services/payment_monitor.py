"""MAFO Payment Monitoring Agent.

Background job that scans for stuck pending payment transactions
(older than 5 minutes) and attempts reconciliation via provider APIs.
Runs on a scheduler so the main API thread is not blocked.
"""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from database import SessionLocal

logger = logging.getLogger("mafo.payment_monitor")

STUCK_THRESHOLD_MINUTES = 5
SCAN_INTERVAL_MINUTES = 2


def _reconcile(db, row):
    """Attempt to reconcile a single stuck transaction via its provider.

    Provider-specific verification calls are placeholders; they log the
    action and leave the row pending if verification is unavailable.
    """
    tx_id = row.id
    provider = row.provider
    reference = row.provider_reference
    logger.info(
        "MAFO: reconciliation attempted for transaction %s (provider=%s, ref=%s)",
        tx_id,
        provider,
        reference,
    )
    # TODO: call provider verification API (Paystack verify, M-Pesa query).
    # On confirmed success, update status='success' and credit wallet.
    # On confirmed failure, update status='failed'.
    # Leave as 'pending' when the provider cannot be reached.


def scan_stuck_payments():
    """Scan for pending transactions older than the threshold and reconcile."""
    db = SessionLocal()
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=STUCK_THRESHOLD_MINUTES)
        rows = db.execute(
            text(
                "SELECT id, idempotency_key, provider, provider_reference, "
                "status, created_at FROM payment_transactions "
                "WHERE status = 'pending' AND created_at < :cutoff"
            ),
            {"cutoff": cutoff},
        ).fetchall()

        if not rows:
            logger.debug("MAFO: no stuck payments found")
            return

        logger.warning("MAFO: found %d stuck payment(s)", len(rows))
        for row in rows:
            try:
                _reconcile(db, row)
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception(
                    "MAFO: reconciliation error for transaction %s: %s", row.id, exc
                )
        db.commit()
    except Exception as exc:
        logger.exception("MAFO: scan failed: %s", exc)
        db.rollback()
    finally:
        db.close()


_scheduler = None


def start_payment_monitor():
    """Start the background scheduler. Safe to call multiple times."""
    global _scheduler
    try:
        from apscheduler.schedulers.background import BackgroundScheduler
    except ImportError:
        logger.warning("MAFO: apscheduler not installed; monitor disabled")
        return None

    if _scheduler is not None and _scheduler.running:
        return _scheduler

    _scheduler = BackgroundScheduler(daemon=True)
    _scheduler.add_job(
        scan_stuck_payments,
        "interval",
        minutes=SCAN_INTERVAL_MINUTES,
        id="mafo_payment_monitor",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    _scheduler.start()
    logger.info("MAFO: payment monitor started (interval=%dm)", SCAN_INTERVAL_MINUTES)
    return _scheduler


def stop_payment_monitor():
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("MAFO: payment monitor stopped")
    _scheduler = None
