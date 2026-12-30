# backend/services/scheduler_lock.py
"""Database-backed lease locks shared by all app instances.

A lease row lives in the ``scheduler_locks`` table, so it works across
separate Render instances, not only across processes on one machine.
Each lock has an owner and an expiry time. A heartbeat thread extends the
expiry while the owner is alive. If the owner dies, the lease expires and
another instance can take it over.
"""
import logging
import os
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from database import Base, SessionLocal, engine
from models import SchedulerLock

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 600
DEFAULT_HEARTBEAT_SECONDS = 120

_table_ready = False
_table_guard = threading.Lock()


def _ensure_table() -> None:
    """Create the lock table if it does not exist yet."""
    global _table_ready
    if _table_ready:
        return
    with _table_guard:
        if _table_ready:
            return
        try:
            Base.metadata.create_all(
                bind=engine,
                tables=[SchedulerLock.__table__],
                checkfirst=True,
            )
            _table_ready = True
        except Exception as exc:
            logger.warning("SCHEDULER LOCK: could not ensure lock table: %s", exc)


def instance_id() -> str:
    """Return a unique id for this process instance."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def acquire_lease(name: str, owner_id: str, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> bool:
    """Try to take the named lease. Returns True only for the single winner."""
    _ensure_table()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=ttl_seconds)
    db = SessionLocal()
    try:
        row = db.query(SchedulerLock).filter(SchedulerLock.name == name).first()
        if row is None:
            try:
                db.add(
                    SchedulerLock(
                        name=name,
                        owner_id=owner_id,
                        acquired_at=now,
                        expires_at=expires_at,
                    )
                )
                db.commit()
                return True
            except IntegrityError:
                # Another instance inserted the row first.
                db.rollback()
                return False

        updated = (
            db.query(SchedulerLock)
            .filter(
                SchedulerLock.name == name,
                or_(
                    SchedulerLock.owner_id == owner_id,
                    SchedulerLock.expires_at < now,
                ),
            )
            .update(
                {
                    "owner_id": owner_id,
                    "expires_at": expires_at,
                },
                synchronize_session=False,
            )
        )
        db.commit()
        return updated == 1
    except Exception as exc:
        db.rollback()
        logger.warning("SCHEDULER LOCK: acquire failed for %s: %s", name, exc)
        return False
    finally:
        db.close()


def refresh_lease(name: str, owner_id: str, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> bool:
    """Extend a lease this owner still holds. Returns False if it was lost."""
    _ensure_table()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=ttl_seconds)
    db = SessionLocal()
    try:
        updated = (
            db.query(SchedulerLock)
            .filter(
                SchedulerLock.name == name,
                SchedulerLock.owner_id == owner_id,
            )
            .update({"expires_at": expires_at}, synchronize_session=False)
        )
        db.commit()
        return updated == 1
    except Exception as exc:
        db.rollback()
        logger.warning("SCHEDULER LOCK: refresh failed for %s: %s", name, exc)
        return False
    finally:
        db.close()


def release_lease(name: str, owner_id: str) -> None:
    """Delete the lease if this owner still holds it."""
    _ensure_table()
    db = SessionLocal()
    try:
        db.query(SchedulerLock).filter(
            SchedulerLock.name == name,
            SchedulerLock.owner_id == owner_id,
        ).delete(synchronize_session=False)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.warning("SCHEDULER LOCK: release failed for %s: %s", name, exc)
    finally:
        db.close()


class DatabaseLease:
    """A named lease held by one instance, kept alive by a heartbeat thread."""

    def __init__(
        self,
        name: str,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        heartbeat_seconds: float | None = None,
        owner_id: str | None = None,
    ):
        self.name = name
        self.owner_id = owner_id or instance_id()
        self.ttl_seconds = max(1, int(ttl_seconds))
        if heartbeat_seconds is None:
            heartbeat_seconds = min(DEFAULT_HEARTBEAT_SECONDS, self.ttl_seconds / 3)
        self.heartbeat_seconds = max(0.05, float(heartbeat_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._held = False

    @property
    def held(self) -> bool:
        return self._held

    def acquire(self) -> bool:
        if self._held:
            return True
        if not acquire_lease(self.name, self.owner_id, self.ttl_seconds):
            return False
        self._held = True
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._heartbeat,
            name=f"scheduler-lease-{self.name}",
            daemon=True,
        )
        self._thread.start()
        return True

    def _heartbeat(self) -> None:
        while not self._stop.wait(self.heartbeat_seconds):
            if not refresh_lease(self.name, self.owner_id, self.ttl_seconds):
                logger.warning(
                    "SCHEDULER LOCK: lost lease %s for owner %s",
                    self.name,
                    self.owner_id,
                )
                self._held = False
                return

    def release(self) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)
        if self._held:
            release_lease(self.name, self.owner_id)
            self._held = False
