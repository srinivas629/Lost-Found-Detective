from io import BytesIO
import os

from flask import render_template_string
from PIL import Image
import pytest
from werkzeug.datastructures import FileStorage

from app import create_app
from app.validation import (
    MAX_IMAGE_BYTES,
    ValidationError,
    validate_and_save_image,
    validate_coordinates,
    validate_found_report_form,
    validate_lost_report_form,
    validate_report_type,
    validate_text,
    validate_timestamp,
)


def _make_image_bytes(fmt: str = "JPEG", size: tuple[int, int] = (20, 20)) -> bytes:
    buf = BytesIO()
    img = Image.new("RGB", size, color=(66, 106, 230))
    img.save(buf, format=fmt)
    return buf.getvalue()


def test_text_report_type_timestamp_and_coordinates_validation():
    assert validate_text("  Blue wallet  ", "Title", max_length=50) == "Blue wallet"
    with pytest.raises(ValueError):
        validate_text("   ", "Title", required=True)
    with pytest.raises(ValueError):
        validate_text("x" * 51, "Title", max_length=50)
    with pytest.raises(ValueError):
        validate_text("bad\x00text", "Title")

    assert validate_report_type(" LOST ") == "lost"
    assert validate_report_type("found") == "found"
    with pytest.raises(ValueError):
        validate_report_type("other")

    assert validate_timestamp("2026-12-08T10:30:00Z").startswith("2026-12-08T10:30:00")
    with pytest.raises(ValueError):
        validate_timestamp("not-a-date")

    assert validate_coordinates("12.9716", "77.5946") == (12.9716, 77.5946)
    assert validate_coordinates("", "") == (None, None)
    with pytest.raises(ValueError):
        validate_coordinates("12.9716", "")
    with pytest.raises(ValueError):
        validate_coordinates("95.0", "77.5")
    with pytest.raises(ValueError):
        validate_coordinates("nan", "77.5")


def test_form_validators_accept_valid_and_reject_missing_fields():
    lost = validate_lost_report_form(
        {
            "title": "Black wallet",
            "description": "Lost near gate 2",
            "location_text": "Main Gate",
            "lost_at": "2026-12-08T09:15",
        }
    )
    assert lost["title"] == "Black wallet"

    with pytest.raises(ValidationError) as exc_info:
        validate_found_report_form({"title": "Wallet"})
    assert "private_detail" in exc_info.value.errors
    assert "collection_location" in exc_info.value.errors


def test_upload_rejects_extension_content_mismatch_oversized_and_malformed(tmp_path):
    upload_dir = tmp_path / "uploads"

    # Valid JPEG with path traversal attempt in filename
    jpeg_bytes = _make_image_bytes("JPEG")
    fs_valid = FileStorage(
        stream=BytesIO(jpeg_bytes),
        filename="../../etc/passwd/../../my_photo.jpg",
        content_type="image/jpeg",
    )
    saved = validate_and_save_image(fs_valid, str(upload_dir))
    assert saved.filename.endswith(".jpg")
    assert ".." not in saved.filename
    assert "passwd" not in saved.filename
    assert (upload_dir / saved.filename).is_file()

    # Extension/content mismatch: PNG bytes claiming .jpg
    png_bytes = _make_image_bytes("PNG")
    fs_mismatch = FileStorage(stream=BytesIO(png_bytes), filename="fake.jpg", content_type="image/jpeg")
    with pytest.raises(ValueError, match="does not match"):
        validate_and_save_image(fs_mismatch, str(upload_dir))

    # Malformed image bytes claiming .png
    fs_bad = FileStorage(stream=BytesIO(b"not an image"), filename="bad.png", content_type="image/png")
    with pytest.raises(ValueError, match="not a valid"):
        validate_and_save_image(fs_bad, str(upload_dir))

    # Oversized file (> 2 MB)
    oversized = FileStorage(
        stream=BytesIO(b"\xff\xd8\xff" + b"0" * (MAX_IMAGE_BYTES + 10)),
        filename="huge.jpg",
        content_type="image/jpeg",
    )
    with pytest.raises(ValueError, match="2 MB"):
        validate_and_save_image(oversized, str(upload_dir))


def test_csrf_protection_and_jinja_autoescaping(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": str(tmp_path / "csrf.db"),
            "SECRET_KEY": "test-secret",
        }
    )

    @app.route("/test-csrf", methods=["GET", "POST"])
    def _test_csrf():
        return render_template_string("{{ csrf_token() }}|{{ user_input }}", user_input="<script>alert(1)</script>")

    client = app.test_client()

    # POST without CSRF token is rejected with 403
    resp_missing = client.post("/test-csrf", data={})
    assert resp_missing.status_code == 403

    # GET sets session CSRF token and autoescapes HTML
    resp_get = client.get("/test-csrf")
    assert resp_get.status_code == 200
    body = resp_get.get_data(as_text=True)
    token, escaped = body.split("|", 1)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in escaped

    # POST with valid CSRF token succeeds
    resp_ok = client.post("/test-csrf", data={"csrf_token": token})
    assert resp_ok.status_code == 200
    assert resp_ok.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp_ok.headers.get("X-Frame-Options") == "DENY"
    assert resp_ok.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"

