import pytest

from app.agents.notifier_agent import get_verified_notification, notify_verified_claim
from app.agents.verifier_agent import evaluate_verification_answer, start_verification
from app.models import FoundReport, LostReport
from app.storage import SQLiteStorage


def _setup_case(tmp_path, *, collection_location="Security Desk, Gate 2", collection_instructions="Bring student ID"):
    storage = SQLiteStorage(str(tmp_path / "notifier.db"))
    storage.init_db()
    lost = storage.create_lost_report(
        LostReport(id=None, title="Black wallet", description="Lost wallet", reporter_name="Rahul")
    )
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Black leather wallet",
            description="Found near library",
            private_detail="SBI debit card",
            collection_location=collection_location,
            collection_instructions=collection_instructions,
        )
    )
    match = storage.create_or_update_match(lost.id, found.id, 88.0, "High similarity")
    return storage, match


def test_notifier_creates_and_persists_notification_after_verification(tmp_path):
    storage, match = _setup_case(tmp_path)
    start_verification(storage, match.id, api_key="")
    res = evaluate_verification_answer(storage, match.id, "SBI debit card", api_key="")
    assert res.passed is True

    notif = notify_verified_claim(storage, match.id)
    assert notif.id is not None
    assert notif.recipient_name == "Rahul"
    assert notif.collection_location == "Security Desk, Gate 2"
    assert notif.collection_instructions == "Bring student ID"
    assert "Security Desk, Gate 2" in notif.message
    assert "SBI debit card" not in notif.message

    fetched = get_verified_notification(storage, match.id)
    assert fetched is not None
    assert fetched.id == notif.id


def test_notifier_rejects_unverified_and_locked_matches(tmp_path):
    storage, match = _setup_case(tmp_path)

    # Before verification session exists
    with pytest.raises(PermissionError):
        notify_verified_claim(storage, match.id)
    assert get_verified_notification(storage, match.id) is None

    # After failed verification attempt (still pending)
    start_verification(storage, match.id, api_key="")
    evaluate_verification_answer(storage, match.id, "wrong answer", api_key="")
    with pytest.raises(PermissionError):
        notify_verified_claim(storage, match.id)
    assert get_verified_notification(storage, match.id) is None


def test_notifier_rejects_missing_collection_details(tmp_path):
    storage, match = _setup_case(tmp_path, collection_location="", collection_instructions="")
    start_verification(storage, match.id, api_key="")
    evaluate_verification_answer(storage, match.id, "SBI debit card", api_key="")

    with pytest.raises(ValueError, match="collection location and instructions"):
        notify_verified_claim(storage, match.id)
