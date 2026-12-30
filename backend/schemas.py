import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator


# ============ AUTH & USER SCHEMAS ============
    # Validate that the name doesn't contain HTML or scripts.
def validate_strong_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if not re.search(r"[A-Z]", password):
        raise ValueError("Password must contain at least one uppercase letter.")
    if not re.search(r"[a-z]", password):
        raise ValueError("Password must contain at least one lowercase letter.")
    if not re.search(r"\d", password):
        raise ValueError("Password must contain at least one number.")
    if not re.search(r"[!@#$%^&*(),.?\":{}|<>]", password):
        raise ValueError("Password must contain at least one special character (!@#$...).")
    
    # Block common weak patterns
    weak_patterns = ["123456", "password", "qwerty", "admin", "letmein"]
    if any(p in password.lower() for p in weak_patterns):
        raise ValueError("Password contains common insecure patterns.")
        
    return password

# --- User Creation Schema ---
class UserCreate(BaseModel):
    email: EmailStr
    password: str
    name: str | None = None
    user_type: str = "client"
    phone_number: str | None = None # Added for M-Pesa readiness
    terms_accepted: bool = False

    @field_validator('name')
    @classmethod
    def sanitize_name(cls, v):
        if v is None or not v.strip():
            return None
        # Block obvious script injections / HTML tags
        if re.search(r'<script>|javascript:|onerror=|<iframe>', v, re.IGNORECASE):
            raise ValueError("Invalid characters detected in name (HTML/Script blocked).")
        return v.strip()

    @field_validator('password')
    @classmethod
    def check_password_strength(cls, v):
        return validate_strong_password(v)
class UserLogin(BaseModel):
    email: EmailStr
    password: str


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_type: str | None = None


class UserResponse(BaseModel):
    id: int
    email: EmailStr
    name: str | None = None
    user_type: str
    is_active: bool = True
    terms_accepted: bool = False
    created_at: datetime | None = None
    verification_status: str | None = None
    specializations: str | None = None
    bio: str | None = None
    experience_years: int | None = None
    hourly_rate: float | None = None
    license_number: str | None = None
    license_body: str | None = None
    is_verified: bool | None = None
    profile_photo_url: str | None = None
    languages: str | None = None
    rating: float | None = None
    university_id: int | None = None
    is_verified_student: bool | None = None

    class Config:
        from_attributes = True


class AdminUserResponse(BaseModel):
    id: int
    email: EmailStr
    name: str | None = None
    user_type: str
    is_active: bool = True
    terms_accepted: bool = False
    created_at: datetime | None = None
    verification_status: str | None = None
    university_id: int | None = None
    is_verified_student: bool | None = None
    is_verified: bool | None = None
    license_body: str | None = None

    class Config:
        from_attributes = True


class AdminStatsResponse(BaseModel):
    total_users: int = 0
    total_clients: int = 0
    total_therapists: int = 0
    total_bookings: int = 0
    total_revenue: float = 0.0

class PublicReviewResponse(BaseModel):
    id: int
    rating: int
    comment: str | None = None
    created_at: datetime
    
    class Config:
        from_attributes = True
class StudentSignupRequest(BaseModel):
    email: EmailStr
    password: str
    name: str | None = None
    university_id: int
    terms_accepted: bool = False

    @field_validator('password')
    @classmethod
    def check_password_strength(cls, v):
        return validate_strong_password(v)

class PublicTherapistResponse(BaseModel):
    id: int
    name: str
    bio: str | None = None
    specializations: str | None = None # Note: Match your DB column name exactly
    hourly_rate: float | None = None   # Note: Match your DB column name exactly
    profile_photo_url: str | None = None
    rating: float | None = None
    is_verified: bool | None = None
    license_body: str | None = None
    university_id: int | None = None
    created_at: datetime | None = None
    
    class Config:
        from_attributes = True
# ============ THERAPIST SCHEMAS ============

class TherapistProfileUpdate(BaseModel):
    name: str | None = None
    specializations: str | None = None
    bio: str | None = None
    experience_years: int | None = None
    hourly_rate: float | None = None
    license_number: str | None = None
    license_body: str | None = None
    languages: str | None = None


class TherapistVerificationResponse(BaseModel):
    id: int
    email: EmailStr
    name: str | None = None
    user_type: str
    verification_status: str | None = None
    specializations: str | None = None
    bio: str | None = None
    experience_years: int | None = None
    hourly_rate: float | None = None
    license_number: str | None = None
    license_body: str | None = None
    license_document_path: str | None = None
    is_verified: bool | None = None
    languages: str | None = None
    profile_photo_url: str | None = None
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ============ MESSAGE SCHEMAS ============

class MessageCreate(BaseModel):
    room_id: int = Field(..., gt=0, strict=True, description="Must be a positive integer")
    content: str = Field(..., min_length=1, max_length=2000)
    sender_type: Literal["client", "therapist"]

    @field_validator('content')
    @classmethod
    def validate_content(cls, v):
        if not v or len(v.strip()) == 0:
            raise ValueError("Message cannot be empty")
        return v.strip()

    class Config:
        json_schema_extra = {
            "example": {
                "room_id": 123,
                "content": "Hello doctor",
                "sender_type": "client",
            }
        }



class MessageResponse(BaseModel):
    id: int
    room_id: int
    content: str
    sender_type: str
    timestamp: datetime | None = None
    encrypted: bool = False

    class Config:
        from_attributes = True


# ============ BOOKING SCHEMAS ============

class BookingCreate(BaseModel):
    therapist_id: int
    scheduled_time: datetime
    amount: float | None = None  # <--- MAKE IT OPTIONAL
    notes: str | None = None     # <--- ADD NOTES IF MISSING (Optional but recommended)
    duration_minutes: int = 60   

    @field_validator('notes')
    @classmethod
    def validate_notes(cls, v):
        if not v:
            return ""
        # Strip HTML tags server-side as a second layer
        clean = re.sub(r'<[^>]*>', '', v)
        return clean.strip()

class PaymentRequest(BaseModel):
    booking_id: int
    phone: str
    amount: float


class PaymentResponse(BaseModel):
    success: bool
    message: str | None = None
    transaction_id: str | None = None
    phone: str | None = None
    amount: float | None = None


class PlatformConfigUpdate(BaseModel):
    mode: Literal["simulation", "live", "free_for_all"] | None = None
    payments_enabled: bool | None = None
    is_production_mode: bool | None = None
    enabled: bool | None = None
    daraja_short_code: str | None = None
    daraja_env_url: str | None = None



class WithdrawalRequest(BaseModel):
    amount: float
    phone_number: str
# ============ MOOD SCHEMAS ============

class MoodEntryCreate(BaseModel):
    mood_score: str
    note: str | None = ""
    entry_date: str | None = None

    class Config:
        from_attributes = True

class MoodEntryResponse(BaseModel):
    id: int
    client_id: int
    mood_score: str
    note: str | None = None
    entry_date: datetime | None = None

    class Config:
        from_attributes = True
class MoodLogResponse(BaseModel):
    mood: MoodEntryResponse
# ============ REVIEW SCHEMAS ============

class ReviewCreate(BaseModel):
    booking_id: int
    therapist_id: int
    rating: int
    comment: str | None = None


class ReviewResponse(BaseModel):
    id: int
    booking_id: int
    client_id: int | None = None
    therapist_id: int
    rating: int
    comment: str | None = None
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ============ NOTIFICATION SCHEMAS ============

class NotificationResponse(BaseModel):
    id: int
    user_id: int
    message: str
    type: str | None = None
    is_read: bool = False
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ============ AI CHAT SCHEMAS ============

class AiChatHistoryResponse(BaseModel):
    id: int
    user_id: int | None = None
    role: str
    content: str
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ============ RAGE ROOM SCHEMAS ============

class RageRoomCreate(BaseModel):
    name: str
    location: str | None = None
    description: str | None = None
    available_days: str | None = None
    available_hours: str | None = None
    is_active: bool = True


class RageRoomPackageResponse(BaseModel):
    id: int
    rage_room_id: int | None = None
    name: str
    tier: str | None = None
    price: float
    duration_minutes: int | None = None
    description: str | None = None
    student_price: float | None = None

    class Config:
        from_attributes = True


class RageRoomResponse(BaseModel):
    id: int
    name: str
    location: str | None = None
    description: str | None = None
    available_days: str | None = None
    available_hours: str | None = None
    is_active: bool = True
    created_at: datetime | None = None
    packages: list[RageRoomPackageResponse] = []

    class Config:
        from_attributes = True


class RageRoomPackageCreate(BaseModel):
    name: str
    tier: str | None = None
    price: float
    duration_minutes: int | None = None
    description: str | None = None
    student_price: float | None = None


class RageRoomBookingCreate(BaseModel):
    package_id: int
    rage_room_id: int | None = None
    scheduled_time: datetime
    use_student_rate: bool = False
    signer_name: str | None = None
    signer_id_number: str | None = None


# ============ UNIVERSITY SCHEMAS ============

class UniversityCreate(BaseModel):
    name: str
    email_domain: str
    subscription_tier: str | None = None
    subscription_expires: datetime | None = None
    rage_room_credit_pool: int = 0
    is_active: bool = True


class UniversityResponse(BaseModel):
    id: int
    name: str
    email_domain: str
    subscription_tier: str | None = None
    subscription_expires: datetime | None = None
    rage_room_credit_pool: int = 0
    is_active: bool = True
    created_at: datetime | None = None

    class Config:
        from_attributes = True


# ============ SESSION NOTE SCHEMAS (NEW) ============

class SessionNoteCreate(BaseModel):
    subjective: str | None = None
    objective: str | None = None
    assessment: str | None = None
    plan: str | None = None
    private_notes: str | None = None
    risk_level: str | None = "low"
    follow_up_required: bool | None = False
    treatment_approach: str | None = None
    techniques_used: str | None = None
    


class SessionNoteResponse(BaseModel):
    id: int
    booking_id: int
    therapist_id: int
    client_id: int
    subjective: str | None = None
    objective: str | None = None
    assessment: str | None = None
    plan: str | None = None
    private_notes: str | None = None
    risk_level: str | None = None
    follow_up_required: bool = False
    treatment_approach: str | None = None
    techniques_used: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    class Config:
        from_attributes = True

class PasswordResetConfirm(BaseModel):
    token: str
    uid: int
    new_password: str

    @field_validator('new_password')
    @classmethod
    def check_new_password_strength(cls, v):
        return validate_strong_password(v)

# ============ CRISIS ALERT SCHEMAS ============
class CrisisAlertUpdate(BaseModel):
    status: Literal["reviewed", "resolved"]

class CrisisAlertResponse(BaseModel):
    id: int
    message_id: int | None = None
    room_id: int | None = None
    booking_id: int | None = None
    client_id: int | None = None
    therapist_id: int | None = None
    sender_type: str | None = None
    risk_level: str
    categories: str
    content_hash: str
    masked_excerpt: str | None = None
    status: str
    notified: bool
    created_at: datetime | None = None
    escalated_at: datetime | None = None
    assigned_to: int | None = None
    resolution_notes: str | None = None
    is_false_positive: bool = False
    resolved_at: datetime | None = None

    class Config:
        from_attributes = True

class AlertResolveRequest(BaseModel):
    notes: str | None = None
    false_positive: bool | None = None

# ============ NOTIFICATION SETTINGS SCHEMAS ============
class NotificationConfigUpdate(BaseModel):
    sms_provider: Literal["none", "africastalking", "twilio"] | None = None
    fallback_email: str | None = None
    fallback_phone: str | None = None


# ============ PEER SUPPORT CIRCLES SCHEMAS ============
class CircleMessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=2000)

    @field_validator('content')
    @classmethod
    def validate_content(cls, v):
        clean = (v or '').strip()
        if not clean:
            raise ValueError("Message cannot be empty")
        return clean


class TrainingSubmit(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)
