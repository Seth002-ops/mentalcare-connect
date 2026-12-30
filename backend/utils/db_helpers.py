"""Database helper utilities - extracted from main.py to avoid duplication"""
import logging

from sqlalchemy import inspect, text

from database import engine
from models import Base

logger = logging.getLogger(__name__)


def add_column_if_missing(table_name: str, column_name: str, column_type: str):
    """Safely adds a column to an existing SQLite table if it doesn't exist."""
    try:
        insp = inspect(engine)
        if table_name not in insp.get_table_names():
            return

        existing_columns = [col["name"] for col in insp.get_columns(table_name)]

        if column_name not in existing_columns:
            with engine.begin() as conn:
                conn.execute(
                    text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
                )
            logger.info(f"Added column {column_name} to table {table_name}")
        else:
            logger.debug(f"Column '{column_name}' already exists in '{table_name}'")
    except Exception as exc:
        logger.warning(f"Migration check failed for {table_name}.{column_name}: {exc}")


def get_table_columns(model) -> set:
    """Get column names for a SQLAlchemy model."""
    try:
        return {column.name for column in model.__table__.columns}
    except Exception:
        return set()


def create_with_columns(model, data: dict):
    """Create model instance with only valid columns from data."""
    cols = get_table_columns(model)
    filtered = {}

    for key, value in data.items():
        if key in cols:
            filtered[key] = value

    # Handle common column name mismatches
    if "client_id" in data and "client_id" not in cols and "user_id" in cols:
        filtered["user_id"] = data["client_id"]

    if "rage_room_id" in data and "rage_room_id" not in cols and "room_id" in cols:
        filtered["room_id"] = data["rage_room_id"]

    return model(**filtered)


def ensure_schema():
    """Run all schema migrations. Call this during app startup."""
    # platform_config columns
    add_column_if_missing("platform_config", "key", "TEXT")
    add_column_if_missing("platform_config", "value", "TEXT")
    add_column_if_missing("platform_config", "updated_by", "INTEGER")
    add_column_if_missing("platform_config", "updated_at", "DATETIME")

    # Existing migrations
    add_column_if_missing("rage_rooms", "image_url", "TEXT")
    add_column_if_missing("session_bookings", "video_room_id", "TEXT")
    add_column_if_missing("session_bookings", "duration_minutes", "INTEGER DEFAULT 60")
    add_column_if_missing("session_bookings", "notes", "TEXT")
    add_column_if_missing("session_bookings", "updated_at", "TIMESTAMP")
    add_column_if_missing("session_bookings", "mpesa_checkout_id", "TEXT")
    add_column_if_missing("rage_room_packages", "student_price", "FLOAT")

    add_column_if_missing("rage_room_bookings", "signer_name", "TEXT")
    add_column_if_missing("rage_room_bookings", "signer_id_number", "TEXT")
    add_column_if_missing("rage_room_bookings", "is_student_rate", "BOOLEAN DEFAULT 0")
    add_column_if_missing("rage_room_bookings", "waiver_signed_at", "DATETIME")

    # Phase 9: Smart Payments Migrations
    add_column_if_missing("users", "free_sessions_total", "INTEGER DEFAULT 3")
    add_column_if_missing("users", "free_sessions_used", "INTEGER DEFAULT 0")

    # Trust Badges / Therapist Profile Columns
    add_column_if_missing("users", "bio", "TEXT")
    add_column_if_missing("users", "license_body", "TEXT")
    add_column_if_missing("users", "is_verified", "BOOLEAN DEFAULT FALSE")

    add_column_if_missing("users", "terms_accepted", "BOOLEAN DEFAULT FALSE")
    add_column_if_missing("users", "terms_accepted_at", "TIMESTAMP")
    add_column_if_missing("users", "verification_status", "TEXT DEFAULT 'incomplete'")
    add_column_if_missing("users", "specializations", "TEXT")
    add_column_if_missing("users", "experience_years", "INTEGER")
    add_column_if_missing("users", "hourly_rate", "INTEGER")
    add_column_if_missing("users", "license_number", "TEXT")
    add_column_if_missing("users", "license_document_path", "TEXT")
    add_column_if_missing("users", "profile_photo_url", "TEXT")
    add_column_if_missing("users", "phone_number", "TEXT")
    add_column_if_missing("users", "university_id", "INTEGER")
    add_column_if_missing("users", "is_verified_student", "BOOLEAN DEFAULT FALSE")
    add_column_if_missing("users", "is_active", "BOOLEAN DEFAULT TRUE")

    add_column_if_missing("universities", "sponsored_sessions_pool", "INTEGER DEFAULT 0")
    add_column_if_missing("universities", "sponsored_sessions_used", "INTEGER DEFAULT 0")

    add_column_if_missing("universities", "email_domain", "TEXT DEFAULT ''")
    add_column_if_missing("universities", "subscription_tier", "TEXT DEFAULT 'starter'")
    add_column_if_missing("universities", "subscription_expires", "TIMESTAMP")
    add_column_if_missing("universities", "rage_room_credit_pool", "INTEGER DEFAULT 0")

    add_column_if_missing("session_bookings", "payment_mode", "TEXT DEFAULT 'paid'")

    # Email verification tokens: legacy/missing columns
    add_column_if_missing("email_verification_tokens", "used", "BOOLEAN DEFAULT FALSE")
    add_column_if_missing("email_verification_tokens", "created_at", "TIMESTAMP")

    # Crisis alerts: escalation timestamp
    add_column_if_missing("alerts", "escalated_at", "TIMESTAMP")

    # Crisis alerts: triage fields
    add_column_if_missing("alerts", "assigned_to", "INTEGER")
    add_column_if_missing("alerts", "resolution_notes", "TEXT")
    add_column_if_missing("alerts", "is_false_positive", "BOOLEAN DEFAULT FALSE")
    add_column_if_missing("alerts", "resolved_at", "TIMESTAMP")

    # Payment transactions: failure alert tracking
    add_column_if_missing("payment_transactions", "check_attempts", "INTEGER DEFAULT 0")
    add_column_if_missing("payment_transactions", "failure_alert_sent_at", "TIMESTAMP")

    # Seed Global Config (Tasting Mode Toggle)
    from database import SessionLocal
    from models import PlatformConfig

    temp_db = SessionLocal()
    try:
        config = temp_db.query(PlatformConfig).filter(PlatformConfig.key == "payments_enabled").first()
        if not config:
            new_config = PlatformConfig(key="payments_enabled", value="false")
            temp_db.add(new_config)
            temp_db.commit()
            logger.info(" Seeded default platform config: payments_enabled=false")
        else:
            logger.info(f"Config 'payments_enabled' already exists (Value: {config.value})")
    except Exception as e:
        logger.error(f"Failed to seed config: {e}")
        temp_db.rollback()
    finally:
        temp_db.close()

    logger.info(" Schema Migrations Applied Successfully")


def create_all_tables():
    """Create all tables defined in models."""
    Base.metadata.create_all(bind=engine)