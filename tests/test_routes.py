import json
import re
from io import BytesIO
from types import SimpleNamespace

from PIL import Image

from app import create_app


def _make_jpeg() -> BytesIO:
    buf = BytesIO()
    Image.new("RGB", (24, 24), color=(30, 30, 30)).save(buf, format="JPEG")
    buf.seek(0)
    return buf


def _extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None, "CSRF token input not found in form HTML"
    return match.group(1)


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


def _build_app(tmp_path, *, gemini_responses=None, api_key=""):
    models = _SequenceModels(gemini_responses or [])
    return create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(tmp_path / "routes.db"),
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SECRET_KEY": "test-secret",
            "GEMINI_API_KEY": api_key,
            "GEMINI_CLIENT_FACTORY": (lambda _k: _FakeClient(models)) if api_key else None,
        }
    )


def test_lost_report_invalid_submission_and_no_matches_state(tmp_path):
    app = _build_app(tmp_path)
    client = app.test_client()

    get_resp = client.get("/report/lost")
    token = _extract_csrf(get_resp.get_data(as_text=True))

    # Missing required fields -> 400 with field errors
    bad_resp = client.post(
        "/report/lost",
        data={"csrf_token": token, "title": "", "description": "", "location_text": ""},
    )
    assert bad_resp.status_code == 400
    assert "Title is required" in bad_resp.get_data(as_text=True)

    # Valid submission with no found items -> redirects to /matches/1 showing empty state
    ok_resp = client.post(
        "/report/lost",
        data={
            "csrf_token": token,
            "title": "Blue key",
            "description": "House key with round bow",
            "location_text": "Library",
        },
        follow_redirects=True,
    )
    assert ok_resp.status_code == 200
    assert "found-item reports are available to match yet" in ok_resp.get_data(as_text=True)


def test_found_report_gemini_unavailable_fallback_and_private_detail_hidden(tmp_path):
    app = _build_app(tmp_path, api_key="")
    client = app.test_client()

    token = _extract_csrf(client.get("/report/found").get_data(as_text=True))

    # Invalid found submission (missing photo & private_detail) -> 400
    bad = client.post(
        "/report/found",
        data={"csrf_token": token, "title": "Wallet", "description": "Black wallet", "location_text": "Gate 2"},
    )
    assert bad.status_code == 400

    # Valid found submission when Gemini key is absent -> manual_required fallback
    ok = client.post(
        "/report/found",
        data={
            "csrf_token": token,
            "title": "Black wallet",
            "description": "Leather wallet near gate",
            "item_type": "wallet",
            "colour": "black",
            "location_text": "Gate 2",
            "private_detail": "SecretCard99",
            "collection_location": "Security Desk, Gate 2",
            "collection_instructions": "Bring student ID",
            "photo": (_make_jpeg(), "wallet.jpg"),
        },
        content_type="multipart/form-data",
    )
    assert ok.status_code == 200
    html = ok.get_data(as_text=True)
    assert "AI photo analysis is currently unavailable" in html
    assert "SecretCard99" not in html
    assert "Security Desk, Gate 2" not in html


def test_full_route_workflow_with_notification_gating_and_verification(tmp_path):
    app = _build_app(
        tmp_path,
        api_key="mock-key",
        gemini_responses=[
            # 1. Vision Agent
            json.dumps(
                {
                    "item_type": "wallet",
                    "colour": "black",
                    "brand": "Wildcraft",
                    "distinctive_features": "White stitching",
                }
            ),
            # 2. Verifier question generation + hint check
            json.dumps({"question": "What specific item is inside the front pocket?"}),
            json.dumps({"hints": False}),
            # 3. Verifier wrong answer
            json.dumps({"match": False, "reason": "The answer did not match."}),
            # 4. Verifier right answer
            json.dumps({"match": True, "reason": "Ownership check passed."}),
        ],
    )
    client = app.test_client()

    # 1. Submit found report
    found_token = _extract_csrf(client.get("/report/found").get_data(as_text=True))
    found_resp = client.post(
        "/report/found",
        data={
            "csrf_token": found_token,
            "title": "Found leather wallet",
            "description": "Black wallet found near library",
            "location_text": "Main Library",
            "found_at": "2026-12-08T10:00",
            "private_detail": "SBI debit card",
            "collection_location": "Security Desk, Gate 2",
            "collection_instructions": "Show photo ID at desk",
            "photo": (_make_jpeg(), "wallet.jpg"),
        },
        content_type="multipart/form-data",
    )
    assert found_resp.status_code == 200
    assert "Vision Agent extracted attributes" in found_resp.get_data(as_text=True)

    # 2. Submit lost report -> redirects to /matches/1
    lost_token = _extract_csrf(client.get("/report/lost").get_data(as_text=True))
    matches_resp = client.post(
        "/report/lost",
        data={
            "csrf_token": lost_token,
            "title": "Black leather wallet",
            "description": "Lost wallet near library",
            "item_type": "wallet",
            "colour": "black",
            "location_text": "Main Library",
            "lost_at": "2026-12-08T09:30",
            "reporter_name": "Rahul",
        },
        follow_redirects=True,
    )
    assert matches_resp.status_code == 200
    matches_html = matches_resp.get_data(as_text=True)
    assert "Found leather wallet" in matches_html
    assert "SBI debit card" not in matches_html
    assert "Security Desk, Gate 2" not in matches_html

    # 3. Accessing /result/1 before verification is blocked (403)
    gated_resp = client.get("/result/1")
    assert gated_resp.status_code == 403
    assert "Security Desk, Gate 2" not in gated_resp.get_data(as_text=True)

    # 4. Start verification & submit wrong answer
    verify_get = client.get("/verify/1")
    assert verify_get.status_code == 200
    verify_html = verify_get.get_data(as_text=True)
    assert "What specific item is inside the front pocket?" in verify_html
    assert "SBI debit card" not in verify_html
    verify_token = _extract_csrf(verify_html)

    wrong_resp = client.post(
        "/verify/1",
        data={"csrf_token": verify_token, "answer": "A gym pass"},
    )
    assert wrong_resp.status_code == 200
    assert "Attempts used: 1 of 3" in wrong_resp.get_data(as_text=True)

    # 5. Submit right answer -> redirects to /result/1 with collection details
    right_resp = client.post(
        "/verify/1",
        data={"csrf_token": verify_token, "answer": "SBI debit card"},
        follow_redirects=True,
    )
    assert right_resp.status_code == 200
    result_html = right_resp.get_data(as_text=True)
    assert "Security Desk, Gate 2" in result_html
    assert "Show photo ID at desk" in result_html
    assert "SBI debit card" not in result_html


def test_xss_and_sqli_payloads_are_safely_escaped_and_csp_is_present(tmp_path):
    app = _build_app(tmp_path)
    client = app.test_client()

    lost_resp = client.get("/report/lost")
    assert "script-src 'self'" in lost_resp.headers.get("Content-Security-Policy", "")
    token = _extract_csrf(lost_resp.get_data(as_text=True))

    xss_title = "<script>alert('xss')</script> ' OR 1=1 --"
    resp = client.post(
        "/report/lost",
        data={
            "csrf_token": token,
            "title": xss_title,
            "description": "<img src=x onerror=alert(1)>",
            "location_text": "Library'; DROP TABLE lost_reports; --",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "<script>alert('xss')</script>" not in html
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in html

