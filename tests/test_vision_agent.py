import json
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from app.agents.vision_agent import analyze_found_item_image
from app.models import FoundReport
from app.storage import SQLiteStorage


def _write_test_jpeg(path) -> str:
    buf = BytesIO()
    Image.new("RGB", (24, 24), color=(20, 40, 120)).save(buf, format="JPEG")
    file_path = path / "sample.jpg"
    file_path.write_bytes(buf.getvalue())
    return str(file_path)


class _FakeModels:
    def __init__(self, response_text: str | None = None, exc: Exception | None = None):
        self.response_text = response_text
        self.exc = exc
        self.calls = 0

    def generate_content(self, *, model, contents, config):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(text=self.response_text)


class _FakeClient:
    def __init__(self, models: _FakeModels):
        self.models = models


@pytest.fixture()
def storage(tmp_path):
    repo = SQLiteStorage(str(tmp_path / "vision_test.db"))
    repo.init_db()
    return repo


def test_vision_agent_success_and_cached_reuse(storage: SQLiteStorage, tmp_path):
    img_path = _write_test_jpeg(tmp_path)
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Found wallet",
            description="Leather wallet near gate",
            location_text="Gate 2",
            image_filename="sample.jpg",
            image_hash="hash_wallet_1",
        )
    )

    fake_models = _FakeModels(
        json.dumps(
            {
                "item_type": "Wallet",
                "colour": "Black",
                "brand": "Wildcraft",
                "distinctive_features": "White stitching on edge",
            }
        )
    )
    def factory(_key):
        return _FakeClient(fake_models)

    res1 = analyze_found_item_image(
        storage,
        found.id,
        img_path,
        api_key="test-key-123",
        model="gemini-2.5-flash",
        client_factory=factory,
    )
    assert res1.status == "ok"
    assert res1.cached is False
    assert res1.item_type == "Wallet"
    assert fake_models.calls == 1

    persisted = storage.get_found_report(found.id)
    assert persisted.colour == "Black"
    assert persisted.brand == "Wildcraft"
    assert json.loads(persisted.vision_analysis_json)["item_type"] == "Wallet"

    # Second call on same report must reuse persisted result without calling Gemini
    res2 = analyze_found_item_image(
        storage,
        found.id,
        img_path,
        api_key="test-key-123",
        client_factory=factory,
    )
    assert res2.status == "ok"
    assert res2.cached is True
    assert fake_models.calls == 1

    # Another report with the same image_hash also reuses cached analysis
    found_dup = storage.create_found_report(
        FoundReport(
            id=None,
            title="Same photo",
            description="Uploaded again",
            location_text="Gate 2",
            image_filename="sample.jpg",
            image_hash="hash_wallet_1",
        )
    )
    res3 = analyze_found_item_image(
        storage,
        found_dup.id,
        img_path,
        api_key="test-key-123",
        client_factory=factory,
    )
    assert res3.status == "ok"
    assert res3.cached is True
    assert fake_models.calls == 1


def test_vision_agent_missing_api_key_returns_manual_required(storage: SQLiteStorage, tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    img_path = _write_test_jpeg(tmp_path)
    found = storage.create_found_report(
        FoundReport(id=None, title="Found key", description="Blue key", image_filename="sample.jpg")
    )

    called = False

    def _fail_if_called(_key):
        nonlocal called
        called = True
        return _FakeClient(_FakeModels("{}"))

    res = analyze_found_item_image(storage, found.id, img_path, client_factory=_fail_if_called)
    assert res.status == "manual_required"
    assert res.reason == "missing_api_key"
    assert res.item_type == ""
    assert called is False


def test_vision_agent_malformed_json_and_overlong_field(storage: SQLiteStorage, tmp_path):
    img_path = _write_test_jpeg(tmp_path)
    found = storage.create_found_report(
        FoundReport(id=None, title="Found bag", description="Red bag", image_filename="sample.jpg")
    )

    def bad_json_factory(_key):
        return _FakeClient(_FakeModels("not json at all"))
    res_bad = analyze_found_item_image(
        storage, found.id, img_path, api_key="test-key", client_factory=bad_json_factory
    )
    assert res_bad.status == "manual_required"
    assert res_bad.reason == "invalid_response"
    assert storage.get_found_report(found.id).vision_analysis_json == ""

    overlong_payload = json.dumps(
        {
            "item_type": "x" * 100,  # exceeds FIELD_LIMITS["item_type"] == 60
            "colour": "red",
            "brand": "Unknown",
            "distinctive_features": "zipper",
        }
    )
    def overlong_factory(_key):
        return _FakeClient(_FakeModels(overlong_payload))
    res_long = analyze_found_item_image(
        storage, found.id, img_path, api_key="test-key", client_factory=overlong_factory
    )
    assert res_long.status == "manual_required"
    assert res_long.reason == "invalid_response"


def test_vision_agent_api_failure_preserves_report(storage: SQLiteStorage, tmp_path):
    img_path = _write_test_jpeg(tmp_path)
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Found glasses",
            description="Round frames",
            item_type="glasses",
            colour="black",
            image_filename="sample.jpg",
        )
    )

    def err_factory(_key):
        return _FakeClient(_FakeModels(exc=RuntimeError("Quota exceeded")))
    res = analyze_found_item_image(
        storage, found.id, img_path, api_key="test-key", client_factory=err_factory
    )
    assert res.status == "manual_required"
    assert res.reason == "api_error"

    preserved = storage.get_found_report(found.id)
    assert preserved.item_type == "glasses"
    assert preserved.colour == "black"
    assert preserved.vision_analysis_json == ""

