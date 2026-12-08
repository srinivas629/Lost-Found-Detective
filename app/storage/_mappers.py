from collections.abc import Mapping
from typing import Any

from app.models import (
    FoundReport,
    LostReport,
    MatchRecord,
    NotificationRecord,
    VerificationSession,
)


def merge_vision_field(existing: str, ai_value: str) -> str:
    """Keep user-provided attribute; fill only when empty and AI value is informative."""
    if (existing or "").strip():
        return existing.strip()
    cleaned_ai = (ai_value or "").strip()
    if cleaned_ai.lower() in ("", "unknown", "none", "n/a"):
        return ""
    return cleaned_ai


def row_to_lost(row: Mapping[str, Any]) -> LostReport:
    return LostReport(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        item_type=row["item_type"],
        colour=row["colour"],
        brand=row["brand"],
        distinctive_features=row["distinctive_features"],
        location_text=row["location_text"],
        latitude=row["latitude"],
        longitude=row["longitude"],
        lost_at=row["lost_at"],
        reporter_name=row["reporter_name"],
        created_at=row["created_at"],
    )


def row_to_found(row: Mapping[str, Any]) -> FoundReport:
    return FoundReport(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        item_type=row["item_type"],
        colour=row["colour"],
        brand=row["brand"],
        distinctive_features=row["distinctive_features"],
        location_text=row["location_text"],
        latitude=row["latitude"],
        longitude=row["longitude"],
        found_at=row["found_at"],
        image_filename=row["image_filename"],
        image_hash=row["image_hash"],
        vision_analysis_json=row["vision_analysis_json"],
        vision_status=row.get("vision_status", "pending") if isinstance(row, dict) else row["vision_status"],
        ai_item_type=row.get("ai_item_type", "") if isinstance(row, dict) else row["ai_item_type"],
        ai_colour=row.get("ai_colour", "") if isinstance(row, dict) else row["ai_colour"],
        ai_brand=row.get("ai_brand", "") if isinstance(row, dict) else row["ai_brand"],
        ai_distinctive_features=(
            row.get("ai_distinctive_features", "")
            if isinstance(row, dict)
            else row["ai_distinctive_features"]
        ),
        private_detail=row["private_detail"],
        collection_location=row["collection_location"],
        collection_instructions=row["collection_instructions"],
        finder_name=row["finder_name"],
        failed_attempts=int(row["failed_attempts"]),
        claim_locked=bool(row["claim_locked"]),
        claimed=bool(row["claimed"]),
        claimed_match_id=row["claimed_match_id"],
        created_at=row["created_at"],
    )


def row_to_match(row: Mapping[str, Any]) -> MatchRecord:
    return MatchRecord(
        id=row["id"],
        lost_report_id=int(row["lost_report_id"]),
        found_report_id=int(row["found_report_id"]),
        score=float(row["score"]),
        reason=row["reason"],
        status=row["status"],
        created_at=row["created_at"],
    )


def row_to_verification(row: Mapping[str, Any]) -> VerificationSession:
    return VerificationSession(
        id=row["id"],
        match_id=int(row["match_id"]),
        question=row["question"],
        attempts_used=int(row["attempts_used"]),
        max_attempts=int(row["max_attempts"]),
        status=row["status"],
        last_answer=row["last_answer"],
        claim_token=row["claim_token"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def row_to_notification(row: Mapping[str, Any]) -> NotificationRecord:
    return NotificationRecord(
        id=row["id"],
        match_id=int(row["match_id"]),
        recipient_name=row["recipient_name"],
        message=row["message"],
        collection_location=row["collection_location"],
        collection_instructions=row["collection_instructions"],
        created_at=row["created_at"],
    )


def dict_to_lost(d: dict[str, Any]) -> LostReport:
    return LostReport(
        id=d.get("id"),
        title=str(d.get("title", "")),
        description=str(d.get("description", "")),
        item_type=str(d.get("item_type", "")),
        colour=str(d.get("colour", "")),
        brand=str(d.get("brand", "")),
        distinctive_features=str(d.get("distinctive_features", "")),
        location_text=str(d.get("location_text", "")),
        latitude=d.get("latitude"),
        longitude=d.get("longitude"),
        lost_at=str(d.get("lost_at", "")),
        reporter_name=str(d.get("reporter_name", "")),
        created_at=str(d.get("created_at", "")),
    )


def dict_to_found(d: dict[str, Any]) -> FoundReport:
    return FoundReport(
        id=d.get("id"),
        title=str(d.get("title", "")),
        description=str(d.get("description", "")),
        item_type=str(d.get("item_type", "")),
        colour=str(d.get("colour", "")),
        brand=str(d.get("brand", "")),
        distinctive_features=str(d.get("distinctive_features", "")),
        location_text=str(d.get("location_text", "")),
        latitude=d.get("latitude"),
        longitude=d.get("longitude"),
        found_at=str(d.get("found_at", "")),
        image_filename=str(d.get("image_filename", "")),
        image_hash=str(d.get("image_hash", "")),
        vision_analysis_json=str(d.get("vision_analysis_json", "")),
        vision_status=str(d.get("vision_status", "pending")),
        ai_item_type=str(d.get("ai_item_type", "")),
        ai_colour=str(d.get("ai_colour", "")),
        ai_brand=str(d.get("ai_brand", "")),
        ai_distinctive_features=str(d.get("ai_distinctive_features", "")),
        private_detail=str(d.get("private_detail", "")),
        collection_location=str(d.get("collection_location", "")),
        collection_instructions=str(d.get("collection_instructions", "")),
        finder_name=str(d.get("finder_name", "")),
        failed_attempts=int(d.get("failed_attempts", 0)),
        claim_locked=bool(d.get("claim_locked", False)),
        claimed=bool(d.get("claimed", False)),
        claimed_match_id=d.get("claimed_match_id"),
        created_at=str(d.get("created_at", "")),
    )

