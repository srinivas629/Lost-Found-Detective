import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.models import (
    FoundReport,
    LostReport,
    MatchRecord,
    NotificationRecord,
    VerificationSession,
)
from app.storage._mappers import dict_to_found, dict_to_lost, merge_vision_field
from app.storage.base import StorageBackend


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _default_firestore_client_factory(project_id: str, credentials_path: str) -> Any:
    from google.cloud import firestore  # lazy import so SQLite works without Firestore installed

    if credentials_path:
        return firestore.Client.from_service_account_json(credentials_path, project=project_id or None)
    return firestore.Client(project=project_id or None)


class FirestoreStorage(StorageBackend):
    """Firebase Firestore implementation of StorageBackend (Spark/free-plan compatible)."""

    def __init__(
        self,
        *,
        project_id: str = "",
        credentials_path: str = "",
        client_factory: Callable[[str, str], Any] | None = None,
    ) -> None:
        self.project_id = project_id
        self.credentials_path = credentials_path
        self._client_factory = client_factory or _default_firestore_client_factory
        self._client: Any = None

    def init_db(self) -> None:
        if self._client is None:
            self._client = self._client_factory(self.project_id, self.credentials_path)

    def _db(self) -> Any:
        if self._client is None:
            self.init_db()
        return self._client

    def _next_id(self, collection_name: str) -> int:
        counter_ref = self._db().collection("_counters").document(collection_name)
        snap = counter_ref.get()
        current = int((snap.to_dict() or {}).get("last_id", 0)) if getattr(snap, "exists", False) else 0
        nxt = current + 1
        counter_ref.set({"last_id": nxt})
        return nxt

    def _query_where(self, collection_name: str, *filters: tuple[str, str, object]) -> list[dict[str, Any]]:
        col = self._db().collection(collection_name)
        if hasattr(col, "where"):
            query = col
            for field, op, value in filters:
                query = query.where(field, op, value)
            return [d.to_dict() or {} for d in query.stream()]
        docs = [d.to_dict() or {} for d in col.stream()]
        return [d for d in docs if all(d.get(field) == value for field, _op, value in filters)]

    def create_lost_report(self, report: LostReport) -> LostReport:
        report_id = self._next_id("lost_reports")
        now = report.created_at or _utc_now()
        report.id = report_id
        report.created_at = now
        self._db().collection("lost_reports").document(str(report_id)).set(
            {
                "id": report_id,
                "title": report.title,
                "description": report.description,
                "item_type": report.item_type,
                "colour": report.colour,
                "brand": report.brand,
                "distinctive_features": report.distinctive_features,
                "location_text": report.location_text,
                "latitude": report.latitude,
                "longitude": report.longitude,
                "lost_at": report.lost_at,
                "reporter_name": report.reporter_name,
                "created_at": now,
            }
        )
        return report

    def get_lost_report(self, report_id: int) -> LostReport | None:
        snap = self._db().collection("lost_reports").document(str(report_id)).get()
        return dict_to_lost(snap.to_dict() or {}) if getattr(snap, "exists", False) else None

    def list_lost_reports(self) -> list[LostReport]:
        items = [dict_to_lost(d.to_dict() or {}) for d in self._db().collection("lost_reports").stream()]
        items.sort(key=lambda r: r.id or 0, reverse=True)
        return items

    def create_found_report(self, report: FoundReport) -> FoundReport:
        report_id = self._next_id("found_reports")
        now = report.created_at or _utc_now()
        report.id = report_id
        report.created_at = now
        self._db().collection("found_reports").document(str(report_id)).set(
            {
                "id": report_id,
                "title": report.title,
                "description": report.description,
                "item_type": report.item_type,
                "colour": report.colour,
                "brand": report.brand,
                "distinctive_features": report.distinctive_features,
                "location_text": report.location_text,
                "latitude": report.latitude,
                "longitude": report.longitude,
                "found_at": report.found_at,
                "image_filename": report.image_filename,
                "image_hash": report.image_hash,
                "vision_analysis_json": report.vision_analysis_json,
                "vision_status": report.vision_status,
                "ai_item_type": report.ai_item_type,
                "ai_colour": report.ai_colour,
                "ai_brand": report.ai_brand,
                "ai_distinctive_features": report.ai_distinctive_features,
                "private_detail": report.private_detail,
                "collection_location": report.collection_location,
                "collection_instructions": report.collection_instructions,
                "finder_name": report.finder_name,
                "failed_attempts": report.failed_attempts,
                "claim_locked": report.claim_locked,
                "claimed": report.claimed,
                "claimed_match_id": report.claimed_match_id,
                "created_at": now,
            }
        )
        return report

    def get_found_report(self, report_id: int) -> FoundReport | None:
        snap = self._db().collection("found_reports").document(str(report_id)).get()
        return dict_to_found(snap.to_dict() or {}) if getattr(snap, "exists", False) else None

    def list_found_reports(self) -> list[FoundReport]:
        items = [dict_to_found(d.to_dict() or {}) for d in self._db().collection("found_reports").stream()]
        items.sort(key=lambda r: r.id or 0, reverse=True)
        return items

    def get_found_report_by_image_hash(self, image_hash: str) -> FoundReport | None:
        if not image_hash:
            return None
        docs = self._query_where("found_reports", ("image_hash", "==", image_hash))
        if not docs:
            return None
        items = [dict_to_found(d) for d in docs]
        items.sort(key=lambda r: r.id or 0, reverse=True)
        return items[0]

    def get_cached_vision_by_hash(self, image_hash: str) -> FoundReport | None:
        if not image_hash:
            return None
        docs = self._query_where("found_reports", ("image_hash", "==", image_hash))
        items = [dict_to_found(d) for d in docs if d.get("vision_analysis_json")]
        if not items:
            return None
        items.sort(key=lambda r: r.id or 0, reverse=True)
        return items[0]

    def update_found_vision_analysis(
        self,
        report_id: int,
        analysis_json: str,
        *,
        item_type: str = "",
        colour: str = "",
        brand: str = "",
        distinctive_features: str = "",
        vision_status: str = "ok",
    ) -> FoundReport | None:
        doc_ref = self._db().collection("found_reports").document(str(report_id))
        snap = doc_ref.get()
        if not getattr(snap, "exists", False):
            return None
        data = snap.to_dict() or {}
        data.update(
            {
                "vision_analysis_json": analysis_json,
                "vision_status": vision_status,
                "ai_item_type": item_type,
                "ai_colour": colour,
                "ai_brand": brand,
                "ai_distinctive_features": distinctive_features,
                "item_type": merge_vision_field(str(data.get("item_type", "")), item_type),
                "colour": merge_vision_field(str(data.get("colour", "")), colour),
                "brand": merge_vision_field(str(data.get("brand", "")), brand),
                "distinctive_features": merge_vision_field(
                    str(data.get("distinctive_features", "")), distinctive_features
                ),
            }
        )
        doc_ref.set(data)
        return dict_to_found(data)

    def create_or_update_match(
        self,
        lost_report_id: int,
        found_report_id: int,
        score: float,
        reason: str,
    ) -> MatchRecord:
        existing = self._find_match_by_pair(lost_report_id, found_report_id)
        if existing is not None:
            data = {
                "id": existing.id,
                "lost_report_id": lost_report_id,
                "found_report_id": found_report_id,
                "score": score,
                "reason": reason,
                "status": existing.status,
                "created_at": existing.created_at,
            }
            self._db().collection("matches").document(str(existing.id)).set(data)
            return _dict_to_match(data)

        match_id = self._next_id("matches")
        data = {
            "id": match_id,
            "lost_report_id": lost_report_id,
            "found_report_id": found_report_id,
            "score": score,
            "reason": reason,
            "status": "pending",
            "created_at": _utc_now(),
        }
        self._db().collection("matches").document(str(match_id)).set(data)
        return _dict_to_match(data)

    def _find_match_by_pair(self, lost_report_id: int, found_report_id: int) -> MatchRecord | None:
        docs = self._query_where(
            "matches",
            ("lost_report_id", "==", lost_report_id),
            ("found_report_id", "==", found_report_id),
        )
        return _dict_to_match(docs[0]) if docs else None

    def get_match(self, match_id: int) -> MatchRecord | None:
        snap = self._db().collection("matches").document(str(match_id)).get()
        return _dict_to_match(snap.to_dict() or {}) if getattr(snap, "exists", False) else None

    def list_matches_for_lost_report(self, lost_report_id: int) -> list[MatchRecord]:
        docs = self._query_where("matches", ("lost_report_id", "==", lost_report_id))
        items = [_dict_to_match(d) for d in docs]
        items.sort(key=lambda m: (-m.score, m.id or 0))
        return items

    def create_or_get_verification(
        self,
        match_id: int,
        question: str,
        max_attempts: int = 3,
    ) -> VerificationSession:
        existing = self.get_verification_by_match(match_id)
        if existing is not None:
            return existing
        verif_id = self._next_id("verifications")
        now = _utc_now()
        data = {
            "id": verif_id,
            "match_id": match_id,
            "question": question,
            "attempts_used": 0,
            "max_attempts": max_attempts,
            "status": "pending",
            "last_answer": "",
            "claim_token": "",
            "created_at": now,
            "updated_at": now,
        }
        self._db().collection("verifications").document(str(match_id)).set(data)
        return _dict_to_verification(data)

    def get_verification_by_match(self, match_id: int) -> VerificationSession | None:
        snap = self._db().collection("verifications").document(str(match_id)).get()
        return _dict_to_verification(snap.to_dict() or {}) if getattr(snap, "exists", False) else None

    def get_verification_by_claim_token(self, claim_token: str) -> VerificationSession | None:
        if not claim_token:
            return None
        docs = self._query_where("verifications", ("claim_token", "==", claim_token))
        return _dict_to_verification(docs[0]) if docs else None

    def record_verification_attempt(
        self,
        match_id: int,
        answer: str,
        passed: bool,
    ) -> VerificationSession:
        doc_ref = self._db().collection("verifications").document(str(match_id))
        snap = doc_ref.get()
        if not getattr(snap, "exists", False):
            raise ValueError(f"Verification session not found for match {match_id}")

        data = snap.to_dict() or {}
        session = _dict_to_verification(data)
        if session.status in ("passed", "locked"):
            return session

        match_ref = self._db().collection("matches").document(str(match_id))
        match_snap = match_ref.get()
        match_data = match_snap.to_dict() or {} if getattr(match_snap, "exists", False) else {}
        found_id = match_data.get("found_report_id")
        found_ref = self._db().collection("found_reports").document(str(found_id)) if found_id else None
        found_snap = found_ref.get() if found_ref else None
        found_data = found_snap.to_dict() or {} if found_snap and getattr(found_snap, "exists", False) else {}

        now = _utc_now()
        if found_data.get("claimed") or found_data.get("claim_locked"):
            data.update({"status": "locked", "updated_at": now})
            doc_ref.set(data)
            return _dict_to_verification(data)

        new_attempts = session.attempts_used + 1
        claim_token = session.claim_token
        if passed:
            new_status = "passed"
            claim_token = claim_token or secrets.token_urlsafe(24)
            if match_data:
                match_data["status"] = "verified"
                match_ref.set(match_data)
            if found_ref and found_data:
                found_data.update({"claimed": True, "claimed_match_id": match_id})
                found_ref.set(found_data)
        else:
            total_failed = int(found_data.get("failed_attempts", 0)) + 1 if found_data else new_attempts
            is_locked = new_attempts >= session.max_attempts or total_failed >= session.max_attempts
            new_status = "locked" if is_locked else "pending"
            if found_ref and found_data:
                found_data.update({"failed_attempts": total_failed, "claim_locked": is_locked})
                found_ref.set(found_data)

        data.update(
            {
                "attempts_used": new_attempts,
                "status": new_status,
                "last_answer": answer,
                "claim_token": claim_token,
                "updated_at": now,
            }
        )
        doc_ref.set(data)
        return _dict_to_verification(data)

    def create_notification(
        self,
        match_id: int,
        recipient_name: str,
        message: str,
        collection_location: str,
        collection_instructions: str,
    ) -> NotificationRecord:
        existing = self.get_notification_by_match(match_id)
        notif_id = existing.id if existing else self._next_id("notifications")
        created_at = existing.created_at if existing else _utc_now()
        data = {
            "id": notif_id,
            "match_id": match_id,
            "recipient_name": recipient_name,
            "message": message,
            "collection_location": collection_location,
            "collection_instructions": collection_instructions,
            "created_at": created_at,
        }
        self._db().collection("notifications").document(str(match_id)).set(data)
        return _dict_to_notification(data)

    def get_notification_by_match(self, match_id: int) -> NotificationRecord | None:
        snap = self._db().collection("notifications").document(str(match_id)).get()
        return _dict_to_notification(snap.to_dict() or {}) if getattr(snap, "exists", False) else None


def _dict_to_match(d: dict[str, Any]) -> MatchRecord:
    return MatchRecord(
        id=d.get("id"),
        lost_report_id=int(d.get("lost_report_id", 0)),
        found_report_id=int(d.get("found_report_id", 0)),
        score=float(d.get("score", 0.0)),
        reason=str(d.get("reason", "")),
        status=str(d.get("status", "pending")),
        created_at=str(d.get("created_at", "")),
    )


def _dict_to_verification(d: dict[str, Any]) -> VerificationSession:
    return VerificationSession(
        id=d.get("id"),
        match_id=int(d.get("match_id", 0)),
        question=str(d.get("question", "")),
        attempts_used=int(d.get("attempts_used", 0)),
        max_attempts=int(d.get("max_attempts", 3)),
        status=str(d.get("status", "pending")),
        last_answer=str(d.get("last_answer", "")),
        claim_token=str(d.get("claim_token", "")),
        created_at=str(d.get("created_at", "")),
        updated_at=str(d.get("updated_at", "")),
    )


def _dict_to_notification(d: dict[str, Any]) -> NotificationRecord:
    return NotificationRecord(
        id=d.get("id"),
        match_id=int(d.get("match_id", 0)),
        recipient_name=str(d.get("recipient_name", "")),
        message=str(d.get("message", "")),
        collection_location=str(d.get("collection_location", "")),
        collection_instructions=str(d.get("collection_instructions", "")),
        created_at=str(d.get("created_at", "")),
    )
