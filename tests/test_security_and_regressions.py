import json
import re
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image
from werkzeug.datastructures import FileStorage

from app import create_app
from app.agents.matcher_agent import rank_matches_for_lost_report
from app.agents.verifier_agent import FALLBACK_QUESTION, start_verification
from app.agents.vision_agent import analyze_found_item_image
from app.models import FoundReport, LostReport
from app.storage import SQLiteStorage
from app.validation import validate_and_save_image


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


def _jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (32, 32), color=(40, 80, 160))
    exif = Image.Exif()
    exif[0x010F] = "TestCamera"
    exif[0x0131] = "GPS-12.9716-77.5946"
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


class _SequenceModels:
    def __init__(self, responses):
        self._responses = list(responses)

    def generate_content(self, *, model, contents, config):
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(text=item)


class _FakeClient:
    def __init__(self, models):
        self.models = models


def test_p0_1_attempt_limit_cannot_be_bypassed_by_new_lost_report(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(tmp_path / "p0_1.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SECRET_KEY": "test-secret",
            "RATE_LIMIT_ENABLED": False,
        }
    )
    storage: SQLiteStorage = app.extensions["storage"]
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Found umbrella",
            description="Blue umbrella",
            item_type="umbrella",
            colour="blue",
            location_text="Library",
            private_detail="zebra sticker",
            collection_location="Desk",
            collection_instructions="Show ID",
        )
    )
    lost1 = storage.create_lost_report(
        LostReport(id=None, title="Umbrella 1", description="Blue umbrella", location_text="Library")
    )
    m1 = rank_matches_for_lost_report(storage, lost1.id)[0]

    client = app.test_client()
    verify_html = client.get(f"/verify/{m1.id}").get_data(as_text=True)
    token = _extract_csrf(verify_html)

    for guess in ("cat", "dog", "lion"):
        resp = client.post(f"/verify/{m1.id}", data={"csrf_token": token, "answer": guess})
        assert resp.status_code == 200

    assert storage.get_found_report(found.id).claim_locked is True

    # Submitting a second lost report must NOT yield fresh attempts for the locked found item
    lost2 = storage.create_lost_report(
        LostReport(id=None, title="Umbrella 2", description="Blue umbrella", location_text="Library")
    )
    assert rank_matches_for_lost_report(storage, lost2.id) == []


def test_p0_2_result_page_is_protected_against_other_sessions(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(tmp_path / "p0_2.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SECRET_KEY": "test-secret",
        }
    )
    storage: SQLiteStorage = app.extensions["storage"]
    storage.create_found_report(
        FoundReport(
            id=None,
            title="Black wallet",
            description="Leather wallet",
            location_text="Gate 2",
            private_detail="SBI card",
            collection_location="Secret Pickup Room 99",
            collection_instructions="Ask for Officer Rao",
        )
    )
    lost = storage.create_lost_report(
        LostReport(id=None, title="Black wallet", description="Leather wallet", location_text="Gate 2")
    )
    match = rank_matches_for_lost_report(storage, lost.id)[0]

    claimant = app.test_client()
    token = _extract_csrf(claimant.get(f"/verify/{match.id}").get_data(as_text=True))
    res = claimant.post(
        f"/verify/{match.id}",
        data={"csrf_token": token, "answer": "SBI card"},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert "Secret Pickup Room 99" in res.get_data(as_text=True)

    # A fresh client without the verified session MUST receive 403 and no pickup details
    attacker = app.test_client()
    blocked = attacker.get(f"/result/{match.id}")
    assert blocked.status_code == 403
    assert "Secret Pickup Room 99" not in blocked.get_data(as_text=True)

    # The secret claim token URL works for returning to pickup details
    verif = storage.get_verification_by_match(match.id)
    assert verif.claim_token
    by_token = claimant.get(f"/result/claim/{verif.claim_token}", follow_redirects=True)
    assert by_token.status_code == 200
    assert "Secret Pickup Room 99" in by_token.get_data(as_text=True)


def test_p0_3_hinting_question_is_rejected_by_second_check(tmp_path):
    storage = SQLiteStorage(str(tmp_path / "p0_3.db"))
    storage.init_db()
    lost = storage.create_lost_report(LostReport(id=None, title="Umbrella", description="Blue umbrella"))
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Umbrella",
            description="Blue umbrella",
            private_detail="zebra sticker on handle",
            collection_location="Desk",
            collection_instructions="ID",
        )
    )
    match = storage.create_or_update_match(lost.id, found.id, 90.0, "Match")

    models = _SequenceModels(
        [
            json.dumps({"question": "What safari animal pattern is on the handle?"}),
            json.dumps({"hints": True}),
            json.dumps({"question": "Which striped savannah creature is on the grip?"}),
            json.dumps({"hints": True}),
        ]
    )
    session = start_verification(
        storage,
        match.id,
        api_key="mock-key",
        client_factory=lambda _k: _FakeClient(models),
    )
    assert session.question == FALLBACK_QUESTION


def test_p0_4_production_requires_secret_key_and_sets_security_headers(tmp_path, monkeypatch):
    monkeypatch.setattr("app.load_dotenv", lambda: None)
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.delenv("FLASK_SECRET_KEY", raising=False)
    monkeypatch.delenv("SECRET_KEY", raising=False)

    with pytest.raises(RuntimeError, match="FLASK_SECRET_KEY"):
        create_app({"DATABASE_PATH": str(tmp_path / "prod_fail.db"), "AUTO_SEED_DEMO": False})

    monkeypatch.setenv("FLASK_SECRET_KEY", "a-very-strong-random-production-secret-key")
    app = create_app(
        {
            "DATABASE_PATH": str(tmp_path / "prod_ok.db"),
            "AUTO_SEED_DEMO": False,
        }
    )
    client = app.test_client()
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.headers.get("Strict-Transport-Security")
    assert resp.headers.get("Permissions-Policy") == "geolocation=(), microphone=(), camera=()"
    assert "style-src 'self'" in resp.headers.get("Content-Security-Policy", "")
    assert app.config["SESSION_COOKIE_SECURE"] is True


def test_exif_metadata_is_stripped_on_upload(tmp_path):
    raw = _jpeg_with_exif()
    with Image.open(BytesIO(raw)) as original:
        assert len(original.getexif()) > 0

    fs = FileStorage(stream=BytesIO(raw), filename="phone_photo.jpg", content_type="image/jpeg")
    saved = validate_and_save_image(fs, str(tmp_path / "uploads"))
    saved_path = tmp_path / "uploads" / saved.filename
    with Image.open(saved_path) as cleaned:
        assert len(cleaned.getexif()) == 0


def test_p1_1_vision_merges_without_overwriting_user_fields(tmp_path):
    storage = SQLiteStorage(str(tmp_path / "p1_1.db"))
    storage.init_db()
    img_path = tmp_path / "umbrella.jpg"
    img_path.write_bytes(_jpeg_with_exif())

    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Blue umbrella",
            description="Found near library",
            item_type="umbrella",
            brand="QATestBrand",
            colour="",
            image_filename="umbrella.jpg",
        )
    )
    models = _SequenceModels(
        [
            json.dumps(
                {
                    "item_type": "Unknown",
                    "colour": "Blue",
                    "brand": "Unknown",
                    "distinctive_features": "Curved handle",
                }
            )
        ]
    )
    res = analyze_found_item_image(
        storage,
        found.id,
        str(img_path),
        api_key="mock-key",
        client_factory=lambda _k: _FakeClient(models),
    )
    assert res.status == "ok"
    updated = storage.get_found_report(found.id)
    assert updated.item_type == "umbrella"  # preserved user value, not overwritten by "Unknown"
    assert updated.brand == "QATestBrand"    # preserved user value
    assert updated.colour == "Blue"          # filled empty field from AI
    assert updated.ai_item_type == "Unknown"


def test_p1_2_and_p1_3_single_claim_auto_seed_and_case_lookup(tmp_path):
    app = create_app(
        {
            "DATABASE_PATH": str(tmp_path / "seed_auto.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SECRET_KEY": "test-secret",
            "AUTO_SEED_DEMO": True,
            "TESTING": False,  # verify startup auto-seed runs when DB is empty
        }
    )
    storage: SQLiteStorage = app.extensions["storage"]
    assert len(storage.list_lost_reports()) == 3
    assert len(storage.list_found_reports()) == 3

    client = app.test_client()
    # Case lookup works for seeded wallet demo
    lookup = client.get("/case?ref=LFD-LOST-0001", follow_redirects=True)
    assert lookup.status_code == 200
    assert "LFD-LOST-0001" in lookup.get_data(as_text=True)

    # Rate limit triggers 429 after exceeding verify max
    app.config["RATE_LIMIT_VERIFY_MAX"] = 2
    token = _extract_csrf(client.get("/verify/1").get_data(as_text=True))
    client.post("/verify/1", data={"csrf_token": token, "answer": "wrong 1"})
    client.post("/verify/1", data={"csrf_token": token, "answer": "wrong 2"})
    rate_limited = client.post("/verify/1", data={"csrf_token": token, "answer": "wrong 3"})
    assert rate_limited.status_code == 429


def test_seed_reset_case_lookup_errors_and_found_image(tmp_path):
    from app.seed import seed_demo_data

    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(tmp_path / "seed_reset.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SECRET_KEY": "test-secret",
        }
    )
    storage: SQLiteStorage = app.extensions["storage"]
    seed_demo_data(storage, reset=True)
    assert len(storage.list_lost_reports()) == 3

    client = app.test_client()
    # Case lookup: empty, invalid, not found, and found item
    assert client.get("/case").status_code == 200
    assert client.get("/case?ref=BAD").status_code == 400
    assert client.get("/case?ref=LFD-LOST-9999").status_code == 404
    assert client.get("/case?ref=LFD-FOUND-9999").status_code == 404
    assert client.get("/case?ref=LFD-FOUND-0001").status_code == 200
    assert client.get("/found-image/9999").status_code == 404
    assert client.get("/matches/9999").status_code == 404
    assert client.get("/result/9999").status_code == 404
    assert client.get("/result/claim/nonexistent-token").status_code == 404
