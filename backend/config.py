import base64
import os
import secrets

from cryptography.fernet import Fernet


def _load_env_file(path: str = ".env") -> None:
    """Load KEY=VALUE entries from .env without an extra dependency."""
    try:
        with open(path, encoding="utf-8") as env_file:
            for line in env_file:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
    except OSError:
        pass


_load_env_file()


class Settings:
    SECRET_KEY = os.getenv("SECRET_KEY")
    ALGORITHM = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES = 1440  # 24 hours

    RESEND_API_KEY: str | None = os.getenv("RESEND_API_KEY")
    RESEND_FROM_EMAIL: str = os.getenv("RESEND_FROM_EMAIL", "Afya Connect <onboarding@resend.dev>")
    FRONTEND_URL: str = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")

    SQLALCHEMY_DATABASE_URL = os.getenv("SQLALCHEMY_DATABASE_URL", "sqlite:///./afya_care.db")
    BACKEND_CORS_ORIGINS = [origin.strip() for origin in os.getenv("BACKEND_CORS_ORIGINS", "http://localhost:3000").split(",") if origin.strip()]

    ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")
    if ENCRYPTION_KEY:
        if isinstance(ENCRYPTION_KEY, str):
            ENCRYPTION_KEY = ENCRYPTION_KEY.encode()
        try:
            Fernet(ENCRYPTION_KEY)
        except Exception as exc:
            raise ValueError("ENCRYPTION_KEY must be a valid Fernet key") from exc
    else:
        ENCRYPTION_KEY = Fernet.generate_key()
        print("WARNING: ENCRYPTION_KEY is not set. A transient key was generated. Set ENCRYPTION_KEY in the environment for persistent encryption.")

    if not SECRET_KEY:
        SECRET_KEY = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
        print("WARNING: SECRET_KEY is not set. A transient secret was generated. Set SECRET_KEY in the environment for persistent authentication.")

    PROJECT_NAME = "Afya Care Connect API"

    # Disable Swagger/ReDoc/OpenAPI unless explicitly running in debug mode.
    DEBUG = os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")

    # ==========================================
    # FEATURE FLAGS - Control features without deleting code
    # Flip any flag to True/False to enable/disable a feature
    # ==========================================
    FEATURE_FLAGS = {
        "payments_enabled": True,        # Simulated M-Pesa checkout (no live Daraja yet)
        "ai_mood_insights": True,        # AI weekly mood analysis for clients
        "smart_booking": True,           # One-click therapist booking
        "sponsored_sessions": True,      # Platform-funded free sessions
        "rage_rooms_enabled": True,      # Rage room feature
        "university_tier": True,         # University student features
    }
settings = Settings()