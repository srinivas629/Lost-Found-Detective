from app.models import NotificationRecord
from app.storage.base import StorageBackend


def notify_verified_claim(storage: StorageBackend, match_id: int) -> NotificationRecord:
    """Create and persist an in-app collection notification only for a verified match."""
    match = storage.get_match(match_id)
    if match is None:
        raise ValueError(f"Match {match_id} not found.")

    verification = storage.get_verification_by_match(match_id)
    if match.status != "verified" or verification is None or verification.status != "passed":
        raise PermissionError("Collection instructions cannot be shared before verification succeeds.")

    lost = storage.get_lost_report(match.lost_report_id)
    found = storage.get_found_report(match.found_report_id)
    if lost is None or found is None:
        raise ValueError("Associated lost or found report could not be found.")

    collection_location = (found.collection_location or "").strip()
    collection_instructions = (found.collection_instructions or "").strip()
    if not collection_location or not collection_instructions:
        raise ValueError("Finder collection location and instructions are required.")

    recipient_name = (lost.reporter_name or "").strip() or "Claimant"
    message = (
        f"Ownership check passed for '{found.title}'. "
        f"Collect your item at {collection_location}. "
        f"Instructions: {collection_instructions}"
    )

    return storage.create_notification(
        match_id=match_id,
        recipient_name=recipient_name,
        message=message,
        collection_location=collection_location,
        collection_instructions=collection_instructions,
    )


def get_verified_notification(storage: StorageBackend, match_id: int) -> NotificationRecord | None:
    """Return the collection notification only when the match is verified."""
    match = storage.get_match(match_id)
    verification = storage.get_verification_by_match(match_id)
    if (
        match is None
        or match.status != "verified"
        or verification is None
        or verification.status != "passed"
    ):
        return None
    return storage.get_notification_by_match(match_id)

