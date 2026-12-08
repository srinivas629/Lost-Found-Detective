import json

import pytest

from app import create_app
from app.models import FoundReport, LostReport
from app.storage import FirestoreStorage, create_storage_backend


class _FakeSnapshot:
    def __init__(self, data: dict | None):
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, store: dict[str, dict], doc_id: str):
        self._store = store
        self._doc_id = doc_id

    def get(self):
        return _FakeSnapshot(self._store.get(self._doc_id))

    def set(self, data: dict):
        self._store[self._doc_id] = dict(data)


class _FakeQuery:
    def __init__(self, docs: list[dict]):
        self._docs = docs

    def where(self, field: str, op: str, value: object):
        assert op == "=="
        return _FakeQuery([d for d in self._docs if d.get(field) == value])

    def stream(self):
        return [_FakeSnapshot(v) for v in self._docs]


class _FakeCollection:
    def __init__(self, store: dict[str, dict]):
        self._store = store

    def document(self, doc_id: str):
        return _FakeDocRef(self._store, doc_id)

    def where(self, field: str, op: str, value: object):
        return _FakeQuery(list(self._store.values())).where(field, op, value)

    def stream(self):
        return [_FakeSnapshot(v) for v in self._store.values()]


class _FakeFirestoreClient:
    def __init__(self):
        self._collections: dict[str, dict[str, dict]] = {}

    def collection(self, name: str):
        return _FakeCollection(self._collections.setdefault(name, {}))


def test_firestore_storage_crud_match_verify_and_notify():
    fake_client = _FakeFirestoreClient()
    repo = FirestoreStorage(
        project_id="demo-project",
        client_factory=lambda _p, _c: fake_client,
    )
    repo.init_db()

    lost = repo.create_lost_report(
        LostReport(id=None, title="Black wallet", description="Lost near gate", location_text="Gate 2")
    )
    found = repo.create_found_report(
        FoundReport(
            id=None,
            title="Found wallet",
            description="Leather wallet",
            image_filename="img.jpg",
            image_hash="hash123",
            private_detail="SBI card",
            collection_location="Security Desk",
            collection_instructions="Bring ID",
        )
    )
    assert lost.id == 1
    assert found.id == 1
    assert repo.get_lost_report(1).title == "Black wallet"
    assert repo.get_found_report_by_image_hash("hash123").id == 1

    updated = repo.update_found_vision_analysis(found.id, json.dumps({"item_type": "wallet"}), item_type="wallet")
    assert updated.item_type == "wallet"

    # Match creation & duplicate prevention
    m1 = repo.create_or_update_match(lost.id, found.id, 70.0, "Initial")
    m2 = repo.create_or_update_match(lost.id, found.id, 88.0, "Updated")
    assert m1.id == m2.id
    assert len(repo.list_matches_for_lost_report(lost.id)) == 1

    # Verification attempt limit & pass flow
    session = repo.create_or_get_verification(m1.id, "Which card is inside?", max_attempts=3)
    assert session.status == "pending"
    s1 = repo.record_verification_attempt(m1.id, "HDFC", passed=False)
    assert s1.attempts_used == 1
    s2 = repo.record_verification_attempt(m1.id, "SBI card", passed=True)
    assert s2.status == "passed"
    assert repo.get_match(m1.id).status == "verified"

    # Notification
    notif = repo.create_notification(m1.id, "Rahul", "Ready", "Security Desk", "Bring ID")
    assert repo.get_notification_by_match(m1.id).id == notif.id


def test_storage_backend_selection_and_fallback_policy(tmp_path):
    # 1. Firestore selected with valid mocked client -> firestore active
    fake_client = _FakeFirestoreClient()
    app_fs = create_app(
        {
            "TESTING": True,
            "STORAGE_BACKEND": "firestore",
            "FIRESTORE_PROJECT_ID": "demo-project",
            "FIRESTORE_CLIENT_FACTORY": lambda _p, _c: fake_client,
        }
    )
    assert app_fs.extensions["storage_backend_name"] == "firestore"

    # 2. Missing credentials + fallback allowed -> falls back to sqlite
    app_fallback = create_app(
        {
            "TESTING": True,
            "STORAGE_BACKEND": "firestore",
            "STORAGE_ALLOW_SQLITE_FALLBACK": "true",
            "FIRESTORE_PROJECT_ID": "",
            "GOOGLE_APPLICATION_CREDENTIALS": "",
            "DATABASE_PATH": str(tmp_path / "fallback.db"),
        }
    )
    assert app_fallback.extensions["storage_backend_name"] == "sqlite"

    # 3. Missing credentials + fallback disabled -> raises RuntimeError
    with pytest.raises(RuntimeError, match="missing/invalid"):
        create_storage_backend(
            {
                "STORAGE_BACKEND": "firestore",
                "STORAGE_ALLOW_SQLITE_FALLBACK": "false",
                "FIRESTORE_PROJECT_ID": "",
                "GOOGLE_APPLICATION_CREDENTIALS": "",
                "DATABASE_PATH": str(tmp_path / "unused.db"),
            }
        )

