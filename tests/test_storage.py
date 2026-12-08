import json

import pytest

from app.models import (
    FoundReport,
    LostReport,
    serialize_found_report_public,
    serialize_lost_report_public,
    serialize_match_public,
    serialize_verification_public,
)
from app.storage import SQLiteStorage


@pytest.fixture()
def storage(tmp_path):
    db_file = tmp_path / "test_lost_found.db"
    repo = SQLiteStorage(str(db_file))
    repo.init_db()
    return repo


def test_lost_and_found_crud_and_cached_vision_analysis(storage: SQLiteStorage):
    lost = storage.create_lost_report(
        LostReport(
            id=None,
            title="Black leather wallet",
            description="Lost near the library entrance",
            item_type="wallet",
            colour="black",
            location_text="Library Gate",
            lost_at="2026-12-08T10:00:00Z",
            reporter_name="Rahul",
        )
    )
    assert lost.id is not None
    assert storage.get_lost_report(lost.id).title == "Black leather wallet"
    assert len(storage.list_lost_reports()) == 1

    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Found wallet",
            description="Leather wallet with cards",
            location_text="Main Library",
            image_filename="abc123.jpg",
            image_hash="sha256_deadbeef",
            private_detail="Contains an SBI debit card",
            collection_location="Security Desk, Gate 2",
            collection_instructions="Ask for Officer Sharma with ID",
            finder_name="Priya",
        )
    )
    assert found.id is not None
    assert storage.get_found_report_by_image_hash("sha256_deadbeef").id == found.id

    payload = json.dumps({"item_type": "wallet", "colour": "black"})
    updated = storage.update_found_vision_analysis(
        found.id,
        payload,
        item_type="wallet",
        colour="black",
        brand="Unknown",
        distinctive_features="Folded leather",
    )
    assert updated.vision_analysis_json == payload
    assert updated.item_type == "wallet"
    assert updated.colour == "black"
    assert updated.distinctive_features == "Folded leather"
    assert storage.get_cached_vision_by_hash("sha256_deadbeef").id == found.id


def test_duplicate_match_handling_upserts_score_and_reason(storage: SQLiteStorage):
    lost = storage.create_lost_report(LostReport(id=None, title="Blue key", description="House key"))
    found = storage.create_found_report(FoundReport(id=None, title="Found key", description="Cobalt key"))

    m1 = storage.create_or_update_match(lost.id, found.id, 72.5, "Initial score")
    m2 = storage.create_or_update_match(lost.id, found.id, 88.0, "Updated score")

    assert m1.id == m2.id
    matches = storage.list_matches_for_lost_report(lost.id)
    assert len(matches) == 1
    assert matches[0].score == 88.0
    assert matches[0].reason == "Updated score"


def test_verification_attempt_limit_and_pass_flow(storage: SQLiteStorage):
    lost = storage.create_lost_report(LostReport(id=None, title="Wallet", description="Black wallet"))
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Found wallet",
            description="Black wallet",
            private_detail="SBI card inside",
            collection_location="Gate 2",
            collection_instructions="Bring student ID",
        )
    )
    match = storage.create_or_update_match(lost.id, found.id, 85.0, "High similarity")

    session = storage.create_or_get_verification(match.id, "Which bank card is inside?", max_attempts=3)
    assert session.status == "pending"
    assert session.attempts_used == 0

    # Two wrong attempts
    s1 = storage.record_verification_attempt(match.id, "HDFC", passed=False)
    assert s1.attempts_used == 1
    assert s1.status == "pending"

    s2 = storage.record_verification_attempt(match.id, "ICICI", passed=False)
    assert s2.attempts_used == 2
    assert s2.status == "pending"

    # Third wrong attempt locks the session
    s3 = storage.record_verification_attempt(match.id, "Axis", passed=False)
    assert s3.attempts_used == 3
    assert s3.status == "locked"

    # Separate found item passing on first try
    found2 = storage.create_found_report(
        FoundReport(
            id=None,
            title="Found keys",
            description="Silver keys",
            private_detail="Red tag",
            collection_location="Gate 2",
            collection_instructions="Bring student ID",
        )
    )
    lost2 = storage.create_lost_report(LostReport(id=None, title="Keys", description="Silver keys"))
    match2 = storage.create_or_update_match(lost2.id, found2.id, 90.0, "Strong match")
    storage.create_or_get_verification(match2.id, "What keychain is attached?", max_attempts=3)
    passed = storage.record_verification_attempt(match2.id, "Red tag", passed=True)
    assert passed.status == "passed"
    assert storage.get_match(match2.id).status == "verified"

    notif = storage.create_notification(
        match2.id,
        "Rahul",
        "Your item is ready for collection.",
        "Gate 2",
        "Bring student ID",
    )
    assert notif.collection_location == "Gate 2"
    assert storage.get_notification_by_match(match2.id).id == notif.id


def test_transaction_rollback_leaves_db_unchanged(storage: SQLiteStorage):
    lost = storage.create_lost_report(LostReport(id=None, title="Watch", description="Silver watch"))
    found = storage.create_found_report(FoundReport(id=None, title="Found watch", description="Silver"))

    with pytest.raises(RuntimeError):
        with storage._transaction() as conn:
            conn.execute(
                """
                INSERT INTO matches (lost_report_id, found_report_id, score, reason, status, created_at)
                VALUES (?, ?, ?, ?, 'pending', '2026-12-08T00:00:00Z')
                """,
                (lost.id, found.id, 75.0, "Before failure"),
            )
            raise RuntimeError("Simulated mid-transaction failure")

    assert storage.list_matches_for_lost_report(lost.id) == []


def test_public_serialization_excludes_private_details(storage: SQLiteStorage):
    lost = storage.create_lost_report(
        LostReport(id=None, title="Phone", description="Blue phone", reporter_name="SecretReporter")
    )
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Found phone",
            description="Blue phone",
            private_detail="Wallpaper is a golden retriever",
            collection_location="Admin Office Room 101",
            collection_instructions="Ask for Desk B",
            finder_name="SecretFinder",
        )
    )
    match = storage.create_or_update_match(lost.id, found.id, 80.0, "Colour and type match")
    session = storage.create_or_get_verification(match.id, "What is on the lock screen wallpaper?")

    lost_pub = serialize_lost_report_public(lost)
    found_pub = serialize_found_report_public(found)
    match_pub = serialize_match_public(match)
    verif_pub = serialize_verification_public(session)

    assert "reporter_name" not in lost_pub
    for secret_key in ("private_detail", "collection_location", "collection_instructions", "finder_name"):
        assert secret_key not in found_pub
    assert "golden retriever" not in json.dumps(found_pub)
    assert "Admin Office" not in json.dumps(found_pub)
    assert "last_answer" not in verif_pub
    assert "golden retriever" not in json.dumps(verif_pub)
    assert match_pub["score"] == 80.0

