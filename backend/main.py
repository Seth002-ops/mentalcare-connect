import csv
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import shutil
import smtplib
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from importlib import import_module

import uvicorn
from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from jose import jwt
from jose.exceptions import JWTError
from openai import AsyncOpenAI
from pydantic import BaseModel
from sqlalchemy import func, text
from sqlalchemy.orm import Session, joinedload, selectinload

from cache_service import delete_cache, get_cache, set_cache
from redis_client import is_redis_available

try:
    from slowapi import Limiter, _rate_limit_exceeded_handler
    from slowapi.errors import RateLimitExceeded
    from slowapi.util import get_remote_address
except ImportError:  # pragma: no cover - dependency may be unavailable in local dev
    class RateLimitExceeded(Exception):
        pass

    def _rate_limit_exceeded_handler(request: Request, exc: Exception):
        return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded"})

    def get_remote_address(request: Request):
        return request.client.host if request.client else "unknown"

    class Limiter:
        def __init__(self, key_func=None, *args, **kwargs):
            self.key_func = key_func

        def limit(self, *args, **kwargs):
            def decorator(func):
                return func
            return decorator

load_dotenv()

from database import Base, SessionLocal, engine, get_db
from models import (
    AiChatMessage,
    EmailVerificationToken,
    MoodEntry,
    PasswordResetToken,
    PeerCircle,
    PeerCircleMember,
    PeerCircleMessage,
    PeerCircleTraining,
    PlatformConfig,
    PlatformWithdrawal,
    RageRoom,
    RageRoomBooking,
    RageRoomPackage,
    Review,
    SessionBooking,
    SessionNote,
    TherapistAvailability,
    University,
    User,
)
from sanitize import sanitize_text
from university_catalog import KENYAN_UNIVERSITY_DOMAINS

# Optional models. If these do not exist yet, the app will still import.
try:
    from models import Notification
except ImportError:
    Notification = None

try:
    from models import Wallet
except ImportError:
    Wallet = None

try:
    from models import PaymentTransaction, PaymentWebhookEvent
except ImportError:
    PaymentTransaction = None
    PaymentWebhookEvent = None

try:
    from models import CrisisAlert
except ImportError:
    CrisisAlert = None

try:
    db_helpers = import_module("utils.db_helpers")
except ModuleNotFoundError as exc:
    if exc.name not in {"utils", "utils.db_helpers"}:
        raise
    db_helpers = import_module("db_helpers")

add_column_if_missing = db_helpers.add_column_if_missing
create_with_columns = db_helpers.create_with_columns
ensure_schema = db_helpers.ensure_schema
get_table_columns = db_helpers.get_table_columns

# Optional MAFO payment monitor. Guarded so missing apscheduler does not break startup.
try:
    from services.payment_monitor import is_scheduler_running as is_payment_monitor_running
    from services.payment_monitor import start_scheduler, stop_scheduler
except Exception:  # pragma: no cover
    start_scheduler = None
    stop_scheduler = None
    is_payment_monitor_running = None

# Optional MAFO crisis detector. Guarded so missing apscheduler does not break startup.
try:
    from services.crisis_detector import is_scheduler_running as is_crisis_scheduler_running
    from services.crisis_detector import start_crisis_scheduler, stop_crisis_scheduler
except Exception:  # pragma: no cover
    start_crisis_scheduler = None
    stop_crisis_scheduler = None
    is_crisis_scheduler_running = None

# Optional Peer Support Circles helpers.
try:
    from services import peer_circles
except Exception:  # pragma: no cover
    peer_circles = None


import resend

from auth import create_access_token, get_current_user, hash_password
from config import settings

# Initialize Resend Client once at module level
if settings.RESEND_API_KEY:
    resend.api_key = settings.RESEND_API_KEY

def send_email_resend(to: str, subject: str, html: str):
    """Helper to send email via Resend."""
    if not settings.RESEND_API_KEY:
        print(" WARNING: RESEND_API_KEY not set. Skipping email.")
        return False
    
    try:
        params = {
            "from": "Afya Connect <onboarding@resend.dev>", 
            "to": [to],
            "subject": subject,
            "html": html,
        }
        email = resend.Emails.send(params)
        print(f" Email sent: {email['id']}")
        return True
    except Exception as e:
        print(f" Resend Error: {e}")
        raise e  # Re-raise so register knows it failed

from crud import (
    add_to_wallet,
    authenticate_user,
    create_booking,
    create_message,
    create_notification,
    create_review,
    create_user,
    create_withdrawal,
    deduct_from_wallet,
    get_admin_stats,
    get_ai_chat_history,
    get_all_users,
    get_all_withdrawals,
    get_booking_by_id,
    get_messages_by_room,
    get_or_create_wallet,
    get_recent_moods,
    get_review_by_booking,
    get_unread_count,
    get_user_by_email,
    get_user_by_id,
    get_user_notifications,
    get_user_withdrawals,
    log_mood_entry,
    mark_all_notifications_read,
    mark_notification_read,
    save_ai_message,
    simulate_payment,
    toggle_user_active,
    update_withdrawal_status,
)
from schemas import (
    AdminStatsResponse,
    AdminUserResponse,
    AiChatHistoryResponse,
    AlertResolveRequest,
    BookingCreate,
    CircleMessageCreate,
    CrisisAlertResponse,
    CrisisAlertUpdate,
    MessageCreate,
    MessageResponse,
    MoodEntryCreate,
    MoodEntryResponse,
    NotificationConfigUpdate,
    NotificationResponse,
    PaymentRequest,
    PlatformConfigUpdate,
    PublicReviewResponse,
    PublicTherapistResponse,
    ReviewCreate,
    ReviewResponse,
    SessionNoteCreate,
    SessionNoteResponse,
    StudentSignupRequest,
    TrainingSubmit,
    TherapistProfileUpdate,
    TherapistVerificationResponse,
    UniversityCreate,
    UniversityResponse,
    UserCreate,
    UserLogin,
    UserResponse,
    WithdrawalRequest,
)

# =========================
# PHASE 5: SECURITY & CACHE IMPORTS
# =========================
from security_routes import security_router
from security_service import (
    check_rate_limit,
    clear_failed_logins,
    get_client_ip,
    get_user_agent,
    is_ip_blocked,
    record_security_event,
    register_failed_login,
)

# =========================
# BASIC CONFIG
# =========================

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_ROOT = os.path.join(BASE_DIR, "uploads")
LICENSE_DIR = os.path.join(UPLOAD_ROOT, "licenses")
PROFILE_DIR = os.path.join(UPLOAD_ROOT, "profiles")
ROOM_IMAGE_DIR = os.path.join(UPLOAD_ROOT, "rooms")

for directory in [UPLOAD_ROOT, LICENSE_DIR, PROFILE_DIR, ROOM_IMAGE_DIR]:
    os.makedirs(directory, exist_ok=True)

FEATURE_FLAGS = getattr(settings, "FEATURE_FLAGS", {}) or {}


def is_feature_enabled(feature_name: str) -> bool:
    return bool(FEATURE_FLAGS.get(feature_name, False))


def safe_sanitize(value: str | None) -> str:
    if value is None:
        return ""
    try:
        return sanitize_text(str(value))
    except Exception:
        return str(value)


def get_display_name(user: User | None) -> str:
    if not user:
        return "Unknown"
    return user.name or user.email or "Unknown"


def set_if_exists(obj, attr: str, value):
    if obj is None:
        return
    if hasattr(obj, attr):
        try:
            setattr(obj, attr, value)
        except Exception as exc:
            logger.debug(
                "set_if_exists failed for %s.%s: %s", type(obj).__name__, attr, exc
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_schema()

    # START MAFO MONITOR
    mafo_scheduler = None
    if start_scheduler is not None:
        try:
            mafo_scheduler = start_scheduler()
            logger.info("MAFO Scheduler initialized.")
        except Exception as exc:  # pragma: no cover
            logger.exception("Failed to start MAFO payment monitor: %s", exc)

    # START CRISIS DETECTOR
    crisis_scheduler = None
    if start_crisis_scheduler is not None:
        try:
            crisis_scheduler = start_crisis_scheduler()
            logger.info("Crisis Scanner initialized.")
        except Exception as exc:  # pragma: no cover
            logger.exception("Failed to start crisis detector: %s", exc)

    yield

    # SHUTDOWN
    if stop_scheduler is not None:
        try:
            stop_scheduler(mafo_scheduler)
        except Exception:  # pragma: no cover
            logger.exception("Failed to stop MAFO payment monitor")

    if stop_crisis_scheduler is not None:
        try:
            stop_crisis_scheduler(crisis_scheduler)
        except Exception:  # pragma: no cover
            logger.exception("Failed to stop crisis detector")


# =========================
# FASTAPI APP
# =========================

app = FastAPI(
    title=getattr(settings, "PROJECT_NAME", "Mecac API"),
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

app.mount("/uploads", StaticFiles(directory=UPLOAD_ROOT), name="uploads")

# =========================
# CORS - Strict Production Config (registered first, outermost)
# =========================
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "https://mentalcare-connect-zdfn.vercel.app",
        "https://mecac-backend.onrender.com",
    ],
    allow_origin_regex=r"https://.*\.onrender\.com",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


# =========================
# RATE LIMITING
# =========================

limiter = Limiter(
    key_func=get_remote_address,
    enabled=bool(is_redis_available()),
)
app.state.limiter = limiter
if is_redis_available():
    logger.info("Redis Connected for Rate Limiting")
else:
    logger.warning("Redis unavailable. Rate limiting is DISABLED (Fail-Open).")

async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(status_code=429, content={"detail": "Too many requests. Try again later."})

app.add_exception_handler(RateLimitExceeded, rate_limit_handler)


# =========================
# LOGIN LOCKOUT (Legacy Memory)
# =========================

login_attempts = defaultdict(list)
MAX_ATTEMPTS = 5
LOCKOUT_DURATION = 300

# =========================
# PAYMENT LOGIC HELPERS (Phase 9B)
# =========================

def determine_payment_mode(db: Session, user: User, therapist_price: float):
    """
    Decides how a session will be funded based on global config, user quota, and university pool.
    Returns: dict with 'mode', 'cost', and 'reason'
    """
    
    # 1. Check Global Tasting Mode (From PlatformConfig table)
    # Assuming you have a helper to get config value
    config_val = db.query(PlatformConfig).filter(PlatformConfig.key == "payments_enabled").first()
    payments_enabled = False
    
    if config_val and str(config_val.value).strip().lower() == "true":
        payments_enabled = True

    # If Payments are DISABLED globally -> Everyone gets Sponsored access
    if not payments_enabled:
        return {
            "mode": "sponsored",
            "cost": 0,
            "reason": "Global Tasting Mode Active: Sessions are free."
        }

    # 2. Check User Personal Free Quota
    # Assuming User model has: free_sessions_total, free_sessions_used
    if hasattr(user, 'free_sessions_total') and hasattr(user, 'free_sessions_used'):
        if user.free_sessions_used < user.free_sessions_total:
            return {
                "mode": "free_quota",
                "cost": 0,
                "reason": f"Personal Free Quota Used ({user.free_sessions_used + 1}/{user.free_sessions_total})."
            }

    # 3. Check University Sponsorship Pool
    # Assuming User has university_id and University model has sponsored_sessions_pool/used
    if getattr(user, 'university_id', None):
        uni = db.query(University).filter(University.id == user.university_id).first()
        if uni and hasattr(uni, 'sponsored_sessions_pool') and hasattr(uni, 'sponsored_sessions_used'):
            if uni.sponsored_sessions_used < uni.sponsored_sessions_pool:
                return {
                    "mode": "university_pool",
                    "cost": 0,
                    "reason": "Covered by University Partnership Program."
                }

    # 4. Fallback: Real Payment Required
    return {
        "mode": "paid",
        "cost": therapist_price,
        "reason": "Standard Payment Required via M-Pesa."
    }

def apply_payment_decision(db: Session, user: User, booking: SessionBooking, decision: dict):
    """
    Updates counters in the database after a booking is created.
    """
    mode = decision["mode"]
    
    if mode == "free_quota":
        user.free_sessions_used += 1
        
    elif mode == "university_pool":
        uni = db.query(University).filter(University.id == user.university_id).first()
        if uni:
            uni.sponsored_sessions_used += 1
            
    elif mode == "sponsored":
        # No counter needed for global tasting mode, just log it
        pass
        
    # Note: We do NOT deduct money here. That happens in /payments/simulate 
    # OR we mark payment_status as 'completed' immediately for free modes.
    
    if mode != "paid":
        booking.payment_status = "completed" # Auto-complete free bookings
        booking.platform_fee = 0
        booking.therapist_earning = 0
        
    db.commit()


def initiate_mpesa_payment_sync(
    db: Session,
    phone_number: str,
    amount: float,
    reference: str,
    description: str,
) -> dict:
    """Initiate a Daraja STK push and return its checkout identifier."""
    import base64
    from urllib.error import HTTPError, URLError
    from urllib.request import Request as URLRequest
    from urllib.request import urlopen

    consumer_key = os.getenv("MPESA_CONSUMER_KEY")
    consumer_secret = os.getenv("MPESA_CONSUMER_SECRET")
    shortcode = os.getenv("MPESA_SHORTCODE")
    passkey = os.getenv("MPESA_PASSKEY")
    callback_url = os.getenv("MPESA_CALLBACK_URL")
    if not all((consumer_key, consumer_secret, shortcode, passkey, callback_url)):
        return {"success": False, "message": "M-Pesa Daraja credentials or callback URL are not configured."}

    environment = os.getenv("MPESA_ENVIRONMENT", "production").lower()
    if environment not in {"production", "sandbox"}:
        return {"success": False, "message": "MPESA_ENVIRONMENT must be production or sandbox."}
    api_root = (
        "https://sandbox.safaricom.co.ke"
        if environment == "sandbox"
        else "https://api.safaricom.co.ke"
    )

    phone = re.sub(r"\D", "", str(phone_number))
    if phone.startswith("0"):
        phone = "254" + phone[1:]
    elif phone.startswith("7") or phone.startswith("1"):
        phone = "254" + phone
    if not phone.startswith("254") or len(phone) != 12:
        return {"success": False, "message": "A valid Kenyan M-Pesa phone number is required."}

    def post_json(url: str, payload: dict, headers: dict) -> dict:
        request = URLRequest(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        with urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))

    try:
        credentials = base64.b64encode(
            f"{consumer_key}:{consumer_secret}".encode("utf-8")
        ).decode("ascii")
        token_response = post_json(
            f"{api_root}/oauth/v1/generate?grant_type=client_credentials",
            {},
            {"Authorization": f"Basic {credentials}"},
        )
        access_token = token_response.get("access_token")
        if not access_token:
            return {"success": False, "message": "M-Pesa authorization failed."}

        timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        password = base64.b64encode(
            f"{shortcode}{passkey}{timestamp}".encode("utf-8")
        ).decode("ascii")
        response = post_json(
            f"{api_root}/mpesa/stkpush/v1/processrequest",
            {
                "BusinessShortCode": shortcode,
                "Password": password,
                "Timestamp": timestamp,
                "TransactionType": "CustomerPayBillOnline",
                "Amount": max(1, int(round(float(amount)))),
                "PartyA": phone,
                "PartyB": shortcode,
                "PhoneNumber": phone,
                "CallBackURL": callback_url,
                "AccountReference": str(reference)[:12],
                "TransactionDesc": str(description)[:13],
            },
            {"Authorization": f"Bearer {access_token}"},
        )
        if str(response.get("ResponseCode")) == "0":
            return {
                "success": True,
                "checkout_id": response.get("CheckoutRequestID"),
                "message": response.get("CustomerMessage", "STK push sent."),
            }
        return {
            "success": False,
            "message": response.get("ResponseDescription", "M-Pesa rejected the payment request."),
        }
    except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
        logger.exception("M-Pesa STK push initiation failed")
        return {"success": False, "message": f"M-Pesa request failed: {exc}"}

def check_login_lockout(ip: str) -> bool:
    now = time.time()
    login_attempts[ip] = [
        (timestamp, attempts)
        for timestamp, attempts in login_attempts[ip]
        if now - timestamp < LOCKOUT_DURATION
    ]
    total_attempts = sum(attempts for _, attempts in login_attempts[ip])
    return total_attempts >= MAX_ATTEMPTS


def record_failed_attempt(ip: str):
    login_attempts[ip].append((time.time(), 1))


def clear_attempts(ip: str):
    login_attempts[ip] = []


# =========================
# SECURITY MIDDLEWARE & HELPERS
# =========================

STATIC_PUBLIC_PREFIXES = (
    "/uploads/",
    "/static/",
    "/.well-known/",
    "/ws",
)

SECURITY_EXEMPT_PREFIXES = (
    "/uploads/",
    "/static/",
    "/.well-known/",
    "/ws",
    "/docs",
    "/openapi.json",
    "/redoc",
    "/favicon.ico",
    "/api/health",
    "/health/jobs",
    "/webhooks/",
)


def is_security_exempt(path: str) -> bool:
    return path.startswith(SECURITY_EXEMPT_PREFIXES)


def is_public_path(path: str, method: str) -> bool:
    if method == "OPTIONS":
        return True

    if path in {
        "/",
        "/api/health",
        "/health/jobs",
        "/favicon.ico",
        "/docs",
        "/openapi.json",
        "/redoc",
        "/uploads",
    }:
        return True

    if path.startswith("/auth/"):
        return True

    if path.startswith("/webhooks/"):
        return True

    if path.startswith(STATIC_PUBLIC_PREFIXES):
        return True

    if path == "/rage-rooms" and method == "GET":
        return True

    if path.startswith("/reviews/therapist/") and method == "GET":
        return True

    return path == "/universities" and method == "GET"


def set_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-XSS-Protection", "1; mode=block")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none';")
    response.headers.setdefault(
        "Strict-Transport-Security",
        "max-age=31536000; includeSubDomains",
    )
    return response


def log_security_event_from_request(
    request: Request,
    *,
    event_type: str,
    severity: str,
    action_taken: str,
    status_code: int,
    details: dict | None = None,
):
    db = SessionLocal()
    try:
        record_security_event(
            db,
            ip_address=get_client_ip(request),
            event_type=event_type,
            severity=severity,
            method=request.method,
            path_hit=request.url.path,
            status_code=status_code,
            user_agent=get_user_agent(request),
            details=details,
            action_taken=action_taken,
        )
    finally:
        db.close()


CORS_ALLOWED_ORIGINS = {
    "http://localhost:3000",
    "https://mentalcare-connect-zdfn.vercel.app",
}

_RENDER_ORIGIN_RE = re.compile(r"^https://[a-zA-Z0-9-]+\.onrender\.com$")


def _early_exit_cors_headers(request: Request) -> dict:
    origin = request.headers.get("origin")
    headers = {}
    allowed = origin in CORS_ALLOWED_ORIGINS or bool(
        origin and _RENDER_ORIGIN_RE.fullmatch(origin)
    )
    if allowed and origin:
        headers["access-control-allow-origin"] = origin
        headers["access-control-allow-credentials"] = "true"
        headers["access-control-allow-methods"] = "*"
        headers["access-control-allow-headers"] = "*"
    return headers


@app.middleware("http")
async def auth_and_security_middleware(request: Request, call_next):
    path = request.url.path
    method = request.method

    # Backward-compatible API prefix used by the frontend and test clients.
    if path.startswith("/api/v1/"):
        path = path[len("/api/v1"):]
        request.scope["path"] = path

    if method == "OPTIONS":
        return await call_next(request)

    client_ip = get_client_ip(request)

    # 1. Block banned IPs before authentication
    if not is_security_exempt(path) and is_ip_blocked(client_ip):
        log_security_event_from_request(
            request,
            event_type="blocked_request",
            severity="high",
            action_taken="request_blocked",
            status_code=403,
            details={"path": path},
        )
        return JSONResponse(
            status_code=403,
            content={"detail": "Access denied. Your IP has been blocked."},
            headers=_early_exit_cors_headers(request),
        )

    # 2. Rate limit non-exempt paths
    if not is_security_exempt(path):
        rate_check = check_rate_limit(client_ip, path)
        if not rate_check["allowed"]:
            log_security_event_from_request(
                request,
                event_type="rate_limit_exceeded",
                severity="high",
                action_taken="rate_limited",
                status_code=429,
                details={"path": path, "limit": rate_check.get("limit")},
            )
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please slow down."},
                headers=_early_exit_cors_headers(request),
            )

    # 3. JWT Authentication Check
    if not is_public_path(path, method):
        auth_header = request.headers.get("authorization")

        if not auth_header or not auth_header.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={"detail": "Authentication required"},
                headers=_early_exit_cors_headers(request),
            )

        token = auth_header.split(" ", 1)[1]

        try:
            jwt.decode(
                token,
                settings.SECRET_KEY,
                algorithms=[settings.ALGORITHM],
            )
        except JWTError:
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid or expired token"},
                headers=_early_exit_cors_headers(request),
            )

    response = await call_next(request)
    return set_security_headers(response)



# =========================
# WEBSOCKET MANAGER
# =========================

class ConnectionManager:
    def __init__(self):
        self.active_connections: dict[int, list[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, room_id: int):
        await websocket.accept()
        self.active_connections.setdefault(room_id, []).append(websocket)

    def disconnect(self, websocket: WebSocket, room_id: int):
        if room_id in self.active_connections:
            self.active_connections[room_id] = [
                connection
                for connection in self.active_connections[room_id]
                if connection != websocket
            ]
            if not self.active_connections[room_id]:
                del self.active_connections[room_id]

    async def broadcast_to_room(self, room_id: int, message: str, sender: WebSocket):
        for connection in self.active_connections.get(room_id, []):
            if connection != sender:
                try:
                    await connection.send_text(message)
                except Exception as exc:
                    logger.debug("Websocket send failed: %s", exc)


manager = ConnectionManager()


# =========================
# AI CLIENT
# =========================

AI_API_KEY = os.getenv("GROQ_API_KEY") or os.getenv("OPENAI_API_KEY")
AI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.groq.com/openai/v1")

if AI_API_KEY:
    client = AsyncOpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL)
else:
    client = None
    logger.warning(
        "AI client is not configured. Set GROQ_API_KEY or OPENAI_API_KEY to enable AI endpoints."
    )


# =========================
# CRISIS DETECTION
# =========================

CRISIS_KEYWORDS = [
    "suicide", "kill myself", "end my life", "self harm", "self-harm",
    "hurt myself", "don't want to live", "want to die", "no reason to live",
    "better off dead", "can't go on", "end it all", "take my own life",
]

KENYA_CRISIS_RESOURCES = """I'm really concerned about what you're sharing, and I want you to know you're not alone. Please reach out for immediate help:

Kenya Crisis Lines:
- Befrienders Kenya: 0722 178 177
- Kenya Red Cross: 1199
- National Emergency: 999 / 112

You deserve support right now. Please call one of these numbers, or reach out to someone you trust. Your life matters."""


def detect_crisis(message: str) -> bool:
    message_lower = str(message or "").lower()
    return any(keyword in message_lower for keyword in CRISIS_KEYWORDS)


# =========================
# HELPERS
# =========================

def serialize_wallet(wallet) -> dict:
    if not wallet:
        return {"balance": 0, "total_earned": 0, "total_withdrawn": 0, "available_balance": 0}
    balance = float(getattr(wallet, "balance", 0) or 0)
    total_earned = float(getattr(wallet, "total_earned", 0) or 0)
    total_withdrawn = float(getattr(wallet, "total_withdrawn", 0) or 0)
    return {"balance": balance, "total_earned": total_earned, "total_withdrawn": total_withdrawn, "available_balance": balance}


def serialize_withdrawal(withdrawal) -> dict:
    return {
        "id": getattr(withdrawal, "id", None),
        "therapist_id": getattr(withdrawal, "therapist_id", getattr(withdrawal, "user_id", None)),
        "amount": float(getattr(withdrawal, "amount", 0) or 0),
        "mpesa_phone": getattr(withdrawal, "mpesa_phone", getattr(withdrawal, "phone", None)),
        "status": getattr(withdrawal, "status", "pending"),
        "reference_code": getattr(withdrawal, "reference_code", None),
        "created_at": getattr(withdrawal, "created_at", None),
        "processed_at": getattr(withdrawal, "processed_at", None),
    }


def serialize_university_row(db, university) -> dict:
    student_count = 0
    try:
        student_count = db.query(User).filter(User.university_id == university.id, User.is_verified_student == True).count()
    except Exception:
        student_count = 0
    return {
        "id": university.id, "name": university.name, "email_domain": university.email_domain,
        "subscription_tier": getattr(university, "subscription_tier", None),
        "is_active": bool(getattr(university, "is_active", True)),
        "student_count": student_count, "created_at": getattr(university, "created_at", None),
    }


def get_rage_room_owner_column():
    cols = get_table_columns(RageRoomBooking)
    if "client_id" in cols: return "client_id"
    if "user_id" in cols: return "user_id"
    return None


# =========================
# LOCAL PYDANTIC MODELS
# =========================

class AIMessage(BaseModel):
    role: str
    content: str

class AIChatRequest(BaseModel):
    messages: list[AIMessage]

class SOAPRequest(BaseModel):
    booking_id: int
    rough_notes: str = ""

class PackageIn(BaseModel):
    name: str
    description: str = ""
    duration_minutes: int = 30
    price: float = 0
    student_price: float | None = None
    tier: str = "standard"

class RageRoomBookRequest(BaseModel):
    rage_room_id: int
    package_id: int
    scheduled_time: datetime
    use_student_rate: bool = False
    signer_name: str
    signer_id_number: str


# =========================
# ROOT / HEALTH
# =========================

@app.get("/")
def read_root():
    return {"message": "Mecac API", "status": "healthy", "features": ["JWT authentication", "Secure chat", "Therapist booking", "M-Pesa payment simulation", "AI support companion", "Rage rooms", "University student pricing"]}

@app.get("/api/health")
def health_check():
    return {"status": "ok", "message": "Backend is connected"}

@app.get("/health/jobs")
def health_jobs():
    """Check database access and background scheduler state for monitoring."""
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Health check failed: database query failed")
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "error": "database unavailable"},
        )
    finally:
        db.close()

    payment_running = bool(
        is_payment_monitor_running is not None and is_payment_monitor_running()
    )
    crisis_running = bool(
        is_crisis_scheduler_running is not None and is_crisis_scheduler_running()
    )
    healthy = payment_running and crisis_running
    payload = {
        "status": "healthy" if healthy else "unhealthy",
        "monitors_running": healthy,
        "payment_monitor_running": payment_running,
        "crisis_scanner_running": crisis_running,
    }
    if not healthy:
        logger.error("Health check failed: schedulers not running: %s", payload)
        return JSONResponse(status_code=503, content=payload)
    return payload

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


# =========================
# AUTH ROUTES
# =========================
@app.post("/auth/register")
@limiter.limit("3/minute")
def register(request: Request, user: UserCreate, db=Depends(get_db)):
    if not user.terms_accepted:
        raise HTTPException(status_code=400, detail="You must accept the Terms of Service and Privacy Policy.")

    # 1. Check if email exists
    db_user = get_user_by_email(db, email=user.email)
    if db_user:
        raise HTTPException(status_code=400, detail="Email already registered")

    # 2. Sanitize Role (Prevent privilege escalation)
    user_data = user.model_dump() 
    if user_data.get("user_type") == "admin": 
        user_data["user_type"] = "client"
    if user_data.get("user_type") not in ["client", "therapist"]: 
        user_data["user_type"] = "client"
    
    # 3. Set Verification Status for Therapists
    if user_data.get("user_type") == "therapist": 
        user_data["verification_status"] = "incomplete"

    # 4. Create User (Unverified by default)
    created_user = create_user(db, user_data)
    created_user.terms_accepted = True
    created_user.terms_accepted_at = datetime.utcnow()
    
    verification_token = secrets.token_urlsafe(32)
    expires_at = datetime.utcnow() + timedelta(minutes=15)
    
    ver_obj = EmailVerificationToken(
        user_id=created_user.id,
        token=verification_token,
        expires_at=expires_at,
        used=False
    )
    db.add(ver_obj)
    db.commit()
    db.refresh(created_user)

    # 5. Construct Verification Link
    verify_link = f"{settings.FRONTEND_URL}/verify-email?token={verification_token}&uid={created_user.id}"
    
    # Print to terminal for easy copying during development
    print(f"\nDEVELOPMENT VERIFY LINK: {verify_link}\n")

    # 6. Attempt to Send Email via Resend
    email_sent = False
    try:
        send_email_resend(
            to=created_user.email,
            subject="Verify Your Afya Connect Account",
            html=f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2>Welcome to Afya Connect</h2>
                <p>Hello {created_user.name},</p>
                <p>You can verify your email address using the link below. Email verification is not required to log in.</p>
                <a href="{verify_link}" style="background-color: #2E7D32; color: white; padding: 12px 24px; text-decoration: none; border-radius: 8px; display: inline-block; font-weight: bold;">
                    Verify Email Address
                </a>
                <p style="color: #666; font-size: 12px; margin-top: 20px;">
                    This link will expire in 15 minutes.<br>
                    If you did not request this account, please ignore this email.
                </p>
            </div>
            """
        )
        email_sent = True
        print(f" Email sent successfully to {created_user.email}")
    except Exception as e:
        # Log error but DON'T crash registration. 
        # In production, you might want to delete the user here if email fails.
        print(f" Failed to send email to {created_user.email}: {e}")
        print("Using debug link instead.")

    # Return the verification link for development testing.
    return {
        "message": "Account created successfully. You can log in now; email verification is optional.",
        "email_sent_to": created_user.email,
        "debug_verify_link": verify_link,
        "status": "created"
    }
@app.get("/auth/verify-email")
def verify_email(token: str, uid: int, db=Depends(get_db)):
    # 1. Find Token
    ver_record = db.query(EmailVerificationToken).filter(
        EmailVerificationToken.token == token,
        EmailVerificationToken.user_id == uid
    ).first()

    if not ver_record:
        raise HTTPException(status_code=400, detail="Invalid or expired token")

    # 2. Check Expiry
    if datetime.utcnow() > ver_record.expires_at:
        raise HTTPException(status_code=400, detail="Link has expired")
    
    # 3. Check Used
    if ver_record.used:
        raise HTTPException(status_code=400, detail="Token already used")

    # 4. Verify User
    user = db.query(User).filter(User.id == uid).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.is_verified = True
    ver_record.used = True
    
    db.commit()

    # Redirect to Frontend Login Page
    # Note: Returning JSON here might break browser navigation. 
    # Better to return HTML redirect or let frontend handle the route.
    return { 
        "status": "success",
        "message": "Email verified! You can now log in.",
        "redirect": "/login?verified=true"
    }  
@app.post("/auth/login")
@limiter.limit("5/minute")
def login(request: Request, user_login: UserLogin, db=Depends(get_db)):
    client_ip = get_client_ip(request)
    
    # 1. Check Lockout
    if check_login_lockout(client_ip):
        raise HTTPException(status_code=429, detail="Too many failed attempts. Please try again in 5 minutes.")
        
    # 2. Authenticate Credentials
    user = authenticate_user(db, user_login.email, user_login.password)
    if not user:
        record_failed_attempt(client_ip)
        attempts = register_failed_login(client_ip)
        log_security_event_from_request(
            request, event_type="failed_login", severity="medium", 
            action_taken="login_failed", status_code=401, 
            details={"email": user_login.email, "attempts": attempts}
        )
        raise HTTPException(status_code=401, detail="Incorrect email or password", headers={"WWW-Authenticate": "Bearer"})
        
    # 3. Success: Clear Attempts & Issue Token
    clear_attempts(client_ip)
    clear_failed_logins(client_ip)
    
    access_token = create_access_token(data={"user_id": user.id, "user_type": user.user_type})
    
    return {
        "access_token": access_token, 
        "token_type": "bearer", 
        "user_type": user.user_type,
        "name": user.name,
        "id": user.id
    }    

from schemas import PasswordResetConfirm  # You may need to define this schema


@app.post("/auth/reset-password")
@limiter.limit("5/hour")
def reset_password(request: Request, payload: PasswordResetConfirm, db=Depends(get_db)):
    """
    Validates token and updates user password.
    """
    # 1. Find Token
    reset_record = db.query(PasswordResetToken).filter(
        PasswordResetToken.token == payload.token,
        PasswordResetToken.user_id == payload.uid
    ).first()

    if not reset_record:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    # 2. Check Expiry & Usage
    if datetime.utcnow() > reset_record.expires_at:
        raise HTTPException(status_code=400, detail="Reset link has expired")
    
    if reset_record.used:
        raise HTTPException(status_code=400, detail="Token already used")

    # 3. Update User Password
    user = db.query(User).filter(User.id == payload.uid).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Hash new password
    user.hashed_password = hash_password(payload.new_password)
    
    # Mark token as used
    reset_record.used = True
    
    db.commit()

    return {"message": "Password updated successfully. You can now log in."}

@app.post("/auth/forgot-password")
@limiter.limit("3/hour") # Strict limit to prevent spam
def forgot_password(request: Request, email: str, db=Depends(get_db)):
    """
    Generates a password reset token and sends it via email.
    """
    user = get_user_by_email(db, email=email)
    
    # Security: Do NOT reveal if user exists. Always return success message.
    generic_msg = {"message": "If an account exists for this email, a reset link has been sent."}
    
    if not user:
        return generic_msg

    # Generate Token
    reset_token = secrets.token_urlsafe(32)
    expires_at = datetime.utcnow() + timedelta(minutes=30) # Shorter expiry than verification
    
    # Save Token
    reset_obj = PasswordResetToken(
        user_id=user.id,
        token=reset_token,
        expires_at=expires_at,
        used=False
    )
    db.add(reset_obj)
    db.commit()

    # Send Email (Same helper as before)
    try:
        reset_link = f"{settings.FRONTEND_URL}/reset-password?token={reset_token}&uid={user.id}"
        
        send_email_resend(
            to=user.email,
            subject="Reset Your Afya Connect Password",
            html=f"""
            <h2>Password Reset Request</h2>
            <p>Hello {user.name},</p>
            <p>We received a request to reset your password. Click the button below to choose a new one.</p>
            <a href="{reset_link}" style="background-color: #D32F2F; color: white; padding: 12px 24px; text-decoration: none; border-radius: 8px; display: inline-block;">
                Reset Password
            </a>
            <p>If you did not request this, please ignore this email.</p>
            """
        )
    except Exception as e:
        print(f"Email failed: {e}")

    return generic_msg

@app.post("/auth/student-signup")
def student_signup(student: StudentSignupRequest, db=Depends(get_db)):
    if not student.terms_accepted:
        raise HTTPException(status_code=400, detail="You must accept the Terms of Service and Privacy Policy.")

    email_domain = str(student.email).rsplit("@", 1)[-1].strip().lower()
    if email_domain not in KENYAN_UNIVERSITY_DOMAINS:
        raise HTTPException(
            status_code=400,
            detail=f"Your university domain '{email_domain}' is not recognized.",
        )

    university = db.query(University).filter(
        University.domain == email_domain,
        University.is_active.is_(True),
    ).first()
    if not university:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Your university domain '{email_domain}' is not registered or active. "
                "Please check your email suffix."
            ),
        )
    if student.university_id != university.id:
        raise HTTPException(
            status_code=400,
            detail="The selected university does not match your email domain.",
        )
    existing_user = get_user_by_email(db, student.email)
    if existing_user:
        raise HTTPException(status_code=400, detail="Email already registered")
    user_data = {"email": student.email, "password": student.password, "name": student.name, "user_type": "client", "university_id": university.id, "is_verified_student": False, "terms_accepted": True}
    new_user = create_user(db, user_data)
    new_user.terms_accepted = True
    new_user.terms_accepted_at = datetime.utcnow()
    token = secrets.token_urlsafe(32)
    verification_token = EmailVerificationToken(user_id=new_user.id, token=token, expires_at=datetime.utcnow() + timedelta(hours=24))
    db.add(verification_token)
    db.commit()
    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000")
    verify_link = f"{frontend_url}/verify-email?token={token}"
    try:
        email_user = os.getenv("EMAIL_USER", "")
        email_password = os.getenv("EMAIL_PASSWORD", "")
        if email_user and email_password:
            msg = MIMEMultipart()
            msg["From"] = email_user
            msg["To"] = student.email
            msg["Subject"] = "Verify Your Student Email - Mecac"
            body = f"Hello {student.name},\n\nThank you for signing up for Mecac with your {university.name} email.\n\nPlease click the link below to verify your student status and unlock special pricing:\n\n{verify_link}\n\nThis link expires in 24 hours.\n\nBest regards,\nThe Mecac Team"
            msg.attach(MIMEText(body, "plain"))
            server = smtplib.SMTP("smtp.gmail.com", 587)
            server.starttls()
            server.login(email_user, email_password)
            server.send_message(msg)
            server.quit()
    except Exception as exc:
        print(f"Failed to send verification email: {exc}")
    access_token = create_access_token(data={"user_id": new_user.id, "user_type": new_user.user_type})
    return {"access_token": access_token, "token_type": "bearer", "user_type": new_user.user_type}


# =========================
# USER ROUTES
# =========================

@app.get("/users/me", response_model=UserResponse)
def get_current_user_profile(db=Depends(get_db), current_user=Depends(get_current_user)):
    return current_user

@app.get("/users/me/student-status")
def get_student_status(db=Depends(get_db), current_user=Depends(get_current_user)):
    return {"is_verified_student": bool(getattr(current_user, "is_verified_student", False)), "university_id": getattr(current_user, "university_id", None)}

@app.post("/terms/accept")
def accept_terms(db=Depends(get_db), current_user=Depends(get_current_user)):
    set_if_exists(current_user, "terms_accepted", True)
    set_if_exists(current_user, "terms_accepted_at", datetime.utcnow())
    db.commit()
    db.refresh(current_user)
    return {"message": "Terms accepted successfully", "terms_accepted": bool(getattr(current_user, "terms_accepted", False)), "terms_accepted_at": getattr(current_user, "terms_accepted_at", None)}

CACHE_KEY_THERAPISTS_LIST = "mecac:cache:therapists_list"
THERAPISTS_TTL = 120  # 2 minutes (shorter TTL because new therapists might approve frequently)

@app.get("/users", response_model=list[PublicTherapistResponse])
def list_users(
    user_type: str | None = None,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    SEC-06 FIX: Prevents harvesting client emails.
    - Regular Users (Clients/Therapists): ONLY see Approved Therapists.
    - Admins: Can see all users if explicitly requested (handled separately or via /admin/users).
    """
    
    # 1. Security Gate: Non-admins cannot query anything other than 'therapist'
    if user_type != "therapist" and current_user.user_type != "admin":
        raise HTTPException(status_code=403, detail="Access denied: Only admins may view full user lists.")

    # 2. Cache Logic for Public Therapist Listing
    if user_type == "therapist":
        cached_therapists = get_cache(CACHE_KEY_THERAPISTS_LIST)
        
        if cached_therapists is not None:
            logger.debug("Cache HIT for therapists list")
            # Return cached data mapped to Safe Schema
            return [PublicTherapistResponse(**t) for t in cached_therapists]

    # 3. Database Query (Fallback)
    logger.debug(f"Cache MISS or Non-Cached Query for user_type={user_type}")
    
    query = db.query(User)

    # Filter logic
    if user_type:
        query = query.filter(User.user_type == user_type)
    
    # CRITICAL SECURITY FILTER: Always exclude unapproved/inactive unless admin
    if user_type == "therapist":
        query = query.filter(
            User.verification_status == "approved",
            User.is_active == True
        )
    elif current_user.user_type == "admin":
        # Admin sees everything, but we still use the Safe Schema for consistency 
        # OR create a separate Admin endpoint. For now, let's stick to Safe Schema 
        # to prevent accidental leaks in logs/responses.
        pass 

    if user_type == "therapist":
        query = query.options(selectinload(User.reviews))
    results = query.all()
    
    # 4. Serialize Safely for Caching & Response
    serialized_results = []
    for u in results:
        # Map to safe fields only: no email, phone, or license path.
        serialized_results.append({
            "id": u.id,
            "name": u.name,
            "bio": getattr(u, "bio", None),
            "specializations": getattr(u, "specializations", None), # Adjust key if DB uses 'specialty'
            "hourly_rate": getattr(u, "hourly_rate", None),         # Adjust key if DB uses 'session_rate'
            "profile_photo_url": getattr(u, "profile_photo_url", None),
            "is_verified": getattr(u, "is_verified", False),
            "license_body": getattr(u, "license_body", None),
            "rating": round(
                sum(review.rating for review in getattr(u, "reviews", []))
                / len(getattr(u, "reviews", [])),
                2,
            ) if getattr(u, "reviews", []) else None,
            "university_id": getattr(u, "university_id", None),
            "created_at": u.created_at.isoformat() if u.created_at else None,
        })

    # Save to Cache ONLY if it was a therapist request
    if user_type == "therapist":
        set_cache(CACHE_KEY_THERAPISTS_LIST, serialized_results, ttl=THERAPISTS_TTL)
        logger.debug("Saved therapists list to cache")

    # Return Pydantic Objects directly
    return [PublicTherapistResponse(**item) for item in serialized_results]
@app.get("/users/{user_id}", response_model=UserResponse)
def read_user(user_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    user = get_user_by_id(db, user_id)
    if not user: raise HTTPException(status_code=404, detail="User not found")
    is_self = current_user.id == user_id
    is_admin = current_user.user_type == "admin"
    is_public_therapist = (user.user_type == "therapist" and getattr(user, "verification_status", None) == "approved")
    if not (is_self or is_admin or is_public_therapist):
        raise HTTPException(status_code=403, detail="Not allowed to view this profile")
    return user


# =========================
# UNIVERSITIES
# =========================

# cache_service already imported at top (line 40)

CACHE_KEY_UNIVERSITIES = "mecac:cache:universities"
UNIVERSITIES_TTL = 300  # 5 minutes

@app.get("/universities")
def list_public_universities(db=Depends(get_db)):
    """
    Returns active universities with Redis caching.
    Checks cache first; if miss, queries DB and saves to cache.
    """
    # 1. Check Redis Cache
    cached_data = get_cache(CACHE_KEY_UNIVERSITIES)
    
    if cached_data is not None:
        logger.debug("Cache HIT for universities")
        return cached_data

    # 2. Cache MISS -> Query Database
    logger.debug("Cache MISS for universities. Querying DB...")
    universities = db.query(University).filter(University.is_active == True).all()
    
    result = [
        {
            "id": u.id,
            "name": u.name,
            "email_domain": u.email_domain,
        }
        for u in universities
    ]

    # 3. Save to Redis Cache (TTL 5 mins)
    set_cache(CACHE_KEY_UNIVERSITIES, result, ttl=UNIVERSITIES_TTL)
    
    return result
# =========================
# THERAPIST ROUTES
# =========================

@app.post("/therapist/upload-license")
def upload_license(file: UploadFile = File(...), db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can upload licenses")
    allowed_types = ["application/pdf", "image/jpeg", "image/png", "image/jpg"]
    if file.content_type not in allowed_types: raise HTTPException(status_code=400, detail="Only PDF, JPG, and PNG files are allowed")
    if not file.filename: raise HTTPException(status_code=400, detail="Invalid filename")
    file_extension = file.filename.rsplit(".", 1)[-1].lower()
    allowed_extensions = ["pdf", "jpg", "jpeg", "png"]
    if file_extension not in allowed_extensions: raise HTTPException(status_code=400, detail=f"File extension .{file_extension} not allowed")
    safe_filename = f"license_{current_user.id}_{int(datetime.now().timestamp())}.{file_extension}"
    physical_path = os.path.join(LICENSE_DIR, safe_filename)
    relative_path = os.path.relpath(physical_path, BASE_DIR).replace("\\", "/")
    with open(physical_path, "wb") as buffer: shutil.copyfileobj(file.file, buffer)
    set_if_exists(current_user, "license_document_path", relative_path)
    if getattr(current_user, "verification_status", None) == "incomplete": set_if_exists(current_user, "verification_status", "pending")
    db.commit()
    db.refresh(current_user)
    return {"message": "License uploaded! Your profile is now pending admin approval.", "file_path": relative_path, "verification_status": getattr(current_user, "verification_status", "pending")}

@app.post("/therapist/profile-photo")
def upload_profile_photo(file: UploadFile = File(...), db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can upload profile photos")
    allowed_types = ["image/jpeg", "image/png", "image/jpg", "image/webp"]
    if file.content_type not in allowed_types: raise HTTPException(status_code=400, detail="Only JPG, PNG, and WEBP images are allowed")
    if not file.filename: raise HTTPException(status_code=400, detail="Invalid filename")
    file_extension = file.filename.rsplit(".", 1)[-1].lower()
    allowed_extensions = ["jpg", "jpeg", "png", "webp"]
    if file_extension not in allowed_extensions: raise HTTPException(status_code=400, detail=f"File extension .{file_extension} not allowed")
    contents = file.file.read()
    if len(contents) > 5 * 1024 * 1024: raise HTTPException(status_code=400, detail="File too large. Maximum size is 5MB.")
    safe_filename = f"profile_{current_user.id}_{int(datetime.now().timestamp())}.{file_extension}"
    physical_path = os.path.join(PROFILE_DIR, safe_filename)
    relative_path = os.path.relpath(physical_path, BASE_DIR).replace("\\", "/")
    photo_url = f"/{relative_path}"
    with open(physical_path, "wb") as f: f.write(contents)
    old_url = getattr(current_user, "profile_photo_url", None)
    if old_url and old_url.startswith("/uploads/"):
        old_relative = old_url.lstrip("/")
        old_physical = os.path.join(BASE_DIR, old_relative)
        if os.path.exists(old_physical):
            try: os.remove(old_physical)
            except Exception as exc: logger.debug("Failed to remove old profile photo %s: %s", old_physical, exc)
    set_if_exists(current_user, "profile_photo_url", photo_url)
    db.commit()
    db.refresh(current_user)
    return {"message": "Profile photo uploaded successfully!", "photo_url": photo_url}

@app.put("/therapist/profile")
def update_therapist_profile(profile: TherapistProfileUpdate, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can update therapist profile")
    for field, value in profile.dict(exclude_unset=True).items(): set_if_exists(current_user, field, value)
    db.commit()
    db.refresh(current_user)
    return current_user

@app.get("/therapist/status", response_model=TherapistVerificationResponse)
def get_therapist_status(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can view this")
    return current_user

@app.get("/therapist/earnings")
def therapist_earnings(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can view earnings")
    wallet = get_or_create_wallet(db, current_user.id)
    withdrawals = get_user_withdrawals(db, current_user.id)
    total_withdrawn = 0.0
    for withdrawal in withdrawals:
        status = getattr(withdrawal, "status", "pending")
        if status in ["completed", "paid", "processed"]: total_withdrawn += float(getattr(withdrawal, "amount", 0) or 0)
    serialized_wallet = serialize_wallet(wallet)
    serialized_wallet["total_withdrawn"] = total_withdrawn
    return serialized_wallet

@app.get("/therapist/withdrawals")
def therapist_withdrawals(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can view withdrawals")
    withdrawals = get_user_withdrawals(db, current_user.id)
    return [serialize_withdrawal(w) for w in withdrawals]

# backend/main.py

@app.post("/therapist/withdraw")
def therapist_withdraw(
    payload: WithdrawalRequest, # Use Pydantic schema for validation
    db=Depends(get_db), 
    current_user=Depends(get_current_user)
):
    # 1. Authorization Check
    if current_user.user_type != "therapist":
        raise HTTPException(status_code=403, detail="Only therapists can withdraw earnings")
    
    amount = payload.amount
    mpesa_phone = payload.phone_number

    # 2. Business Logic Validation
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")
    if amount < 500:
        raise HTTPException(status_code=400, detail="Minimum withdrawal is KSh 500")
    if not mpesa_phone or len(mpesa_phone) < 9:
        raise HTTPException(status_code=400, detail="Valid M-Pesa phone number is required")

    # 3. Wallet Balance Check
    # Assuming get_or_create_wallet returns an object with 'balance' attribute
    wallet = get_or_create_wallet(db, current_user.id)
    balance = float(getattr(wallet, "balance", 0) or 0)
    
    if amount > balance:
        raise HTTPException(status_code=400, detail=f"Insufficient funds. Available: KSh {balance:.2f}")

    try:
        # 4. Create Record & Deduct Balance ATOMICALLY
        # We do both in one transaction to prevent race conditions
        
        # A. Create the withdrawal record
        withdrawal = create_withdrawal(db, current_user.id, amount, mpesa_phone)
        
        # B. Deduct from wallet
        deduct_from_wallet(db, current_user.id, amount)
        
        # C. Commit both changes together
        db.commit()
        db.refresh(withdrawal)
        
    except Exception as e:
        db.rollback()
        print(f"Withdrawal Error: {e}")
        raise HTTPException(status_code=500, detail="Failed to process withdrawal request")

    # 5. Notification (Non-blocking)
    try:
        create_notification(
            db, 
            user_id=current_user.id, 
            message=f"Withdrawal request of KSh {amount} submitted to {mpesa_phone}.", 
            type="withdrawal"
        )
        db.commit() # Commit notification separately so main txn isn't affected by notif failure
    except Exception as exc:
        db.rollback()
        logging.exception("Failed to create withdrawal notification: %s", exc)

    return {
        "message": "Withdrawal request submitted successfully.",
        "withdrawal_id": withdrawal.id,
        "amount": amount,
        "mpesa_phone": mpesa_phone,
        "new_balance": balance - amount
    }

# =========================
# THERAPIST AVAILABILITY
# =========================

SLOT_GRID_MINUTES = 30
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

def _parse_hhmm(value: str) -> int:
    match = TIME_RE.match(str(value or "").strip())
    if not match: raise ValueError(f"Invalid time format: {value!r}. Expected HH:MM.")
    return int(match.group(1)) * 60 + int(match.group(2))

def _minutes_to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"

class AvailabilitySlotIn(BaseModel):
    day_of_week: int
    start_time: str
    end_time: str
    is_available: bool = True

@app.get("/therapist/availability")
def get_availability(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can view availability")
    rows = db.query(TherapistAvailability).filter(TherapistAvailability.therapist_id == current_user.id).order_by(TherapistAvailability.day_of_week.asc(), TherapistAvailability.start_time.asc()).all()
    return [{"id": row.id, "day_of_week": row.day_of_week, "start_time": row.start_time, "end_time": row.end_time, "is_available": bool(getattr(row, "is_available", True))} for row in rows]

@app.post("/therapist/availability")
def save_availability(slots: list[AvailabilitySlotIn], db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can set availability")
    for slot in slots:
        if not 0 <= slot.day_of_week <= 6: raise HTTPException(status_code=400, detail="day_of_week must be 0 (Monday) to 6 (Sunday)")
        try:
            start = _parse_hhmm(slot.start_time)
            end = _parse_hhmm(slot.end_time)
        except ValueError as exc: raise HTTPException(status_code=400, detail=str(exc))
        if end <= start: raise HTTPException(status_code=400, detail=f"End time must be after start time ({slot.start_time} - {slot.end_time})")
    db.query(TherapistAvailability).filter(TherapistAvailability.therapist_id == current_user.id).delete()
    for slot in slots:
        db.add(TherapistAvailability(therapist_id=current_user.id, day_of_week=slot.day_of_week, start_time=slot.start_time, end_time=slot.end_time, is_available=True))
    db.commit()
    return {"message": "Schedule saved successfully!", "slots_saved": len(slots)}

@app.get("/therapist/stats")
def therapist_stats(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can view stats")
    bookings = db.query(SessionBooking).filter(SessionBooking.therapist_id == current_user.id).all()
    total_sessions = len(bookings)
    completed_sessions = sum(1 for b in bookings if b.status == "completed")
    wallet = get_or_create_wallet(db, current_user.id)
    total_earnings = float(getattr(wallet, "total_earned", 0) or 0)
    avg_rating = 0.0
    review_count = 0
    try:
        avg_rating, review_count = db.query(func.coalesce(func.avg(Review.rating), 0.0), func.count(Review.id)).filter(Review.therapist_id == current_user.id).one()
        avg_rating = float(avg_rating or 0)
        review_count = int(review_count or 0)
    except Exception as exc: logger.debug("Failed to compute rating stats: %s", exc)
    completion_rate = round((completed_sessions / total_sessions) * 100) if total_sessions else 0
    return {"average_rating": round(avg_rating, 1), "review_count": review_count, "total_earnings": total_earnings, "completed_sessions": completed_sessions, "total_sessions": total_sessions, "completion_rate": completion_rate}

@app.get("/therapist/{therapist_id}/available-slots")
def get_available_slots(therapist_id: int, date: str, db=Depends(get_db), current_user=Depends(get_current_user)):
    try: target_date = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError: raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    therapist = get_user_by_id(db, therapist_id)
    if not therapist or therapist.user_type != "therapist": raise HTTPException(status_code=404, detail="Therapist not found")
    js_dow = (target_date.weekday() + 1) % 7
    schedule_dow = (js_dow - 1) % 7
    windows = db.query(TherapistAvailability).filter(TherapistAvailability.therapist_id == therapist_id, TherapistAvailability.day_of_week == schedule_dow, TherapistAvailability.is_available == True).all()
    slot_set: set[str] = set()
    for window in windows:
        start = _parse_hhmm(window.start_time)
        end = _parse_hhmm(window.end_time)
        t = start
        while t + SLOT_GRID_MINUTES <= end:
            slot_set.add(_minutes_to_hhmm(t))
            t += SLOT_GRID_MINUTES
    day_start = datetime(target_date.year, target_date.month, target_date.day)
    day_end = day_start + timedelta(days=1)
    taken = db.query(SessionBooking).filter(SessionBooking.therapist_id == therapist_id, SessionBooking.scheduled_time >= day_start, SessionBooking.scheduled_time < day_end, SessionBooking.status != "cancelled").all()
    for booking in taken:
        booked_hhmm = booking.scheduled_time.strftime("%H:%M")
        slot_set.discard(booked_hhmm)
    return {"date": date, "therapist_id": therapist_id, "available_slots": sorted(slot_set)}


# =========================
# MESSAGE ROUTES
# =========================

@app.post("/messages", response_model=MessageResponse)
def create_chat_message(message: MessageCreate, db=Depends(get_db), current_user=Depends(get_current_user)):
    logging.getLogger(__name__).debug(
        "Message request metadata: room_id=%s sender_type=%s user_id=%s user_type=%s",
        message.room_id,
        message.sender_type,
        current_user.id,
        current_user.user_type,
    )

    if message.sender_type != current_user.user_type:
        logging.getLogger(__name__).warning(
            "Rejected chat message role mismatch: sent=%s authenticated=%s user_id=%s room_id=%s",
            message.sender_type,
            current_user.user_type,
            current_user.id,
            message.room_id,
        )
        raise HTTPException(
            status_code=403,
            detail=(
                f"Sender role '{message.sender_type}' does not match the "
                f"authenticated role '{current_user.user_type}'."
            ),
        )

    booking = get_booking_by_id(db, message.room_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Room (Booking) not found.")
    if current_user.id not in {booking.client_id, booking.therapist_id}:
        raise HTTPException(
            status_code=403,
            detail="You do not have access to this chat room.",
        )

    clean_content = safe_sanitize(message.content)
    if not clean_content.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    message_data = message.model_dump()
    message_data["content"] = clean_content
    db_message = create_message(db, message_data)
    return {"id": db_message.id, "room_id": db_message.room_id, "content": clean_content, "sender_type": db_message.sender_type, "timestamp": db_message.timestamp, "encrypted": True}

@app.get("/messages/{room_id}", response_model=list[MessageResponse])
def read_messages(room_id: int, skip: int = 0, limit: int = 100, db=Depends(get_db), current_user=Depends(get_current_user)):
    limit = min(max(limit, 1), 100)
    skip = max(skip, 0)
    booking = get_booking_by_id(db, room_id)
    if not booking or current_user.id not in {booking.client_id, booking.therapist_id}: raise HTTPException(status_code=403, detail="Unauthorized to access this room")
    return get_messages_by_room(db, room_id, skip=skip, limit=limit)


# =========================
# PEER SUPPORT CIRCLES ROUTES
# =========================

def _as_utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _circle_mute_state(member):
    if member is None:
        return False, None
    muted_until = _as_utc(member.muted_until)
    now = datetime.now(timezone.utc)
    if muted_until and muted_until > now:
        return True, muted_until
    return False, None


def _get_circle_for_user(db, circle_id: int, current_user):
    circle = (
        db.query(PeerCircle)
        .filter(PeerCircle.id == circle_id, PeerCircle.is_active == True)  # noqa: E712
        .first()
    )
    if not circle or circle.university_id != getattr(current_user, "university_id", None):
        raise HTTPException(status_code=404, detail="Circle not found for your university")
    return circle


@app.get("/circles/training/quiz")
def get_listening_training_quiz(current_user=Depends(get_current_user)):
    if peer_circles is None:
        raise HTTPException(status_code=503, detail="Peer circles are not available")
    questions = peer_circles.public_quiz()
    return {
        "questions": questions,
        "total_questions": len(questions),
        "pass_score": peer_circles.TRAINING_PASS_SCORE,
        "training_url": peer_circles.TRAINING_URL,
    }


@app.post("/circles/training/submit")
def submit_listening_training(payload: TrainingSubmit, db=Depends(get_db), current_user=Depends(get_current_user)):
    if peer_circles is None:
        raise HTTPException(status_code=503, detail="Peer circles are not available")
    score, passed, total = peer_circles.grade_quiz(payload.answers)
    training = (
        db.query(PeerCircleTraining)
        .filter(PeerCircleTraining.user_id == current_user.id)
        .first()
    )
    if not training:
        training = PeerCircleTraining(user_id=current_user.id, attempts=0)
        db.add(training)
    training.attempts = (training.attempts or 0) + 1
    training.score = score
    training.total_questions = total
    if passed:
        training.passed = True
        if training.completed_at is None:
            training.completed_at = datetime.now(timezone.utc)
    db.commit()
    logger.info(
        "CIRCLE TRAINING: user %s scored %s/%s (passed=%s).",
        current_user.id,
        score,
        total,
        bool(training.passed),
    )
    return {
        "passed": bool(training.passed),
        "score": score,
        "total": total,
        "passed_this_attempt": bool(passed),
        "training_url": peer_circles.TRAINING_URL,
    }


@app.get("/circles")
def list_peer_circles(db=Depends(get_db), current_user=Depends(get_current_user)):
    if peer_circles is None:
        raise HTTPException(status_code=503, detail="Peer circles are not available")
    university_id = getattr(current_user, "university_id", None)
    if not university_id:
        return []
    circles = (
        db.query(PeerCircle)
        .filter(PeerCircle.university_id == university_id, PeerCircle.is_active == True)  # noqa: E712
        .order_by(PeerCircle.name.asc())
        .all()
    )
    training = (
        db.query(PeerCircleTraining)
        .filter(PeerCircleTraining.user_id == current_user.id)
        .first()
    )
    training_passed = bool(training and training.passed)
    memberships = {
        member.circle_id: member
        for member in db.query(PeerCircleMember)
        .filter(PeerCircleMember.user_id == current_user.id)
        .all()
    }
    circle_ids = [circle.id for circle in circles]
    counts = {}
    if circle_ids:
        counts = dict(
            db.query(PeerCircleMember.circle_id, func.count(PeerCircleMember.id))
            .filter(PeerCircleMember.circle_id.in_(circle_ids))
            .group_by(PeerCircleMember.circle_id)
            .all()
        )
    result = []
    for circle in circles:
        member = memberships.get(circle.id)
        is_muted, muted_until = _circle_mute_state(member)
        result.append(
            {
                "id": circle.id,
                "university_id": circle.university_id,
                "name": circle.name,
                "description": circle.description,
                "member_count": int(counts.get(circle.id, 0)),
                "is_member": member is not None,
                "is_muted": is_muted,
                "muted_until": muted_until,
                "training_passed": training_passed,
            }
        )
    return result


@app.post("/circles/{circle_id}/join")
def join_peer_circle(circle_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    if peer_circles is None:
        raise HTTPException(status_code=503, detail="Peer circles are not available")
    circle = _get_circle_for_user(db, circle_id, current_user)
    training = (
        db.query(PeerCircleTraining)
        .filter(PeerCircleTraining.user_id == current_user.id)
        .first()
    )
    if not training or not training.passed:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "Complete Listening Training before joining a circle.",
                "training_url": peer_circles.TRAINING_URL,
            },
        )
    member = (
        db.query(PeerCircleMember)
        .filter(
            PeerCircleMember.circle_id == circle.id,
            PeerCircleMember.user_id == current_user.id,
        )
        .first()
    )
    if not member:
        member = PeerCircleMember(circle_id=circle.id, user_id=current_user.id, role="member")
        db.add(member)
        db.commit()
        logger.info("CIRCLE: user %s joined circle %s.", current_user.id, circle.id)
    return {"message": "Joined circle", "circle_id": circle.id, "joined": True}


@app.get("/circles/{circle_id}/messages")
def list_peer_circle_messages(circle_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    if peer_circles is None:
        raise HTTPException(status_code=503, detail="Peer circles are not available")
    circle = _get_circle_for_user(db, circle_id, current_user)
    member = (
        db.query(PeerCircleMember)
        .filter(
            PeerCircleMember.circle_id == circle.id,
            PeerCircleMember.user_id == current_user.id,
        )
        .first()
    )
    is_muted, muted_until = _circle_mute_state(member)
    rows = (
        db.query(PeerCircleMessage)
        .filter(PeerCircleMessage.circle_id == circle.id)
        .order_by(PeerCircleMessage.id.desc())
        .limit(100)
        .all()
    )
    rows.reverse()
    user_ids = {row.user_id for row in rows}
    names = {}
    if user_ids:
        names = {
            user.id: (user.name or "Member")
            for user in db.query(User).filter(User.id.in_(user_ids)).all()
        }
    messages = [
        {
            "id": row.id,
            "circle_id": row.circle_id,
            "user_id": row.user_id,
            "author_name": names.get(row.user_id, "Member"),
            "content": peer_circles.decrypt_content(row.content, row.is_encrypted),
            "flagged": bool(row.flagged),
            "created_at": row.created_at,
        }
        for row in rows
    ]
    return {
        "circle_id": circle.id,
        "is_member": member is not None,
        "is_muted": is_muted,
        "muted_until": muted_until,
        "messages": messages,
    }


@app.post("/circles/{circle_id}/messages")
def post_peer_circle_message(
    circle_id: int,
    payload: CircleMessageCreate,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    if peer_circles is None:
        raise HTTPException(status_code=503, detail="Peer circles are not available")
    circle = _get_circle_for_user(db, circle_id, current_user)
    member = (
        db.query(PeerCircleMember)
        .filter(
            PeerCircleMember.circle_id == circle.id,
            PeerCircleMember.user_id == current_user.id,
        )
        .first()
    )
    if not member:
        raise HTTPException(status_code=403, detail="Join this circle before posting.")

    is_muted, muted_until = _circle_mute_state(member)
    if is_muted:
        raise HTTPException(
            status_code=403,
            detail={
                "message": "You are muted for breaking the circle rules.",
                "muted_until": muted_until.isoformat(),
            },
        )

    clean_content = safe_sanitize(payload.content).strip()
    if not clean_content:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    scan = peer_circles.scan_message(clean_content)
    if scan["toxic"]:
        member.muted_until = datetime.now(timezone.utc) + timedelta(hours=peer_circles.MUTE_HOURS)
        db.commit()
        logger.warning(
            "CIRCLE MODERATION: toxic message rejected (circle %s, user %s); user muted for %s hours.",
            circle.id,
            current_user.id,
            peer_circles.MUTE_HOURS,
        )
        raise HTTPException(
            status_code=400,
            detail={
                "message": (
                    "Message rejected: toxic language is not allowed. "
                    f"You are muted for {peer_circles.MUTE_HOURS} hours."
                ),
                "muted_until": _as_utc(member.muted_until).isoformat(),
            },
        )

    flagged = False
    alert_id = None
    if scan["categories"]:
        alert = peer_circles.create_circle_crisis_alert(
            db,
            current_user,
            scan["categories"],
            scan["masked_excerpt"],
            scan["content_hash"],
        )
        flagged = True
        alert_id = alert.id

    row = PeerCircleMessage(
        circle_id=circle.id,
        user_id=current_user.id,
        content=peer_circles.encrypt_content(clean_content),
        is_encrypted=True,
        content_hash=scan["content_hash"],
        flagged=flagged,
        alert_id=alert_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "circle_id": row.circle_id,
        "user_id": row.user_id,
        "author_name": current_user.name or "Member",
        "content": clean_content,
        "flagged": bool(row.flagged),
        "alert_id": row.alert_id,
        "created_at": row.created_at,
    }


# =========================
# BOOKING ROUTES
# =========================

DEFAULT_SESSION_FEE = 1500

@app.post("/bookings")
@limiter.limit("10/minute")
def create_session_booking(
    request: Request,
    booking_data: BookingCreate, 
    db=Depends(get_db), 
    current_user=Depends(get_current_user)
):
    """
    Creates a new session booking with dynamic payment logic.
    Supports Simulation Mode (No Paybill) and Live Mode (FortPesa/Daraja).
    """
    
    # 1. Basic Validation & Authorization
    if current_user.user_type != "client":
        raise HTTPException(status_code=403, detail="Only clients may book sessions")
    
    therapist = get_user_by_id(db, booking_data.therapist_id)
    if not therapist or therapist.user_type != "therapist":
        raise HTTPException(status_code=404, detail="Therapist not found")
    
    if getattr(therapist, "verification_status", None) != "approved":
        raise HTTPException(status_code=400, detail="This therapist is not yet approved")

    # 2. GET PRICE FROM THERAPIST
    try:
        therapist_price = float(getattr(therapist, "price", DEFAULT_SESSION_FEE))
    except (ValueError, TypeError):
        therapist_price = DEFAULT_SESSION_FEE

    # Determine if we are in live (production) mode
    _config = db.query(PlatformConfig).first()
    is_live = bool(getattr(_config, "is_production_mode", False)) if _config else False

    # 3. DETERMINE PAYMENT MODE (Sponsored, Free Quota, University Pool, Paid)
    decision = determine_payment_mode(db, current_user, therapist_price)

    # Free and sponsored bookings do not need a phone number.
    phone_number = getattr(current_user, "phone_number", None)
    if isinstance(phone_number, str):
        phone_number = phone_number.strip() or None
    if decision["mode"] == "paid" and is_live and not phone_number:
        raise HTTPException(
            status_code=400,
            detail="Please add your phone number to your profile to enable M-Pesa payments.",
        )

    # 4. CREATE BOOKING OBJECT (Initial State)
    new_booking = SessionBooking(
        client_id=current_user.id,
        therapist_id=booking_data.therapist_id,
        scheduled_time=booking_data.scheduled_time,
        duration_minutes=getattr(booking_data, 'duration_minutes', 60),
        notes=getattr(booking_data, 'notes', ""),
        
        amount=float(decision["cost"]),       
        payment_mode=decision["mode"],
        
        # Default Status Logic
        status="confirmed" if decision["mode"] != "paid" else "pending_payment",
        payment_status="completed" if decision["mode"] != "paid" else "pending",
        
        platform_fee=0.0,
        therapist_earning=0.0,
        mpesa_checkout_id=None # Will be filled if live payment starts
    )
    
    db.add(new_booking)
    db.flush() # Get ID immediately

    # 5. APPLY COUNTERS (Increment free sessions/university pool)
    apply_payment_decision(db, current_user, new_booking, decision)

    # 6. HANDLE PAYMENT INITIATION (The Critical Part)
    if decision["mode"] == "paid":
        try:
            if is_live:
                #  LIVE MODE: Trigger Real STK Push via FortPesa/Daraja
                print(f" Initiating LIVE STK Push for Booking #{new_booking.id}...")
                
                # We need to run this synchronously here or use background task
                # For simplicity in this block, we call the helper directly
                payment_result = initiate_mpesa_payment_sync(
                    db=db,
                    phone_number=phone_number,
                    amount=decision["cost"],
                    reference=f"BK-{new_booking.id}",
                    description=f"Session with {therapist.name}"
                )

                if payment_result.get("success"):
                    # Store Checkout ID for Webhook correlation
                    new_booking.mpesa_checkout_id = payment_result.get("checkout_id")
                    new_booking.status = "awaiting_payment"
                    db.commit()
                    
                    return {
                        "booking_id": new_booking.id,
                        "status": "awaiting_payment",
                        "payment_mode": "live_mpessa",
                        "message": "STK Push sent! Please enter your PIN on your phone.",
                        "requires_payment": True,
                        "checkout_id": new_booking.mpesa_checkout_id
                    }
                else:
                    # Payment Initiation Failed
                    new_booking.status = "payment_failed"
                    db.commit()
                    raise HTTPException(
                        status_code=400, 
                        detail=f"Payment initiation failed: {payment_result.get('message')}"
                    )
            else:
                #  SIMULATION MODE: Mock Success (For Testing Without Paybill)
                print(f" [SIMULATION] Processing KSh {decision['cost']} for Booking #{new_booking.id}...")
                
                # Simulate network delay
                time.sleep(1) 
                
                mock_checkout_id = f"SIMP-{new_booking.id}-{int(time.time())}"
                new_booking.mpesa_checkout_id = mock_checkout_id
                new_booking.status = "confirmed" # Auto-confirm in sim mode
                new_booking.payment_status = "completed"
                db.commit()
                
                return {
                    "booking_id": new_booking.id,
                    "status": "confirmed",
                    "payment_mode": "simulation",
                    "amount_charged": decision["cost"],
                    "message": "Simulated Payment Successful. (No real money moved)",
                    "requires_payment": False
                }

        except Exception as e:
            # Rollback booking creation if payment setup crashes
            db.rollback()
            print(f" Booking/Payment Error: {e}")
            raise HTTPException(status_code=500, detail=f"System error processing payment: {e!s}")

    else:
        #  FREE / SPONSORED PATH
        # Commit the counters and booking state
        db.commit()
        
        # Notify Therapist (Non-blocking)
        try:
            create_notification(
                db, 
                user_id=booking_data.therapist_id, 
                message=f"New booking from {current_user.name} ({decision['mode']})", 
                type="booking"
            )
        except Exception:
            logging.exception("Failed to notify therapist for booking %s", new_booking.id)

        return {
            "booking_id": new_booking.id,
            "status": "confirmed",
            "payment_mode": decision["mode"],
            "amount_charged": 0,
            "message": decision["reason"],
            "requires_payment": False
        }

@app.get("/bookings/me")
def get_my_bookings(db=Depends(get_db), current_user=Depends(get_current_user)):
    try:
        bookings = (
            db.query(SessionBooking)
            .options(
                joinedload(SessionBooking.client),
                joinedload(SessionBooking.therapist),
            )
            .filter(
                (SessionBooking.client_id == current_user.id)
                | (SessionBooking.therapist_id == current_user.id)
            )
            .order_by(SessionBooking.scheduled_time.asc())
            .all()
        )
        result = []
        for booking in bookings:
            client = booking.client
            therapist = booking.therapist
            result.append({"id": booking.id, "client_id": booking.client_id, "therapist_id": booking.therapist_id, "scheduled_time": booking.scheduled_time.isoformat() if booking.scheduled_time else None, "status": booking.status, "amount": booking.amount, "payment_status": booking.payment_status, "platform_fee": getattr(booking, "platform_fee", 0), "therapist_earning": getattr(booking, "therapist_earning", 0), "client_name": get_display_name(client), "therapist_name": get_display_name(therapist)})
        return result
    except Exception as exc:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Internal Server Error: {exc!s}")

@app.get("/bookings/{booking_id}")
def read_booking(booking_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    booking = get_booking_by_id(db, booking_id)
    if not booking or current_user.id not in {booking.client_id, booking.therapist_id}: raise HTTPException(status_code=404, detail="Booking not found")
    client = get_user_by_id(db, booking.client_id)
    therapist = get_user_by_id(db, booking.therapist_id)
    return {"id": booking.id, "client_id": booking.client_id, "therapist_id": booking.therapist_id, "scheduled_time": booking.scheduled_time, "status": booking.status, "amount": booking.amount, "payment_status": booking.payment_status, "platform_fee": getattr(booking, "platform_fee", 0), "therapist_earning": getattr(booking, "therapist_earning", 0), "client_name": get_display_name(client), "therapist_name": get_display_name(therapist)}

@app.get("/bookings/{booking_id}/video-room")
def get_video_room(booking_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    booking = get_booking_by_id(db, booking_id)
    if not booking or current_user.id not in {booking.client_id, booking.therapist_id}: raise HTTPException(status_code=404, detail="Booking not found")
    room_id = getattr(booking, "video_room_id", None)
    if not room_id:
        room_id = f"mecac-session-{secrets.token_urlsafe(8)}"
        set_if_exists(booking, "video_room_id", room_id)
        db.commit()
        db.refresh(booking)
    return {"room_id": room_id, "booking_id": booking.id}


# =========================
# PAYMENT ROUTES
# =========================

PLATFORM_COMMISSION_RATE = 0.15

@app.post("/payments/simulate")
def process_payment(payment: PaymentRequest, db=Depends(get_db), current_user=Depends(get_current_user)):
    
    # 1. Fetch Booking
    booking = get_booking_by_id(db, payment.booking_id)
    if not booking or booking.client_id != current_user.id:
        raise HTTPException(status_code=403, detail="Unauthorized booking payment")

    # 2. CHECK IF PAYMENT IS ACTUALLY REQUIRED
    if booking.payment_mode != "paid":
        raise HTTPException(
            status_code=400, 
            detail=f"This session was covered by '{booking.payment_mode}'. No payment required."
        )
    if os.getenv("ENVIRONMENT") != "development":
        raise HTTPException(
              status_code=403, 
              detail="Simulation disabled in production")

    # 3. CHECK GLOBAL TOGGLE (Safety Net)
    if not is_feature_enabled("payments_enabled"):
        # This shouldn't happen if logic above worked, but keep it for safety
        raise HTTPException(status_code=503, detail="Payments are temporarily unavailable.")

    # 4. PROCESS SIMULATED PAYMENT
    amount = float(booking.amount)
    result = simulate_payment(payment.phone, amount)
    
    if result.get("success"):
        booking.payment_status = "completed"
        
        # Calculate Fees
        platform_fee = int(amount * PLATFORM_COMMISSION_RATE)
        therapist_earning = amount - platform_fee
        
        booking.platform_fee = platform_fee
        booking.therapist_earning = therapist_earning
        
        add_to_wallet(db, booking.therapist_id, therapist_earning)
        db.commit()
        
        create_notification(db, user_id=current_user.id, message=f"Payment of KSh {amount} confirmed.", type="payment")
        create_notification(db, user_id=booking.therapist_id, message=f"Earning added: KSh {therapist_earning}", type="payment")
        
    return result

# =========================
# MAFO WEBHOOK ROUTES
# =========================

@app.post("/webhooks/paystack")
async def paystack_webhook(request: Request, db=Depends(get_db)):
    """Receive and verify Paystack webhook events before processing."""
    secret = os.getenv("PAYSTACK_SECRET_KEY") or os.getenv("PAYSTACK_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="Paystack webhook secret not configured")

    raw_body = await request.body()
    signature = request.headers.get("x-paystack-signature", "")
    computed = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    if not hmac.compare_digest(computed, signature):
        raise HTTPException(status_code=401, detail="Invalid Paystack signature")

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    result = _handle_webhook("paystack", payload, db)
    logging.info("Paystack webhook processed: %s", payload.get("event"))
    return result


@app.post("/webhooks/daraja")
async def daraja_webhook(request: Request, db=Depends(get_db)):
    """Receive Daraja (M-Pesa) callback. Verifies shared secret if configured."""
    secret = os.getenv("MPESA_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="M-Pesa webhook secret not configured")

    provided = request.headers.get("x-webhook-secret") or request.query_params.get("secret")
    if not provided or not hmac.compare_digest(str(provided), secret):
        raise HTTPException(status_code=401, detail="Invalid webhook secret")

    raw_body = await request.body()
    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    result = _handle_webhook("daraja", payload, db)
    logging.info("Daraja webhook processed")
    return result


# =========================
# MOOD ROUTES
# =========================

@app.get("/mood/entries", response_model=list[MoodEntryResponse])
def get_my_moods(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients can track moods")
    return get_recent_moods(db, current_user.id)

@app.post("/mood/log", response_model=MoodEntryResponse)
def log_mood(mood: MoodEntryCreate, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients can track moods")
    new_entry = log_mood_entry(db, current_user.id, mood.dict())
    return new_entry

class MoodLogSimple(BaseModel):
    mood: str
    note: str | None = None

@app.get("/moods/today")
def get_mood_today(db=Depends(get_db), current_user=Depends(get_current_user)):
    start_of_today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    entry = db.query(MoodEntry).filter(MoodEntry.client_id == current_user.id, MoodEntry.entry_date >= start_of_today).order_by(MoodEntry.entry_date.desc()).first()
    if not entry: return {"logged": False, "mood": None}
    return {"logged": True, "mood": entry.mood_score, "note": entry.note, "entry_date": entry.entry_date}

@app.get("/moods/week")
def get_mood_week(db=Depends(get_db), current_user=Depends(get_current_user)):
    week_ago = (datetime.utcnow() - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
    entries = db.query(MoodEntry).filter(MoodEntry.client_id == current_user.id, MoodEntry.entry_date >= week_ago).order_by(MoodEntry.entry_date.asc()).all()
    return [{"date": entry.entry_date.date().isoformat() if entry.entry_date else None, "mood": entry.mood_score, "note": entry.note} for entry in entries if entry.entry_date]

@app.post("/moods")
def log_mood_simple(payload: MoodLogSimple, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients can track moods")
    clean_note = safe_sanitize(payload.note) if payload.note else None
    new_entry = log_mood_entry(db, current_user.id, {"mood_score": payload.mood, "note": clean_note})
    return {"logged": True, "mood": new_entry.mood_score, "note": new_entry.note, "entry_date": new_entry.entry_date}


# =========================
# WEBSOCKET ROUTES
# =========================

@app.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: int):
    auth_header = websocket.headers.get("authorization")
    token = None
    if auth_header and auth_header.startswith("Bearer "): token = auth_header.split(" ", 1)[1]
    else: token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=1008)
        return
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id = payload.get("user_id")
        token_user_type = payload.get("user_type")
        if user_id is None or token_user_type is None: raise JWTError()
    except JWTError:
        await websocket.close(code=1008)
        return
    db = SessionLocal()
    try:
        user = get_user_by_id(db, user_id)
        booking = get_booking_by_id(db, room_id)
        if (
            not user
            or not user.is_active
            or user.user_type != token_user_type
            or not booking
            or user_id not in {booking.client_id, booking.therapist_id}
        ):
            await websocket.close(code=1008)
            return
    finally: db.close()
    await manager.connect(websocket, room_id)
    try:
        while True:
            data = await websocket.receive_text()
            await manager.broadcast_to_room(room_id, f"room:{room_id}:{data}", websocket)
    except WebSocketDisconnect: manager.disconnect(websocket, room_id)


# =========================
# REVIEW ROUTES
# =========================

@app.post("/reviews", response_model=ReviewResponse)
def submit_review(review: ReviewCreate, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients can submit reviews")
    review.comment = safe_sanitize(review.comment)
    booking = get_booking_by_id(db, review.booking_id)
    if not booking or booking.client_id != current_user.id: raise HTTPException(status_code=403, detail="Unauthorized to review this booking")
    if booking.status != "completed": raise HTTPException(status_code=400, detail="Can only review completed sessions")
    if booking.therapist_id != review.therapist_id: raise HTTPException(status_code=400, detail="Therapist ID mismatch")
    existing = get_review_by_booking(db, review.booking_id)
    if existing: raise HTTPException(status_code=400, detail="You already reviewed this session")
    review_data = review.dict()
    review_data["client_id"] = current_user.id
    return create_review(db, review_data)

@app.get("/reviews/therapist/{therapist_id}", response_model=list[PublicReviewResponse])
def get_therapist_reviews(therapist_id: int, db=Depends(get_db)):
    """
    SEC-07 FIX: Strips client_id from public review responses.
    """
    reviews = db.query(Review).filter(
        Review.therapist_id == therapist_id
    ).order_by(Review.created_at.desc()).limit(10).all()
    
    # Map to Safe Response (Explicitly excluding client_id)
    safe_reviews = [
        {
            "id": r.id,
            "rating": r.rating,
            "comment": r.comment,
            "created_at": r.created_at
        }
        for r in reviews
    ]
    
    return safe_reviews


@app.get("/reviews/me", response_model=list[ReviewResponse])
def get_my_reviews(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients have reviews")
    return db.query(Review).filter(Review.client_id == current_user.id).order_by(Review.created_at.desc()).all()


# =========================
# NOTIFICATION ROUTES
# =========================

@app.get("/notifications/me", response_model=list[NotificationResponse])
def get_my_notifications(db=Depends(get_db), current_user=Depends(get_current_user)):
    return get_user_notifications(db, current_user.id)

@app.get("/notifications/unread-count")
def get_my_unread_count(db=Depends(get_db), current_user=Depends(get_current_user)):
    count = get_unread_count(db, current_user.id)
    return {"count": count}

@app.put("/notifications/{notification_id}/read")
def read_notification(notification_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    notification = mark_notification_read(db, notification_id)
    if not notification: raise HTTPException(status_code=404, detail="Notification not found")
    if notification.user_id != current_user.id: raise HTTPException(status_code=403, detail="Unauthorized")
    return {"message": "Marked as read"}

@app.put("/notifications/read-all")
def read_all_notifications(db=Depends(get_db), current_user=Depends(get_current_user)):
    mark_all_notifications_read(db, current_user.id)
    return {"message": "All notifications marked as read"}


# =========================
# ADMIN ROUTES
# =========================

def require_admin(current_user=Depends(get_current_user)):
    if current_user.user_type != "admin": raise HTTPException(status_code=403, detail="Admin access required")
    return current_user

@app.get("/admin/crisis-alerts", response_model=list[CrisisAlertResponse])
def admin_list_crisis_alerts(status: str | None = None, skip: int = 0, limit: int = 50, db=Depends(get_db), admin=Depends(require_admin)):
    if CrisisAlert is None:
        raise HTTPException(status_code=503, detail="Crisis alerts are not available")
    allowed_statuses = {"open", "reviewed", "resolved", "escalated"}
    if status is not None:
        status = status.strip().lower()
        if status not in allowed_statuses:
            raise HTTPException(status_code=400, detail="Invalid status. Use open, reviewed, escalated or resolved")
    skip = max(0, skip)
    limit = max(1, min(limit, 200))
    query = db.query(CrisisAlert)
    if status:
        query = query.filter(CrisisAlert.status == status)
    return query.order_by(CrisisAlert.created_at.desc(), CrisisAlert.id.desc()).offset(skip).limit(limit).all()

@app.patch("/admin/crisis-alerts/{alert_id}", response_model=CrisisAlertResponse)
def admin_update_crisis_alert(alert_id: int, payload: CrisisAlertUpdate, db=Depends(get_db), admin=Depends(require_admin)):
    if CrisisAlert is None:
        raise HTTPException(status_code=503, detail="Crisis alerts are not available")
    alert = db.query(CrisisAlert).filter(CrisisAlert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Crisis alert not found")
    alert.status = payload.status
    alert.assigned_to = admin.id
    if payload.status == "resolved":
        if alert.resolved_at is None:
            alert.resolved_at = datetime.now(timezone.utc)
    else:
        alert.resolved_at = None
    db.commit()
    db.refresh(alert)
    logger.info("Crisis alert %s marked as %s by admin %s", alert.id, alert.status, admin.id)
    return alert


@app.patch("/admin/alerts/{alert_id}/resolve")
@app.patch("/admin/crisis-alerts/{alert_id}/resolve")
def admin_resolve_alert(
    alert_id: int,
    payload: AlertResolveRequest | None = None,
    notes: str | None = None,
    false_positive: bool | None = None,
    db=Depends(get_db),
    admin=Depends(require_admin),
):
    if CrisisAlert is None:
        raise HTTPException(status_code=503, detail="Crisis alerts are not available")
    alert = db.query(CrisisAlert).filter(CrisisAlert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Crisis alert not found")
    notes_value = notes
    false_positive_value = false_positive
    if payload is not None:
        if payload.notes is not None:
            notes_value = payload.notes
        if payload.false_positive is not None:
            false_positive_value = payload.false_positive
    alert.status = "resolved"
    alert.resolved_at = datetime.now(timezone.utc)
    alert.resolution_notes = notes_value or ""
    alert.is_false_positive = bool(false_positive_value)
    alert.assigned_to = admin.id
    db.commit()
    db.refresh(alert)
    logger.info(
        "Crisis alert %s resolved by admin %s (false_positive=%s)",
        alert.id,
        admin.id,
        alert.is_false_positive,
    )
    return {
        "message": "Alert resolved",
        "alert_id": alert.id,
        "status": alert.status,
        "assigned_to": alert.assigned_to,
        "resolution_notes": alert.resolution_notes,
        "is_false_positive": alert.is_false_positive,
        "resolved_at": alert.resolved_at,
    }

@app.get("/admin/stats", response_model=AdminStatsResponse)
def admin_get_stats(db=Depends(get_db), admin=Depends(require_admin)):
    return get_admin_stats(db)

@app.get("/admin/analytics/timeseries")
def get_admin_analytics(days: int = 30, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "admin": raise HTTPException(status_code=403, detail="Admin access required")
    days = max(1, min(days, 365))
    start_date = datetime.utcnow() - timedelta(days=days)
    revenue_query = db.query(func.date(SessionBooking.scheduled_time).label("date"), func.sum(SessionBooking.amount).label("revenue"), func.count(SessionBooking.id).label("bookings")).filter(SessionBooking.status == "completed", SessionBooking.scheduled_time >= start_date).group_by(func.date(SessionBooking.scheduled_time)).all()
    revenue_dict = {str(row.date): {"revenue": float(row.revenue or 0), "bookings": int(row.bookings or 0)} for row in revenue_query}
    users_query = db.query(func.date(User.created_at).label("date"), func.count(User.id).label("count")).filter(User.created_at >= start_date).group_by(func.date(User.created_at)).all()
    users_dict = {str(row.date): int(row.count or 0) for row in users_query}
    rage_query = db.query(func.date(RageRoomBooking.scheduled_time).label("date"), func.count(RageRoomBooking.id).label("count"), func.sum(RageRoomBooking.amount).label("revenue")).filter(RageRoomBooking.scheduled_time >= start_date, RageRoomBooking.payment_status == "completed").group_by(func.date(RageRoomBooking.scheduled_time)).all()
    rage_dict = {str(row.date): {"count": int(row.count or 0), "revenue": float(row.revenue or 0)} for row in rage_query}
    timeline = []
    for i in range(days):
        current_date = (datetime.utcnow() - timedelta(days=days - 1 - i)).date()
        date_str = current_date.isoformat()
        revenue_data = revenue_dict.get(date_str, {"revenue": 0, "bookings": 0})
        rage_data = rage_dict.get(date_str, {"count": 0, "revenue": 0})
        timeline.append({"date": date_str, "revenue": revenue_data["revenue"], "bookings": revenue_data["bookings"], "new_users": users_dict.get(date_str, 0), "rage_bookings": rage_data["count"], "rage_revenue": rage_data["revenue"]})
    return timeline

@app.get("/admin/users", response_model=list[AdminUserResponse])
def admin_list_users(user_type: str | None = None, search: str | None = None, db=Depends(get_db), admin=Depends(require_admin)):
    return get_all_users(db, user_type=user_type, search=search)

@app.get("/admin/users/{user_id}", response_model=AdminUserResponse)
def admin_get_user(user_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    user = get_user_by_id(db, user_id)
    if not user: raise HTTPException(status_code=404, detail="User not found")
    return user

@app.put("/admin/users/{user_id}/toggle-active")
def admin_toggle_user(user_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    user = toggle_user_active(db, user_id)
    if not user: raise HTTPException(status_code=404, detail="User not found")
    return {"message": f"User {'activated' if user.is_active else 'deactivated'} successfully", "user_id": user.id, "is_active": user.is_active}

@app.patch("/admin/users/{user_id}/verify")
def admin_verify_user(user_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    user = get_user_by_id(db, user_id)
    if not user: raise HTTPException(status_code=404, detail="User not found")
    user.is_verified = not bool(getattr(user, "is_verified", False))
    db.commit()
    db.refresh(user)
    if getattr(user, "user_type", None) == "therapist":
        delete_cache("mecac:cache:therapists_list")
    return {"message": f"User {'verified' if user.is_verified else 'unverified'} successfully", "user_id": user.id, "is_verified": user.is_verified}

@app.get("/admin/export/users")
def admin_export_users(db=Depends(get_db), admin=Depends(require_admin)):
    users = get_all_users(db)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Email", "Name", "Type", "Active", "Terms Accepted", "Created At"])
    for user in users:
        writer.writerow([user.id, user.email, user.name or "N/A", user.user_type, "Yes" if user.is_active else "No", "Yes" if getattr(user, "terms_accepted", False) else "No", user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else "N/A"])
    output.seek(0)
    return Response(content=output.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=users_export.csv"})

@app.put("/admin/therapists/{user_id}/approve")
def admin_approve_therapist(user_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    user = get_user_by_id(db, user_id)
    if not user or user.user_type != "therapist": raise HTTPException(status_code=404, detail="Therapist not found")
    set_if_exists(user, "verification_status", "approved")
    db.commit()
    if getattr(user, 'user_type', None) == 'therapist':
        delete_cache("mecac:cache:therapists_list")
        logger.debug("Cache invalidated: therapists_list")
    db.refresh(user)
    create_notification(db, user_id=user.id, message="Your therapist account has been approved! You can now accept clients.", type="system")
    return {"message": "Therapist approved", "user_id": user.id}

@app.put("/admin/therapists/{user_id}/reject")
def admin_reject_therapist(user_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    user = get_user_by_id(db, user_id)
    if not user or user.user_type != "therapist": raise HTTPException(status_code=404, detail="Therapist not found")
    set_if_exists(user, "verification_status", "rejected")
    db.commit()
    db.refresh(user)
    create_notification(db, user_id=user.id, message="Your therapist application has been rejected. Please contact support.", type="system")
    return {"message": "Therapist rejected", "user_id": user.id}

@app.get("/admin/therapists/pending", response_model=list[TherapistVerificationResponse])
def admin_get_pending_therapists(db=Depends(get_db), admin=Depends(require_admin)):
    return db.query(User).filter(User.user_type == "therapist", User.verification_status == "pending").order_by(User.created_at.desc()).all()

@app.get("/admin/bookings")
def admin_get_all_bookings(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "admin": raise HTTPException(status_code=403, detail="Admin access required")
    bookings = db.query(SessionBooking).order_by(SessionBooking.scheduled_time.desc()).limit(100).all()
    result = []
    for booking in bookings:
        client = get_user_by_id(db, booking.client_id)
        therapist = get_user_by_id(db, booking.therapist_id)
        result.append({"id": booking.id, "client_name": get_display_name(client), "therapist_name": get_display_name(therapist), "scheduled_time": booking.scheduled_time, "amount": booking.amount, "status": booking.status, "payment_status": booking.payment_status})
    return result

@app.put("/admin/bookings/{booking_id}/refund")
def refund_booking(booking_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "admin": raise HTTPException(status_code=403, detail="Admin access required")
    booking = get_booking_by_id(db, booking_id)
    if not booking: raise HTTPException(status_code=404, detail="Booking not found")
    set_if_exists(booking, "status", "refunded")
    set_if_exists(booking, "payment_status", "refunded")
    db.commit()
    db.refresh(booking)
    return {"success": True, "message": "Booking refunded successfully"}

@app.post("/admin/withdraw-platform-earnings")
def admin_withdraw_earnings(amount: int, destination: str, account_details: str, db=Depends(get_db), admin=Depends(require_admin)):
    if amount <= 0: raise HTTPException(status_code=400, detail="Amount must be greater than zero")
    withdrawal = PlatformWithdrawal(amount=amount, destination=destination, account_details=account_details, status="pending", requested_by=admin.id)
    db.add(withdrawal)
    db.commit()
    return {"message": f"Withdrawal request of KSh {amount} submitted successfully", "withdrawal_id": withdrawal.id}

@app.get("/admin/withdrawals")
def admin_list_withdrawals(db=Depends(get_db), admin=Depends(require_admin)):
    withdrawals = get_all_withdrawals(db)
    return [serialize_withdrawal(w) for w in withdrawals]

@app.put("/admin/withdrawals/{withdrawal_id}/status")
def admin_update_withdrawal_status(withdrawal_id: int, status: str, db=Depends(get_db), admin=Depends(require_admin)):
    withdrawal = update_withdrawal_status(db, withdrawal_id, status)
    if not withdrawal: raise HTTPException(status_code=404, detail="Withdrawal not found")
    return serialize_withdrawal(withdrawal)


# =========================
# RAGE ROOM ROUTES
# =========================

CACHE_KEY_RAGE_ROOMS = "mecac:cache:rage_rooms"
RAGE_ROOMS_TTL = 300  # 5 minutes

@app.get("/rage-rooms")
def list_rage_rooms(db=Depends(get_db)):
    """
    Returns active rage rooms with their packages, cached in Redis.
    """
    # 1. Check Cache
    cached_data = get_cache(CACHE_KEY_RAGE_ROOMS)
    
    if cached_data is not None:
        logger.debug("Cache HIT for rage_rooms")
        return cached_data

    # 2. Cache MISS -> Query DB
    logger.debug("Cache MISS for rage_rooms. Querying DB...")
    rooms = db.query(RageRoom).filter(RageRoom.is_active == True).all()
    
    result = []
    for room in rooms:
        packages = (
            db.query(RageRoomPackage)
            .filter(RageRoomPackage.rage_room_id == room.id)
            .all()
        )
        
        result.append({
            "id": room.id,
            "name": room.name,
            "location": room.location,
            "description": room.description,
            "capacity": getattr(room, "capacity", None),
            "price_per_hour": getattr(room, "price_per_hour", None),
            "available_days": room.available_days,
            "available_hours": room.available_hours,
            "image_url": getattr(room, "image_url", None),
            "packages": [
                {
                    "id": package.id,
                    "name": package.name,
                    "description": package.description,
                    "duration_minutes": package.duration_minutes,
                    "price": package.price,
                    "student_price": getattr(package, "student_price", None),
                    "tier": getattr(package, "tier", "standard"),
                }
                for package in packages
            ],
        })

    # 3. Save to Cache
    set_cache(CACHE_KEY_RAGE_ROOMS, result, ttl=RAGE_ROOMS_TTL)
    
    return result

@app.post("/rage-rooms")
def create_rage_room(name: str = Form(...), location: str = Form(...), description: str = Form(""), capacity: int = Form(4), price_per_hour: float = Form(0), available_days: str = Form("Monday,Tuesday,Wednesday,Thursday,Friday,Saturday,Sunday"), available_hours: str = Form("9:00 AM - 9:00 PM"), image: UploadFile = File(None), db=Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.user_type != "admin": raise HTTPException(status_code=403, detail="Admin access required")
    image_url = None
    if image and image.filename:
        contents = image.file.read()
        if len(contents) > 2 * 1024 * 1024: raise HTTPException(status_code=413, detail="Image too large. Maximum size is 2MB.")
        file_extension = image.filename.rsplit(".", 1)[-1].lower() if "." in image.filename else "jpg"
        allowed_extensions = ["jpg", "jpeg", "png", "webp"]
        if file_extension not in allowed_extensions: raise HTTPException(status_code=400, detail="Only JPG, PNG, WEBP images are allowed")
        safe_filename = f"room_{int(datetime.now().timestamp())}.{file_extension}"
        physical_path = os.path.join(ROOM_IMAGE_DIR, safe_filename)
        relative_path = os.path.relpath(physical_path, BASE_DIR).replace("\\", "/")
        image_url = f"/{relative_path}"
        with open(physical_path, "wb") as f: f.write(contents)
    room_data = {"name": name, "location": location, "description": description, "capacity": capacity, "price_per_hour": price_per_hour, "available_days": available_days, "available_hours": available_hours, "is_active": True, "owner_id": current_user.id}
    room = create_with_columns(RageRoom, room_data)
    if image_url: set_if_exists(room, "image_url", image_url)
    db.add(room)
    db.commit()
    delete_cache("mecac:cache:rage_rooms")
    logger.debug("Cache invalidated: rage_rooms")
    db.refresh(room)
    return {"id": room.id, "message": "Rage room registered", "image_url": getattr(room, "image_url", image_url)}

@app.post("/rage-rooms/{room_id}/packages")
def add_rage_room_package(room_id: int, pkg: PackageIn, db=Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.user_type != "admin": raise HTTPException(status_code=403, detail="Admin access required")
    room = db.query(RageRoom).filter(RageRoom.id == room_id).first()
    if not room: raise HTTPException(status_code=404, detail="Rage room not found")
    package_data = {"rage_room_id": room_id, "name": pkg.name, "description": pkg.description, "duration_minutes": pkg.duration_minutes, "price": pkg.price, "student_price": pkg.student_price, "tier": pkg.tier}
    package = create_with_columns(RageRoomPackage, package_data)
    db.add(package)
    db.commit()
    db.refresh(package)
    return {"message": "Package added", "package_id": package.id}

@app.post("/rage-rooms/book")
def book_rage_room(payload: RageRoomBookRequest, db=Depends(get_db), current_user=Depends(get_current_user)):
    room = db.query(RageRoom).filter(RageRoom.id == payload.rage_room_id, RageRoom.is_active == True).first()
    if not room: raise HTTPException(status_code=404, detail="Rage room not found")
    package = db.query(RageRoomPackage).filter(RageRoomPackage.id == payload.package_id, RageRoomPackage.rage_room_id == room.id).first()
    if not package: raise HTTPException(status_code=404, detail="Rage room package not found")
    amount = float(getattr(package, "price", 0) or 0)
    is_student_rate = False
    student_price = getattr(package, "student_price", None)
    if payload.use_student_rate and getattr(current_user, "is_verified_student", False) and student_price is not None:
        amount = float(student_price)
        is_student_rate = True
    booking_data = {"client_id": current_user.id, "rage_room_id": room.id, "package_id": package.id, "scheduled_time": payload.scheduled_time, "amount": amount, "payment_status": "pending", "status": "pending", "is_student_rate": is_student_rate, "signer_name": safe_sanitize(payload.signer_name), "signer_id_number": safe_sanitize(payload.signer_id_number), "waiver_signed_at": datetime.utcnow()}
    booking = create_with_columns(RageRoomBooking, booking_data)
    db.add(booking)
    db.commit()
    db.refresh(booking)
    create_notification(db, user_id=current_user.id, message=f"Rage room booking created for {room.name}. Complete payment to confirm.", type="rage_room")
    return {"booking_id": booking.id, "amount": amount, "status": "pending", "message": "Booking created. Proceed to payment."}

@app.post("/rage-rooms/pay")
def pay_rage_room_booking(booking_id: int, phone: str, db=Depends(get_db), current_user=Depends(get_current_user)):
    owner_column = get_rage_room_owner_column()
    if not owner_column: raise HTTPException(status_code=500, detail="RageRoomBooking model is missing owner column")
    booking = db.query(RageRoomBooking).filter(RageRoomBooking.id == booking_id, getattr(RageRoomBooking, owner_column) == current_user.id).first()
    if not booking: raise HTTPException(status_code=404, detail="Booking not found")
    payment_status = getattr(booking, "payment_status", "pending")
    if payment_status == "completed": return {"success": True, "message": "Payment already completed."}
    amount = float(getattr(booking, "amount", 0) or 0)
    if amount <= 0: raise HTTPException(status_code=400, detail="Invalid booking amount")
    result = simulate_payment(phone, amount)
    if result.get("success"):
        set_if_exists(booking, "payment_status", "completed")
        set_if_exists(booking, "status", "confirmed")
        db.commit()
        create_notification(db, user_id=current_user.id, message=f"Rage room payment of KSh {amount} confirmed.", type="rage_room")
    return result

@app.get("/rage-rooms/bookings/me")
def my_rage_room_bookings(db=Depends(get_db), current_user=Depends(get_current_user)):
    owner_column = get_rage_room_owner_column()
    if not owner_column: return []
    bookings = db.query(RageRoomBooking).filter(getattr(RageRoomBooking, owner_column) == current_user.id).order_by(RageRoomBooking.id.desc()).all()
    result = []
    for booking in bookings:
        package_id = getattr(booking, "package_id", None)
        room_id = getattr(booking, "rage_room_id", getattr(booking, "room_id", None))
        package = db.get(RageRoomPackage, package_id) if package_id else None
        room = db.get(RageRoom, room_id) if room_id else None
        result.append({"id": booking.id, "package_name": getattr(package, "name", "Rage Room Package") if package else "Rage Room Package", "room_name": getattr(room, "name", "Rage Room") if room else "Rage Room", "scheduled_time": getattr(booking, "scheduled_time", None), "amount": float(getattr(booking, "amount", 0) or 0), "payment_status": getattr(booking, "payment_status", "pending"), "status": getattr(booking, "status", "pending"), "is_student_rate": bool(getattr(booking, "is_student_rate", False))})
    return result


# =========================
# AI ROUTES
# =========================

MECAC_SYSTEM_PROMPT = """You are a compassionate AI mental health support companion for Mecac, a professional mental health platform.

Your Core Rules:
1. NEVER output raw JSON, curly brackets {}, or code blocks. Just output plain text.
2. NEVER provide clinical diagnoses or replace professional therapy.
3. If someone expresses thoughts of self-harm, immediately provide crisis resources (Befrienders Kenya: 0722 178 177).
4. Remind users that you are an AI support tool, not a replacement for their therapist.

Formatting and Style Rules (CRITICAL):
- Keep responses SHORT and concise (max 3-4 short sentences or a brief list).
- Use bold text to emphasize key actions, important words, or steps.
- Use bullet points (-) for lists instead of numbered lists when possible.
- Always use Kenyan English spelling and cultural references.
- Be warm, empathetic, and conversational. Never robotic or clinical.
- End with a gentle question or encouragement to keep the conversation going."""

async def generate_ai_response(messages: list[dict]):
    if client is None:
        yield "AI support is temporarily unavailable. Please configure GROQ_API_KEY or OPENAI_API_KEY."
        return
    try:
        stream = await client.chat.completions.create(model="openai/gpt-oss-20b", messages=messages, max_tokens=400, temperature=0.7, stream=True)
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content: yield chunk.choices[0].delta.content
    except Exception as exc: yield f"Error: {exc!s}"

@app.post("/ai/chat")
@limiter.limit("10/minute")
async def ai_chat(request: Request, chat_request: AIChatRequest, db=Depends(get_db), current_user=Depends(get_current_user)):
    user_message = ""
    if chat_request.messages: user_message = safe_sanitize(chat_request.messages[-1].content)
    if detect_crisis(user_message): return {"message": KENYA_CRISIS_RESOURCES, "response": KENYA_CRISIS_RESOURCES, "crisis_detection": True}
    raw_history = get_ai_chat_history(db, current_user.id, limit=10)
    history_asc = list(reversed(raw_history)) if raw_history else []
    context_messages = [{"role": message.role, "content": message.content} for message in history_asc[-10:]]
    messages = [{"role": "system", "content": MECAC_SYSTEM_PROMPT}, *context_messages, {"role": "user", "content": user_message}]
    full_response = ""
    async for chunk in generate_ai_response(messages): full_response += chunk
    save_ai_message(db, current_user.id, "user", user_message)
    save_ai_message(db, current_user.id, "assistant", full_response)
    return {"message": full_response, "response": full_response, "crisis_detection": False}

@app.get("/ai/history", response_model=list[AiChatHistoryResponse])
def get_chat_history(db=Depends(get_db), current_user=Depends(get_current_user)):
    history = get_ai_chat_history(db, current_user.id, limit=20)
    return list(reversed(history))

@app.delete("/ai/history")
def clear_chat_history(db=Depends(get_db), current_user=Depends(get_current_user)):
    messages = db.query(AiChatMessage).filter(AiChatMessage.user_id == current_user.id).all()
    for message in messages: db.delete(message)
    db.commit()
    return {"message": "Chat history cleared"}

@app.post("/ai/therapist/soap")
async def generate_soap_note(req: SOAPRequest, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can use the AI agent")
    booking = get_booking_by_id(db, req.booking_id)
    if not booking or booking.therapist_id != current_user.id: raise HTTPException(status_code=403, detail="Unauthorized booking")
    messages = get_messages_by_room(db, req.booking_id, skip=0, limit=100)
    chat_transcript = "\n".join([f"{message.sender_type}: {message.content}" for message in messages])
    rough_notes = safe_sanitize(req.rough_notes)
    if not chat_transcript and not rough_notes: raise HTTPException(status_code=400, detail="No chat history or rough notes to analyze.")
    prompt = f"""
You are an expert clinical AI assistant drafting a SOAP note for a licensed therapist in Kenya.
Based on the chat transcript and the therapist's rough notes, draft a professional SOAP note.
Use objective, clinical language. Do not provide a definitive medical diagnosis if uncertain.

Therapist's rough notes: {rough_notes or "None provided"}

Chat Transcript:
{chat_transcript}

Output ONLY valid JSON with these exact keys:
{{
  "subjective": "What the client reported, felt, or expressed.",
  "objective": "Observable facts, therapist's observations, and chat context.",
  "assessment": "Clinical impression, progress evaluation, or formulation.",
  "plan": "Next steps, homework, coping strategies, or follow-up plan."
}}
"""
    if client is None: return {"subjective": "Client presented for session.", "objective": "AI support is temporarily unavailable. Please configure a valid API key.", "assessment": "Progress ongoing.", "plan": "Continue current treatment plan with clinical oversight."}
    try:
        response = await client.chat.completions.create(model="openai/gpt-oss-20b", messages=[{"role": "user", "content": prompt}], temperature=0.2, max_tokens=800, response_format={"type": "json_object"})
        raw_text = response.choices[0].message.content
        if not raw_text or raw_text.strip() == "": raise ValueError("Model returned empty response")
        soap_data = json.loads(raw_text)
        return soap_data
    except Exception as exc:
        print(f"AI SOAP Generation Error: {exc}")
        return {"subjective": "Client presented for session.", "objective": "Session conducted via chat platform.", "assessment": "Progress ongoing.", "plan": "Continue current treatment plan."}

@app.get("/ai/client/insights")
async def get_client_mood_insights(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients can access mood insights")
    if not is_feature_enabled("ai_mood_insights"): raise HTTPException(status_code=503, detail="AI mood insights are currently unavailable")
    week_ago = datetime.utcnow() - timedelta(days=7)
    moods = db.query(MoodEntry).filter(MoodEntry.client_id == current_user.id, MoodEntry.entry_date >= week_ago).order_by(MoodEntry.entry_date.asc()).all()
    if not moods: return {"has_data": False, "summary": "You haven't logged any moods this week yet. Start tracking to get personalized insights!", "should_talk_to_therapist": False, "reason": "", "suggestion": "", "mood_data": []}
    mood_list = [{"date": mood.entry_date.strftime("%A"), "score": mood.mood_score, "note": safe_sanitize(mood.note)} for mood in moods]
    prompt = f"""You are an AI assistant that analyzes mood data and outputs STRICT JSON.

Mood Data:
{mood_list}

Analyze the data and return a JSON object with these exact keys:
- "summary": A 2-sentence warm summary of their emotional week.
- "should_talk_to_therapist": A boolean (true or false) indicating if they should talk to a professional.
- "reason": A brief reason for the boolean above.
- "suggestion": One gentle, actionable self-care tip.

IMPORTANT: Output ONLY the raw JSON object. Do not include markdown, do not include explanations.
Example:
{{"summary": "You had a mixed week.", "should_talk_to_therapist": false, "reason": "Your mood is generally stable.", "suggestion": "Try a 10-minute daily walk."}}
"""
    if client is None: return {"has_data": True, "summary": "You have been tracking your moods this week. Keep it up!", "should_talk_to_therapist": False, "reason": "AI insights are temporarily unavailable.", "suggestion": "Take a few minutes to relax today.", "mood_data": mood_list}
    try:
        response = await client.chat.completions.create(model="openai/gpt-oss-20b", messages=[{"role": "system", "content": "You are a helpful assistant that only outputs valid JSON."}, {"role": "user", "content": prompt}], temperature=0.2, max_tokens=400, response_format={"type": "json_object"})
        raw_text = response.choices[0].message.content
        if not raw_text or raw_text.strip() == "": raise ValueError("Model returned empty response")
        insight = json.loads(raw_text)
        return {"has_data": True, "summary": insight.get("summary", "You've been tracking your moods this week. Keep it up!"), "should_talk_to_therapist": bool(insight.get("should_talk_to_therapist", False)), "reason": insight.get("reason", ""), "suggestion": insight.get("suggestion", "Take a few minutes to relax today."), "mood_data": mood_list}
    except Exception as exc:
        print(f"AI Mood Insights Error: {exc}")
        return {"has_data": True, "summary": "We noticed you've been tracking your moods this week. Thank you for checking in with yourself!", "should_talk_to_therapist": False, "reason": "Keep logging your moods to get more personalized AI insights.", "suggestion": "Try to take 5 minutes today for a short walk or deep breathing.", "mood_data": mood_list}

@app.get("/ai/client/recommend-therapist")
def recommend_therapist(db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients can get therapist recommendations")
    if not is_feature_enabled("smart_booking"): raise HTTPException(status_code=503, detail="Smart booking is currently unavailable")
    therapists = db.query(User).filter(User.user_type == "therapist", User.verification_status == "approved", User.is_active == True).limit(10).all()
    if not therapists: return {"therapist": None, "message": "No therapists are currently available. Please check back soon."}
    best_match = None
    if getattr(current_user, "is_verified_student", False) and getattr(current_user, "university_id", None):
        university_therapist = db.query(User).filter(User.user_type == "therapist", User.verification_status == "approved", User.is_active == True, User.university_id == current_user.university_id).first()
        if university_therapist: best_match = university_therapist
    if not best_match: best_match = therapists[0]
    return {"therapist": {"id": best_match.id, "name": best_match.name, "profile_photo_url": getattr(best_match, "profile_photo_url", None), "specialty": getattr(best_match, "specialty", "General Counselling"), "rating": getattr(best_match, "rating", 4.5)}, "message": f"Based on your needs, I recommend {best_match.name}. They specialize in supporting clients with stress and emotional wellbeing."}

@app.post("/bookings/one-click")
def one_click_booking(therapist_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "client": raise HTTPException(status_code=403, detail="Only clients can book sessions")
    if not is_feature_enabled("sponsored_sessions"): raise HTTPException(status_code=503, detail="Sponsored sessions are currently unavailable")
    therapist = get_user_by_id(db, therapist_id)
    if not therapist or therapist.user_type != "therapist": raise HTTPException(status_code=404, detail="Therapist not found")
    if getattr(therapist, "verification_status", None) != "approved": raise HTTPException(status_code=400, detail="This therapist is not yet approved")
    scheduled_time = datetime.utcnow() + timedelta(days=1)
    booking_data = {"client_id": current_user.id, "therapist_id": therapist_id, "scheduled_time": scheduled_time, "amount": 0, "payment_status": "sponsored", "status": "confirmed", "platform_fee": 0, "therapist_earning": 0}
    db_booking = create_booking(db, booking_data)
    client_name = get_display_name(current_user)
    create_notification(db, user_id=therapist_id, message=f"New sponsored booking from {client_name}. Session is free for the client (platform-funded).", type="booking")
    create_notification(db, user_id=current_user.id, message=f"Your session with {therapist.name} is confirmed for tomorrow. No payment required!", type="booking")
    return {"booking_id": db_booking.id, "status": "confirmed", "message": f"Session booked with {therapist.name}! No payment required.", "scheduled_time": scheduled_time.isoformat()}


# =========================
# SESSION NOTES
# =========================

@app.post("/bookings/{booking_id}/notes", response_model=SessionNoteResponse)
def create_or_update_session_note(booking_id: int, note_data: SessionNoteCreate, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can write clinical notes")
    note_data.subjective = safe_sanitize(note_data.subjective)
    note_data.objective = safe_sanitize(note_data.objective)
    note_data.assessment = safe_sanitize(note_data.assessment)
    note_data.plan = safe_sanitize(note_data.plan)
    note_data.private_notes = safe_sanitize(note_data.private_notes)
    note_data.techniques_used = safe_sanitize(note_data.techniques_used)
    booking = get_booking_by_id(db, booking_id)
    if not booking or booking.therapist_id != current_user.id: raise HTTPException(status_code=403, detail="Unauthorized to write notes for this booking")
    existing_note = db.query(SessionNote).filter(SessionNote.booking_id == booking_id).first()
    if existing_note:
        for field, value in note_data.dict(exclude_unset=True).items(): set_if_exists(existing_note, field, value)
        db.commit()
        db.refresh(existing_note)
        return existing_note
    note_payload = note_data.dict()
    note_payload["booking_id"] = booking_id
    note_payload["therapist_id"] = current_user.id
    new_note = create_with_columns(SessionNote, note_payload)
    db.add(new_note)
    db.commit()
    db.refresh(new_note)
    return new_note

@app.get("/bookings/{booking_id}/notes", response_model=SessionNoteResponse)
def get_session_note(booking_id: int, db=Depends(get_db), current_user=Depends(get_current_user)):
    if current_user.user_type != "therapist": raise HTTPException(status_code=403, detail="Only therapists can view clinical notes")
    booking = get_booking_by_id(db, booking_id)
    if not booking or booking.therapist_id != current_user.id: raise HTTPException(status_code=403, detail="Unauthorized to view notes for this booking")
    note = db.query(SessionNote).filter(SessionNote.booking_id == booking_id).first()
    if not note: raise HTTPException(status_code=404, detail="No notes found for this booking")
    return note


# =========================
# ADMIN UNIVERSITY MANAGEMENT
# =========================

def admin_university_list(db):
    universities = db.query(University).all()
    return [serialize_university_row(db, university) for university in universities]

@app.get("/admin/universities")
def admin_list_universities(db=Depends(get_db), admin=Depends(require_admin)):
    return admin_university_list(db)

@app.get("/admin/universities/list")
def admin_list_universities_alias(db=Depends(get_db), admin=Depends(require_admin)):
    return admin_university_list(db)

@app.post("/admin/universities", response_model=UniversityResponse)
def admin_create_university(university: UniversityCreate, db=Depends(get_db), admin=Depends(require_admin)):
    new_uni = University(**university.dict())
    db.add(new_uni)
    db.commit()
    delete_cache("mecac:cache:universities")
    logger.debug("Cache invalidated: universities")
    db.refresh(new_uni)
    return new_uni

@app.put("/admin/universities/{uni_id}/toggle-active")
def admin_toggle_university(uni_id: int, db=Depends(get_db), admin=Depends(require_admin)):
    university = db.query(University).filter(University.id == uni_id).first()
    if not university: raise HTTPException(status_code=404, detail="University not found")
    university.is_active = not getattr(university, "is_active", True)
    db.commit()
    db.refresh(university)
    return {"message": f"University {'activated' if university.is_active else 'deactivated'}", "is_active": university.is_active}


# =========================
# SECURITY DISCLOSURE
# =========================

@app.get("/.well-known/security.txt")
def security_txt():
    content = """Contact: mailto:admin@mecac.co.ke
Expires: 2026-12-31T23:59:59.000Z
Preferred-Languages: en, sw
Canonical: https://mecac-backend.onrender.com/.well-known/security.txt
Policy: We take security seriously. Please report vulnerabilities responsibly.
"""
    return PlainTextResponse(content=content, media_type="text/plain")



PAYMENT_MODES = {"simulation", "live", "free_for_all"}

try:
    from services.alert_notifications import (
        SETTING_FALLBACK_EMAIL,
        SETTING_FALLBACK_PHONE,
        SETTING_SMS_PROVIDER,
        get_notification_settings,
    )
except Exception:  # pragma: no cover
    get_notification_settings = None


def _payment_config_entry(db, key):
    return db.query(PlatformConfig).filter(PlatformConfig.key == key).first()


def _current_payment_mode(db):
    payments_config = _payment_config_entry(db, "payments_enabled")
    live_config = _payment_config_entry(db, "is_production_mode")
    settings_config = (
        db.query(PlatformConfig)
        .filter(PlatformConfig.key.is_(None))
        .order_by(PlatformConfig.id.asc())
        .first()
    )
    mode_config = _payment_config_entry(db, "payment_mode")
    if payments_config:
        payments_enabled = str(payments_config.value).strip().lower() == "true"
    else:
        payments_enabled = bool(
            mode_config and mode_config.value in {"simulation", "live"}
        )
    is_live = (
        str(live_config.value).strip().lower() == "true"
        if live_config
        else bool(
            settings_config and settings_config.is_production_mode
        )
        or bool(mode_config and mode_config.value == "live")
    )

    if not payments_enabled:
        return "free_for_all"
    return "live" if is_live else "simulation"


def _set_payment_config_value(db, key, value, admin_id):
    config = _payment_config_entry(db, key)
    if not config:
        config = PlatformConfig(key=key)
        db.add(config)
    config.value = value
    config.updated_by = admin_id
    config.updated_at = datetime.utcnow()
    return config


def _get_or_create_payment_settings(db):
    config = (
        db.query(PlatformConfig)
        .filter(PlatformConfig.key.is_(None))
        .order_by(PlatformConfig.id.asc())
        .first()
    )
    if config:
        return config

    config = PlatformConfig(is_production_mode=False)
    db.add(config)
    db.flush()
    return config


@app.get("/admin/config/payments")
def get_payment_config(db=Depends(get_db), admin=Depends(require_admin)):
    config = _get_or_create_payment_settings(db)
    mode = _current_payment_mode(db)
    db.commit()
    db.refresh(config)

    return {
        "mode": mode,
        "payments_enabled": mode != "free_for_all",
        "is_production_mode": mode == "live",
        "daraja_short_code": config.daraja_short_code,
        "daraja_env_url": config.daraja_env_url,
    }


@app.put("/admin/config/payments")
def update_payment_config(
    payload: PlatformConfigUpdate | None = None,
    enabled: bool | None = None,
    db=Depends(get_db),
    admin=Depends(require_admin),
):
    config = _get_or_create_payment_settings(db)
    current_mode = _current_payment_mode(db)
    fields_set = payload.model_fields_set if payload else set()

    requested_mode = payload.mode if payload and "mode" in fields_set else None
    if requested_mode is None:
        requested_is_production = (
            payload.is_production_mode
            if payload and "is_production_mode" in fields_set
            else None
        )
        requested_payments_enabled = None
        if payload and "payments_enabled" in fields_set:
            requested_payments_enabled = payload.payments_enabled
        elif payload and "enabled" in fields_set:
            requested_payments_enabled = payload.enabled
        elif enabled is not None:
            requested_payments_enabled = enabled

        if requested_payments_enabled is False:
            requested_mode = "free_for_all"
        elif requested_payments_enabled is True:
            requested_mode = (
                "live" if current_mode == "live" else "simulation"
            )
        elif requested_is_production is not None:
            requested_mode = "live" if requested_is_production else "simulation"
        else:
            requested_mode = current_mode

    is_live = requested_mode == "live"
    payments_enabled = requested_mode != "free_for_all"
    config.is_production_mode = is_live
    config.updated_by = admin.id
    config.updated_at = datetime.utcnow()

    if payload:
        if payload.daraja_short_code is not None:
            config.daraja_short_code = payload.daraja_short_code
        if payload.daraja_env_url is not None:
            config.daraja_env_url = payload.daraja_env_url

    _set_payment_config_value(db, "payment_mode", requested_mode, admin.id)
    _set_payment_config_value(
        db, "payments_enabled", str(payments_enabled).lower(), admin.id
    )
    _set_payment_config_value(
        db, "is_production_mode", str(is_live).lower(), admin.id
    )

    db.commit()
    db.refresh(config)

    return {
        "status": "success",
        "message": f"Payment mode updated to {requested_mode}.",
        "mode": requested_mode,
        "payments_enabled": payments_enabled,
        "is_production_mode": is_live,
    }

@app.get("/admin/config/notifications")
def get_notification_config(db=Depends(get_db), admin=Depends(require_admin)):
    if get_notification_settings is None:
        raise HTTPException(status_code=503, detail="Notification settings are not available")
    return get_notification_settings(db)

@app.put("/admin/config/notifications")
def update_notification_config(payload: NotificationConfigUpdate, db=Depends(get_db), admin=Depends(require_admin)):
    if get_notification_settings is None:
        raise HTTPException(status_code=503, detail="Notification settings are not available")
    fields_set = payload.model_fields_set
    if "sms_provider" in fields_set and payload.sms_provider is not None:
        _set_payment_config_value(db, SETTING_SMS_PROVIDER, payload.sms_provider, admin.id)
    if "fallback_email" in fields_set and payload.fallback_email is not None:
        fallback_email = payload.fallback_email.strip()
        if fallback_email and ("@" not in fallback_email or " " in fallback_email):
            raise HTTPException(status_code=400, detail="Invalid fallback email")
        _set_payment_config_value(db, SETTING_FALLBACK_EMAIL, fallback_email, admin.id)
    if "fallback_phone" in fields_set and payload.fallback_phone is not None:
        _set_payment_config_value(db, SETTING_FALLBACK_PHONE, payload.fallback_phone.strip(), admin.id)
    db.commit()
    return get_notification_settings(db)
# =========================
# INCLUDE ROUTERS & RUN
# =========================

# Register the Phase 5 Security Hub Router
app.include_router(security_router)

if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
    )

def _extract_paystack(payload):
    data = payload.get("data") or {}
    event = payload.get("event")
    event_id = None
    if data.get("id") is not None:
        event_id = str(data.get("id"))
    elif data.get("reference") is not None:
        event_id = str(data.get("reference"))
    reference = data.get("reference")
    status_raw = data.get("status")
    amount_raw = data.get("amount")
    amount = None
    if amount_raw is not None:
        try:
            amount = float(amount_raw) / 100.0
        except (TypeError, ValueError):
            amount = None
    currency = data.get("currency")
    metadata = data.get("metadata") or {}
    booking_id = metadata.get("booking_id")
    if booking_id is None:
        booking_id = metadata.get("bookingId")
    try:
        booking_id = int(booking_id) if booking_id is not None else None
    except (TypeError, ValueError):
        booking_id = None
    success = (event == "charge.success") or (str(status_raw).lower() == "success")
    return {
        "event_type": event,
        "event_id": event_id,
        "provider_reference": reference,
        "amount": amount,
        "currency": currency,
        "booking_id": booking_id,
        "success": success,
        "phone_number": None,
    }


def _extract_daraja(payload):
    body = payload.get("Body") or {}
    cb = body.get("stkCallback") or {}
    checkout_id = cb.get("CheckoutRequestID")
    result_code = cb.get("ResultCode")
    event_id = checkout_id
    reference = checkout_id
    metadata_items = []
    cb_meta = cb.get("CallbackMetadata") or {}
    if isinstance(cb_meta, dict):
        metadata_items = cb_meta.get("Item") or []
    meta_map = {}
    for item in metadata_items:
        if isinstance(item, dict) and "Name" in item:
            meta_map[item["Name"]] = item.get("Value")
    amount = meta_map.get("Amount")
    try:
        amount = float(amount) if amount is not None else None
    except (TypeError, ValueError):
        amount = None
    phone = meta_map.get("PhoneNumber")
    phone_number = str(phone) if phone is not None else None
    receipt = meta_map.get("MpesaReceiptNumber")
    if receipt is not None:
        reference = str(receipt)
    success = (result_code == 0) or (str(result_code) == "0")
    return {
        "event_type": "stk_callback",
        "event_id": str(event_id) if event_id is not None else None,
        "provider_reference": reference,
        "amount": amount,
        "currency": "KES",
        "booking_id": None,
        "success": success,
        "phone_number": phone_number,
        "checkout_id": checkout_id,
        "result_desc": cb.get("ResultDesc"),
    }


def _find_booking_for_webhook(db, provider, info):
    booking = None
    if info.get("booking_id"):
        booking = get_booking_by_id(db, info["booking_id"])
    if booking is None and info.get("provider_reference"):
        booking = db.query(SessionBooking).filter(
            SessionBooking.mpesa_checkout_id == info.get("provider_reference")
        ).first()
    if booking is None and provider == "daraja":
        checkout_id = info.get("checkout_id")
        if checkout_id:
            booking = db.query(SessionBooking).filter(
                SessionBooking.mpesa_checkout_id == checkout_id
            ).first()
    return booking
def _upsert_payment_transaction(db, provider, info, booking, status):
    if PaymentTransaction is None:
        return None
    idempotency_key = None
    if info.get("event_id"):
        idempotency_key = f"{provider}:{info['event_id']}"
    elif info.get("provider_reference"):
        idempotency_key = f"{provider}:{info['provider_reference']}"
    else:
        idempotency_key = f"{provider}:unknown"

    tx = None
    if info.get("provider_reference"):
        tx = db.query(PaymentTransaction).filter(
            PaymentTransaction.provider == provider,
            PaymentTransaction.provider_reference == info["provider_reference"],
        ).first()
    if tx is None and idempotency_key:
        tx = db.query(PaymentTransaction).filter(
            PaymentTransaction.idempotency_key == idempotency_key
        ).first()

    if tx is None:
        tx = PaymentTransaction(
            idempotency_key=idempotency_key,
            provider=provider,
            provider_reference=info.get("provider_reference"),
            amount=info.get("amount") if info.get("amount") is not None else 0.0,
            currency=info.get("currency") or "KES",
            status=status,
            booking_id=booking.id if booking else None,
            user_id=booking.client_id if booking else None,
            phone_number=info.get("phone_number"),
            meta_data={"event_id": info.get("event_id")},
        )
        db.add(tx)
    else:
        tx.status = status
        if booking is not None and tx.booking_id is None:
            tx.booking_id = booking.id
        if info.get("amount") is not None:
            tx.amount = info["amount"]
    db.commit()
    db.refresh(tx)
    return tx


def _apply_success_to_booking(db, booking):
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
    except Exception as exc:
        logger.warning("MAFO: wallet update failed for booking %s: %s", booking.id, exc)
    try:
        create_notification(db, user_id=booking.client_id, message=f"Payment of KSh {amount} confirmed.", type="payment")
        create_notification(db, user_id=booking.therapist_id, message=f"Earning added: KSh {therapist_earning}", type="payment")
    except Exception as exc:
        logger.warning("MAFO: notification failed for booking %s: %s", booking.id, exc)


def _handle_webhook(provider, payload, db):
    if provider == "paystack":
        info = _extract_paystack(payload)
    else:
        info = _extract_daraja(payload)

    event_id = info.get("event_id")

    existing_event = None
    if event_id and PaymentWebhookEvent is not None:
        existing_event = db.query(PaymentWebhookEvent).filter(
            PaymentWebhookEvent.provider == provider,
            PaymentWebhookEvent.event_id == event_id,
        ).first()
    if existing_event is not None and existing_event.processed:
        return {"status": "already_processed"}

    event_row = None
    if PaymentWebhookEvent is not None:
        event_row = PaymentWebhookEvent(
            provider=provider,
            event_type=info.get("event_type"),
            event_id=event_id,
            payload=payload,
            verified=True,
        )
        db.add(event_row)
        db.commit()
        db.refresh(event_row)

    booking = _find_booking_for_webhook(db, provider, info)

    try:
        if info.get("success"):
            _upsert_payment_transaction(db, provider, info, booking, "success")
            _apply_success_to_booking(db, booking)
        else:
            _upsert_payment_transaction(db, provider, info, booking, "failed")
    except Exception as exc:
        if event_row is not None:
            event_row.error = str(exc)
            db.commit()
        raise

    if event_row is not None:
        event_row.processed = True
        event_row.processed_at = datetime.utcnow()
        db.commit()

    return {"status": "received"}
