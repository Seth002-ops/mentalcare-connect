# backend/services/payment_monitor.py
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session
from models import PaymentTransaction
from database import SessionLocal
from apscheduler.schedulers.background import BackgroundScheduler

logger = logging.getLogger(__name__)

def check_stuck_payments():
    """
    Scans for pending transactions older than 5 minutes.
    In MVP, this logs them. Later, it will trigger reconciliation APIs.
    """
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
                reference = getattr(txn, "external_ref", None) or getattr(txn, "provider_reference", None)
                logger.info(f"   - ID: {txn.id}, Ref: {reference}, Amount: {txn.amount}")
                # TODO: Add logic to call Paystack/Daraja API here later
        else:
            logger.debug("✅ All payments healthy.")

    except Exception as e:
        logger.error(f"❌ Error during payment monitoring: {e}")
    finally:
        db.close()

def start_scheduler():
    """Initializes and starts the background scheduler."""
    scheduler = BackgroundScheduler()

    # Run every 5 minutes, and once on startup so a restart triggers a scan
    scheduler.add_job(
        check_stuck_payments,
        'interval',
        minutes=5,
        id='mafo_payment_check',
        next_run_time=datetime.now(timezone.utc),
    )

    try:
        scheduler.start()
        logger.info("🟢 MAFO Payment Monitor Started.")
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()

    return scheduler
