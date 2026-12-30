from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship, synonym
from sqlalchemy.sql import func

from database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    user_type = Column(String, nullable=False)
    name = Column(String, nullable=True)
    terms_accepted = Column(Boolean, default=False)
    terms_accepted_at = Column(DateTime(timezone=True), nullable=True)
    verification_status = Column(String, default="incomplete")
    specializations = Column(String, nullable=True)
    bio = Column(Text, nullable=True)
    experience_years = Column(Integer, nullable=True)
    hourly_rate = Column(Integer, nullable=True)
    license_number = Column(String, nullable=True)
    license_body = Column(String, nullable=True)
    license_document_path = Column(String, nullable=True)
    profile_photo_url = Column(String, nullable=True, default=None)
    phone_number = Column(String, nullable=True)
    university_id = Column(Integer, ForeignKey("universities.id"), nullable=True)
    is_verified_student = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    free_sessions_total = Column(Integer, default=3)
    free_sessions_used = Column(Integer, default=0)
    is_verified = Column(Boolean, default=False) 
    session_rate = synonym("hourly_rate")

    reviews = relationship(
        "Review",
        foreign_keys="Review.therapist_id",
        lazy="noload",
        viewonly=True,
    )


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, index=True)
    room_id = Column(Integer, index=True, nullable=False)
    sender_type = Column(String, nullable=False)
    encrypted_content = Column(Text, nullable=False)
    timestamp = Column(DateTime(timezone=True), server_default=func.now())
    is_encrypted = Column(Boolean, default=True)


class SessionBooking(Base):
    __tablename__ = "session_bookings"

    id = Column(Integer, primary_key=True, index=True)
    
    # Relationships
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    therapist_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    # Booking Details
    scheduled_time = Column(DateTime(timezone=True), nullable=False)
    duration_minutes = Column(Integer, default=60) #  ADDED MISSING FIELD
    notes = Column(String, nullable=True)          #  ADDED MISSING FIELD
    
    # Status & Payment
    status = Column(String, default="scheduled")   # pending, confirmed, completed, cancelled
    payment_status = Column(String, default="pending") # pending, completed, failed, refunded
    
    # Financials (Use Float for precision)
    amount = Column(Float, nullable=False)         # Total price charged
    platform_fee = Column(Float, default=0.0)      # Commission kept by Mecac
    therapist_earning = Column(Float, default=0.0) # Net payout to therapist
    
    # Phase 9B Logic Fields
    payment_mode = Column(String, default="paid")  # sponsored, free_quota, university_pool, paid
    
    # Metadata
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Optional Video Room ID
    video_room_id = Column(String, nullable=True)
    mpesa_checkout_id = Column(String, nullable=True)

    client = relationship("User", foreign_keys=[client_id], lazy="noload")
    therapist = relationship("User", foreign_keys=[therapist_id], lazy="noload")
class Review(Base):
    __tablename__ = "reviews"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    therapist_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    booking_id = Column(Integer, ForeignKey("session_bookings.id"), nullable=True)
    rating = Column(Integer, nullable=False)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Availability(Base):
    __tablename__ = "availability"

    id = Column(Integer, primary_key=True, index=True)
    therapist_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    day_of_week = Column(String, nullable=False)
    start_time = Column(String, nullable=False)
    end_time = Column(String, nullable=False)


class MoodEntry(Base):
    __tablename__ = "mood_entries"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    mood_score = Column(String, nullable=False)
    note = Column(Text, nullable=True)
    entry_date = Column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    message = Column(String, nullable=False)
    type = Column(String, nullable=False)
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class FileAttachment(Base):
    __tablename__ = "files"

    id = Column(Integer, primary_key=True, index=True)
    booking_id = Column(Integer, ForeignKey("session_bookings.id"), nullable=False)
    filename = Column(String, nullable=False)
    filepath = Column(String, nullable=False)
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Payment(Base):
    __tablename__ = "payments"

    id = Column(Integer, primary_key=True, index=True)
    booking_id = Column(Integer, ForeignKey("session_bookings.id"), nullable=False)
    amount = Column(Float, nullable=False)
    method = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending")
    transaction_id = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AiChatHistory(Base):
    __tablename__ = "ai_chat_history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class PlatformWithdrawal(Base):
    __tablename__ = "platform_withdrawals"

    id = Column(Integer, primary_key=True, index=True)
    amount = Column(Integer, nullable=False)
    destination = Column(String, nullable=False)
    account_details = Column(String, nullable=False)
    status = Column(String, default="pending")
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)


class Wallet(Base):
    __tablename__ = "wallets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)
    balance = Column(Float, default=0)
    total_earned = Column(Float, default=0)
    total_withdrawn = Column(Float, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Withdrawal(Base):
    __tablename__ = "withdrawals"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount_requested = Column(Float, nullable=False)
    platform_fee = Column(Float, nullable=False)
    amount_sent = Column(Float, nullable=False)
    mpesa_phone = Column(String, nullable=False)
    status = Column(String, default="pending")
    admin_note = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    processed_at = Column(DateTime(timezone=True), nullable=True)

    

# ============ RAGE ROOM MODELS ============
class RageRoom(Base):
    __tablename__ = "rage_rooms"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    location = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    available_days = Column(String, nullable=False)
    available_hours = Column(String, nullable=False)
    is_active = Column(Boolean, default=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    image_url = Column(Text, nullable=True) 
     # Stores the uploaded photo as a data URL


class RageRoomPackage(Base):
    __tablename__ = "rage_room_packages"

    id = Column(Integer, primary_key=True, index=True)
    rage_room_id = Column(Integer, ForeignKey("rage_rooms.id"), nullable=False)
    tier = Column(String, nullable=False)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    duration_minutes = Column(Integer, default=30)
    price = Column(Integer, nullable=False)
    student_price = Column(Integer, nullable=True)


class RageRoomBooking(Base):
    __tablename__ = "rage_room_bookings"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    rage_room_id = Column(Integer, ForeignKey("rage_rooms.id"), nullable=False)
    package_id = Column(Integer, ForeignKey("rage_room_packages.id"), nullable=False)
    scheduled_time = Column(DateTime(timezone=True), nullable=False)
    status = Column(String, default="pending")
    amount = Column(Integer, nullable=False)
    payment_status = Column(String, default="pending")
    payment_method = Column(String, nullable=True)
    platform_fee = Column(Integer, nullable=True)
    is_student_rate = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
        # Liability Waiver Fields
    waiver_signed = Column(Boolean, default=False)
    waiver_signed_at = Column(DateTime(timezone=True), nullable=True)
    signer_name = Column(String, nullable=True)
    signer_id_number = Column(String, nullable=True)

    

# ============ UNIVERSITY & VERIFICATION MODELS ============
class University(Base):
    __tablename__ = "universities"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    email_domain = Column(String, nullable=False)
    domain = synonym("email_domain")
    subscription_tier = Column(String, default="starter")
    subscription_expires = Column(DateTime(timezone=True), nullable=True)
    rage_room_credit_pool = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    sponsored_sessions_pool = Column(Integer, default=0)
    sponsored_sessions_used = Column(Integer, default=0)


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    token = Column(String, unique=True, index=True, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    
    # THIS LINE IS LIKELY MISSING IN YOUR MODEL
    used = Column(Boolean, default=False) 
    
    created_at = Column(DateTime(timezone=True), server_default=func.now()) 


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    token = Column(String, unique=True, index=True, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used = Column(Boolean, default=False) # Prevent reuse
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
# ============ THERAPIST AVAILABILITY MODEL ============
class TherapistAvailability(Base):
    __tablename__ = "therapist_availabilities"

    id = Column(Integer, primary_key=True, index=True)
    therapist_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    day_of_week = Column(Integer, nullable=False)  # 0 = Monday, 1 = Tuesday, ..., 6 = Sunday
    start_time = Column(String, nullable=False)    # e.g., "09:00"
    end_time = Column(String, nullable=False)      # e.g., "17:00"
    is_available = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class SessionNote(Base):
    __tablename__ = "session_notes"

    id = Column(Integer, primary_key=True, index=True)

    booking_id = Column(Integer, ForeignKey("session_bookings.id"), nullable=False, unique=True)
    therapist_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    client_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    subjective = Column(Text, nullable=True)
    objective = Column(Text, nullable=True)
    assessment = Column(Text, nullable=True)
    plan = Column(Text, nullable=True)

    private_notes = Column(Text, nullable=True)
    risk_level = Column(String, default="low")
    follow_up_required = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
       
    treatment_approach = Column(String, nullable=True)
    techniques_used = Column(Text, nullable=True)
class AiChatMessage(Base):
    __tablename__ = "ai_chat_messages"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    role = Column(String)
    content = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)


# ============ SECURITY EVENTS ============
class SecurityEvent(Base):
    __tablename__ = "security_events"

    id = Column(Integer, primary_key=True, index=True)
    event_type = Column(String, index=True, nullable=False)
    severity = Column(String, index=True, nullable=False, default="low")
    method = Column(String, nullable=True)
    path_hit = Column(String, nullable=True)
    status_code = Column(Integer, nullable=True)
    ip_address = Column(String, index=True, nullable=True)
    user_agent = Column(String, nullable=True)
    user_id = Column(Integer, nullable=True)
    details = Column(Text, nullable=True)
    action_taken = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

class PlatformConfig(Base):
    __tablename__ = "platform_config"

    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True, index=True, nullable=True)
    value = Column(String, nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    
    # General Settings
    is_production_mode = Column(Boolean, default=False) # False = Simulation, True = Live
    
    # FortPesa / Daraja Credentials
    daraja_consumer_key = Column(String, nullable=True)
    daraja_consumer_secret = Column(String, nullable=True)
    daraja_short_code = Column(String, nullable=True) # Your Paybill or Till Number
    daraja_passkey = Column(String, nullable=True)
    
    # Environment URL (Sandbox vs Prod)
    daraja_env_url = Column(String, default="https://sandbox.safaricom.co.ke") 
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class PaymentTransaction(Base):
    __tablename__ = "payment_transactions"

    id = Column(Integer, primary_key=True, index=True)
    idempotency_key = Column(String, unique=True, nullable=False, index=True)
    provider = Column(String, nullable=False, index=True)  # 'paystack', 'daraja', 'stripe'
    provider_reference = Column(String, nullable=True, index=True)
    amount = Column(Float, nullable=False)
    currency = Column(String, nullable=False, default="KES")
    status = Column(String, nullable=False, default="pending")  # pending, processing, success, failed, cancelled, expired
    booking_id = Column(Integer, ForeignKey("session_bookings.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    phone_number = Column(String, nullable=True)
    meta_data = Column("metadata", JSON, nullable=True)
    check_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    failure_alert_sent_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CrisisAlert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    message_id = Column(Integer, nullable=True, unique=True, index=True)
    room_id = Column(Integer, nullable=True, index=True)
    booking_id = Column(Integer, nullable=True)
    client_id = Column(Integer, nullable=True)
    therapist_id = Column(Integer, nullable=True)
    sender_type = Column(String, nullable=True)
    risk_level = Column(String, nullable=False, default="high")
    categories = Column(String, nullable=False, default="")
    content_hash = Column(String(64), nullable=False)
    masked_excerpt = Column(String(255), nullable=True)
    status = Column(String, nullable=False, default="open")
    notified = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    escalated_at = Column(DateTime(timezone=True), nullable=True)
    # Triage fields
    assigned_to = Column(Integer, nullable=True)
    resolution_notes = Column(Text, nullable=True)
    is_false_positive = Column(Boolean, nullable=False, default=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class SchedulerLock(Base):
    __tablename__ = "scheduler_locks"

    name = Column(String(100), primary_key=True)
    owner_id = Column(String(100), nullable=False)
    acquired_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)


class PaymentWebhookEvent(Base):
    __tablename__ = "payment_webhook_events"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String, nullable=False, index=True)
    event_type = Column(String, nullable=True)
    event_id = Column(String, nullable=True, index=True)
    payload = Column(JSON, nullable=False)
    signature = Column(String, nullable=True)
    verified = Column(Boolean, nullable=False, default=False)
    processed = Column(Boolean, nullable=False, default=False)
    received_at = Column(DateTime(timezone=True), server_default=func.now())
    processed_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(Text, nullable=True)


# ============ PEER SUPPORT CIRCLES ============
class PeerCircle(Base):
    __tablename__ = "peer_circles"

    id = Column(Integer, primary_key=True, index=True)
    university_id = Column(Integer, ForeignKey("universities.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class PeerCircleTraining(Base):
    __tablename__ = "peer_circle_training"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    passed = Column(Boolean, nullable=False, default=False)
    score = Column(Integer, nullable=False, default=0)
    total_questions = Column(Integer, nullable=False, default=5)
    attempts = Column(Integer, nullable=False, default=0)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PeerCircleMember(Base):
    __tablename__ = "peer_circle_members"
    __table_args__ = (UniqueConstraint("circle_id", "user_id", name="uq_peer_circle_member"),)

    id = Column(Integer, primary_key=True, index=True)
    circle_id = Column(Integer, ForeignKey("peer_circles.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(20), nullable=False, default="member")
    muted_until = Column(DateTime(timezone=True), nullable=True)
    joined_at = Column(DateTime(timezone=True), server_default=func.now())


class PeerCircleMessage(Base):
    __tablename__ = "peer_circle_messages"

    id = Column(Integer, primary_key=True, index=True)
    circle_id = Column(Integer, ForeignKey("peer_circles.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    content = Column(Text, nullable=False)
    is_encrypted = Column(Boolean, nullable=False, default=True)
    content_hash = Column(String(64), nullable=False)
    flagged = Column(Boolean, nullable=False, default=False)
    alert_id = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
