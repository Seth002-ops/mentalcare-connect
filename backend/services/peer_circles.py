# backend/services/peer_circles.py
"""Peer Support Circles helpers: listening training quiz, moderation and storage.

Message screening reuses the crisis detector keyword logic. Raw message text is
never written to logs: only hashes, masked excerpts and IDs are logged.
"""
import logging
import re

from cryptography.fernet import InvalidToken

from crud import cipher_suite
from models import CrisisAlert
from services import crisis_detector

logger = logging.getLogger(__name__)

TRAINING_PASS_SCORE = 4
TOTAL_QUESTIONS = 5
MUTE_HOURS = 24
MAX_MESSAGE_LENGTH = 2000
TRAINING_URL = "/training"

TRAINING_QUESTIONS = [
    {
        "id": 1,
        "question": "A friend in the circle says they feel overwhelmed. What is the best first response?",
        "options": [
            {"id": "a", "text": "Tell them it is not a big deal."},
            {"id": "b", "text": "Listen and repeat back what you heard."},
            {"id": "c", "text": "Change the subject to keep things light."},
            {"id": "d", "text": "Give them a list of solutions right away."},
        ],
        "answer": "b",
    },
    {
        "id": 2,
        "question": "What should you do with stories shared inside a circle?",
        "options": [
            {"id": "a", "text": "Keep them private and never share names or details outside the circle."},
            {"id": "b", "text": "Share them with friends outside the circle."},
            {"id": "c", "text": "Post screenshots in a group chat."},
            {"id": "d", "text": "Repeat them to the group as gossip."},
        ],
        "answer": "a",
    },
    {
        "id": 3,
        "question": "Which reply shows active listening?",
        "options": [
            {"id": "a", "text": "That is exactly how I would feel."},
            {"id": "b", "text": "You should just get over it."},
            {"id": "c", "text": "That sounds really hard. Tell me more."},
            {"id": "d", "text": "I had a worse week than you."},
        ],
        "answer": "c",
    },
    {
        "id": 4,
        "question": "A member says they want to end their life. What do you do?",
        "options": [
            {"id": "a", "text": "Ignore it so you do not make it worse."},
            {"id": "b", "text": "Promise to keep it a secret."},
            {"id": "c", "text": "Tell them to calm down and move on."},
            {"id": "d", "text": "Stay calm, show care, and tell a moderator or emergency contact right away."},
        ],
        "answer": "d",
    },
    {
        "id": 5,
        "question": "Which behaviour breaks the circle rules?",
        "options": [
            {"id": "a", "text": "Listening without judging."},
            {"id": "b", "text": "Using insults, threats or hate speech."},
            {"id": "c", "text": "Sharing a check-in feeling."},
            {"id": "d", "text": "Asking for support."},
        ],
        "answer": "b",
    },
]

# Toxic language rules: profanity, direct insults and threats.
# These trigger message rejection and an automatic mute.
TOXIC_PATTERNS = [
    re.compile(
        r"\b(?:fuck(?:ing|er|ed)?|motherfucker|shit(?:ty)?|bitch(?:es)?|asshole|"
        r"bastard|dickhead|slut|whore)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:idiot|moron|retard(?:ed)?|imbecile)\b", re.IGNORECASE),
    re.compile(
        r"\byou(?:'re|\s+are|\s+r)?\s+(?:so\s+|such\s+)?"
        r"(?:stupid|dumb|useless|worthless|pathetic|a\s+loser|a\s+failure|"
        r"trash|garbage|disgusting)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:shut\s+up|nobody\s+cares\s+about\s+you|no\s+one\s+(?:likes|cares\s+about)\s+you|"
        r"kill\s+yourself|kys|go\s+die)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:i(?:'ll|\s+will)?\s+(?:hurt|kill|beat)\s+you|i\s+hate\s+you)\b", re.IGNORECASE),
]


def public_quiz() -> list[dict]:
    """Return the 5 quiz questions without the answer key."""
    return [
        {
            "id": item["id"],
            "question": item["question"],
            "options": list(item["options"]),
        }
        for item in TRAINING_QUESTIONS
    ]


def grade_quiz(answers: dict) -> tuple[int, bool, int]:
    """Return (score, passed, total) for a submitted answer map."""
    score = 0
    for item in TRAINING_QUESTIONS:
        given = str((answers or {}).get(str(item["id"]), "")).strip().lower()
        if given == item["answer"]:
            score += 1
    total = len(TRAINING_QUESTIONS)
    return score, score >= TRAINING_PASS_SCORE, total


def is_toxic(text: str) -> bool:
    """Return True when the text contains toxic language."""
    return any(pattern.search(text) for pattern in TOXIC_PATTERNS)


def scan_message(text: str) -> dict:
    """Screen a circle message for toxicity and crisis language.

    Reuses the crisis detector keyword scan. Returns toxicity, crisis categories,
    a masked excerpt and a content hash. The raw text is not included.
    """
    categories, masked_excerpt, content_hash = crisis_detector._mask_and_hash(text)
    return {
        "toxic": is_toxic(text),
        "categories": categories,
        "masked_excerpt": masked_excerpt,
        "content_hash": content_hash,
    }


def encrypt_content(text: str) -> str:
    return cipher_suite.encrypt(text.encode("utf-8")).decode("utf-8")


def decrypt_content(stored: str, is_encrypted: bool = True) -> str:
    if not stored:
        return ""
    if not is_encrypted:
        return stored
    try:
        return cipher_suite.decrypt(stored.encode("utf-8")).decode("utf-8", "replace")
    except (InvalidToken, ValueError, TypeError):
        return ""


def create_circle_crisis_alert(
    db,
    user,
    categories: set[str],
    masked_excerpt: str,
    content_hash: str,
) -> CrisisAlert:
    """Create a crisis alert for a flagged circle message and notify admins."""
    alert = CrisisAlert(
        message_id=None,
        room_id=None,
        booking_id=None,
        client_id=user.id,
        therapist_id=None,
        sender_type="circle_member",
        risk_level=crisis_detector.RISK_LEVEL,
        categories=", ".join(sorted(categories)),
        content_hash=content_hash,
        masked_excerpt=masked_excerpt,
        status="open",
        notified=False,
    )
    db.add(alert)
    db.commit()
    db.refresh(alert)

    logger.warning(
        "CIRCLE CRISIS ALERT: high-risk message detected (alert id %s, user ID %s, "
        "categories: %s).",
        alert.id,
        user.id,
        alert.categories,
    )
    try:
        crisis_detector._notify_alert(db, alert)
    except Exception as exc:
        db.rollback()
        logger.warning(
            "CIRCLE: notification failed for alert %s: %s",
            alert.id,
            type(exc).__name__,
        )
    return alert
