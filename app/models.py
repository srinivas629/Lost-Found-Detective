from dataclasses import dataclass, field


@dataclass(slots=True)
class LostReport:
    id: int | None
    title: str
    description: str
    item_type: str = ""
    colour: str = ""
    brand: str = ""
    distinctive_features: str = ""
    location_text: str = ""
    latitude: float | None = None
    longitude: float | None = None
    lost_at: str = ""
    reporter_name: str = ""
    created_at: str = ""


@dataclass(slots=True)
class FoundReport:
    id: int | None
    title: str
    description: str
    item_type: str = ""
    colour: str = ""
    brand: str = ""
    distinctive_features: str = ""
    location_text: str = ""
    latitude: float | None = None
    longitude: float | None = None
    found_at: str = ""
    image_filename: str = ""
    image_hash: str = ""
    vision_analysis_json: str = ""
    private_detail: str = ""
    collection_location: str = ""
    collection_instructions: str = ""
    finder_name: str = ""
    created_at: str = ""


@dataclass(slots=True)
class MatchRecord:
    id: int | None
    lost_report_id: int
    found_report_id: int
    score: float
    reason: str = ""
    status: str = "pending"
    created_at: str = ""


@dataclass(slots=True)
class VerificationSession:
    id: int | None
    match_id: int
    question: str
    attempts_used: int = 0
    max_attempts: int = 3
    status: str = "pending"
    last_answer: str = ""
    created_at: str = ""
    updated_at: str = ""


@dataclass(slots=True)
class NotificationRecord:
    id: int | None
    match_id: int
    recipient_name: str
    message: str
    collection_location: str
    collection_instructions: str
    created_at: str = ""


def serialize_lost_report_public(report: LostReport) -> dict:
    """Return public-safe dictionary for a lost report."""
    return {
        "id": report.id,
        "title": report.title,
        "description": report.description,
        "item_type": report.item_type,
        "colour": report.colour,
        "brand": report.brand,
        "distinctive_features": report.distinctive_features,
        "location_text": report.location_text,
        "lost_at": report.lost_at,
        "created_at": report.created_at,
    }


def serialize_found_report_public(report: FoundReport) -> dict:
    """Return public-safe dictionary for a found report, excluding private details."""
    return {
        "id": report.id,
        "title": report.title,
        "description": report.description,
        "item_type": report.item_type,
        "colour": report.colour,
        "brand": report.brand,
        "distinctive_features": report.distinctive_features,
        "location_text": report.location_text,
        "found_at": report.found_at,
        "image_filename": report.image_filename,
        "created_at": report.created_at,
    }


def serialize_match_public(match: MatchRecord) -> dict:
    """Return public-safe dictionary for a match record."""
    return {
        "id": match.id,
        "lost_report_id": match.lost_report_id,
        "found_report_id": match.found_report_id,
        "score": match.score,
        "reason": match.reason,
        "status": match.status,
        "created_at": match.created_at,
    }


def serialize_verification_public(session: VerificationSession) -> dict:
    """Return public-safe verification state without disclosing private details."""
    return {
        "id": session.id,
        "match_id": session.match_id,
        "question": session.question,
        "attempts_used": session.attempts_used,
        "max_attempts": session.max_attempts,
        "attempts_remaining": max(0, session.max_attempts - session.attempts_used),
        "status": session.status,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def serialize_notification(notification: NotificationRecord) -> dict:
    """Return collection notification payload (created only after verification)."""
    return {
        "id": notification.id,
        "match_id": notification.match_id,
        "recipient_name": notification.recipient_name,
        "message": notification.message,
        "collection_location": notification.collection_location,
        "collection_instructions": notification.collection_instructions,
        "created_at": notification.created_at,
    }

