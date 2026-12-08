import json
import re
from io import BytesIO
from types import SimpleNamespace

from PIL import Image

from app import create_app


def _make_jpeg_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (32, 32), color=(25, 45, 95)).save(buf, format="JPEG")
    return buf.getvalue()


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None
    return match.group(1)


class _MockGeminiModels:
    def __init__(self):
        self.vision_calls = 0
        self.responses = [
            # 1. Vision Agent (called once for the first photo; second identical photo uses cache)
            json.dumps(
                {
                    "item_type": "wallet",
                    "colour": "black",
                    "brand": "Wildcraft",
                    "distinctive_features": "Faded corner stitching",
                }
            ),
            # 2. Verifier question generation + hint check
            json.dumps({"question": "What specific item is inside the front pocket?"}),
            json.dumps({"hints": False}),
            # 3. Verifier wrong answer
            json.dumps({"match": False, "reason": "Answer does not match the recorded detail."}),
            # 4. Verifier correct answer
            json.dumps({"match": True, "reason": "Ownership check passed."}),
        ]

    def generate_content(self, *, model, contents, config):
        if isinstance(contents, list):
            self.vision_calls += 1
        item = self.responses.pop(0)
        return SimpleNamespace(text=item)


class _MockGeminiClient:
    def __init__(self, models):
        self.models = models


def test_end_to_end_lost_found_cached_vision_match_verify_notify(tmp_path):
    mock_models = _MockGeminiModels()
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(tmp_path / "e2e.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SECRET_KEY": "e2e-secret",
            "GEMINI_API_KEY": "mock-gemini-key",
            "GEMINI_CLIENT_FACTORY": lambda _key: _MockGeminiClient(mock_models),
        }
    )
    client = app.test_client()
    jpeg_bytes = _make_jpeg_bytes()

    # 1. Report found item with photo -> Vision Agent analyses once
    found_token = _extract_csrf(client.get("/report/found").get_data(as_text=True))
    found_1 = client.post(
        "/report/found",
        data={
            "csrf_token": found_token,
            "title": "Found black leather wallet",
            "description": "Black wallet found near main library gate",
            "location_text": "Main Library Gate 2",
            "found_at": "2026-12-08T10:15",
            "private_detail": "SBI debit card",
            "collection_location": "Security Desk, Gate 2",
            "collection_instructions": "Bring photo ID to Gate 2 desk",
            "photo": (BytesIO(jpeg_bytes), "wallet.jpg"),
        },
        content_type="multipart/form-data",
    )
    assert found_1.status_code == 200
    assert "Vision Agent extracted attributes" in found_1.get_data(as_text=True)
    assert mock_models.vision_calls == 1

    # 2. Submit duplicate photo -> Vision Agent reuses cached analysis (no 2nd Gemini call)
    found_2 = client.post(
        "/report/found",
        data={
            "csrf_token": found_token,
            "title": "Duplicate wallet photo",
            "description": "Same image uploaded again",
            "location_text": "Main Library Gate 2",
            "private_detail": "SBI debit card",
            "collection_location": "Security Desk, Gate 2",
            "collection_instructions": "Bring photo ID to Gate 2 desk",
            "photo": (BytesIO(jpeg_bytes), "wallet_copy.jpg"),
        },
        content_type="multipart/form-data",
    )
    assert found_2.status_code == 200
    assert "reused cached analysis" in found_2.get_data(as_text=True)
    assert mock_models.vision_calls == 1

    # 3. Report lost item -> Matcher Agent ranks candidate matches
    lost_token = _extract_csrf(client.get("/report/lost").get_data(as_text=True))
    matches_resp = client.post(
        "/report/lost",
        data={
            "csrf_token": lost_token,
            "title": "Black leather wallet",
            "description": "Lost black wallet near library gate",
            "item_type": "wallet",
            "colour": "black",
            "location_text": "Main Library Gate 2",
            "lost_at": "2026-12-08T09:30",
            "reporter_name": "Rahul",
        },
        follow_redirects=True,
    )
    assert matches_resp.status_code == 200
    matches_html = matches_resp.get_data(as_text=True)
    assert "Found black leather wallet" in matches_html
    assert "Security Desk, Gate 2" not in matches_html
    assert "SBI debit card" not in matches_html

    # 4. Collection instructions must NOT be exposed before verification
    pre_verify_result = client.get("/result/1")
    assert pre_verify_result.status_code == 403
    assert "Security Desk, Gate 2" not in pre_verify_result.get_data(as_text=True)
    assert "Bring photo ID" not in pre_verify_result.get_data(as_text=True)

    # 5. Start verification -> question does not reveal private detail
    verify_page = client.get("/verify/1")
    assert verify_page.status_code == 200
    verify_html = verify_page.get_data(as_text=True)
    assert "What specific item is inside the front pocket?" in verify_html
    assert "SBI debit card" not in verify_html
    verify_token = _extract_csrf(verify_html)

    # 6. Wrong answer -> rejected, attempts incremented, /result/1 still 403
    wrong_resp = client.post(
        "/verify/1",
        data={"csrf_token": verify_token, "answer": "Metro transit card"},
    )
    assert wrong_resp.status_code == 200
    assert "Attempts used: 1 of 3" in wrong_resp.get_data(as_text=True)
    assert client.get("/result/1").status_code == 403

    # 7. Correct answer -> verified -> Notifier Agent shares collection instructions
    pass_resp = client.post(
        "/verify/1",
        data={"csrf_token": verify_token, "answer": "SBI debit card"},
        follow_redirects=True,
    )
    assert pass_resp.status_code == 200
    result_html = pass_resp.get_data(as_text=True)
    assert "Security Desk, Gate 2" in result_html
    assert "Bring photo ID to Gate 2 desk" in result_html
    assert "SBI debit card" not in result_html

