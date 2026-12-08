from contextlib import contextmanager
from datetime import datetime, timezone
import sqlite3
from typing import Iterator

from app.models import (
    FoundReport,
    LostReport,
    MatchRecord,
    NotificationRecord,
    VerificationSession,
)
from app.storage.base import StorageBackend

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS lost_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    item_type TEXT NOT NULL DEFAULT '',
    colour TEXT NOT NULL DEFAULT '',
    brand TEXT NOT NULL DEFAULT '',
    distinctive_features TEXT NOT NULL DEFAULT '',
    location_text TEXT NOT NULL DEFAULT '',
    latitude REAL,
    longitude REAL,
    lost_at TEXT NOT NULL DEFAULT '',
    reporter_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS found_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    item_type TEXT NOT NULL DEFAULT '',
    colour TEXT NOT NULL DEFAULT '',
    brand TEXT NOT NULL DEFAULT '',
    distinctive_features TEXT NOT NULL DEFAULT '',
    location_text TEXT NOT NULL DEFAULT '',
    latitude REAL,
    longitude REAL,
    found_at TEXT NOT NULL DEFAULT '',
    image_filename TEXT NOT NULL DEFAULT '',
    image_hash TEXT NOT NULL DEFAULT '',
    vision_analysis_json TEXT NOT NULL DEFAULT '',
    private_detail TEXT NOT NULL DEFAULT '',
    collection_location TEXT NOT NULL DEFAULT '',
    collection_instructions TEXT NOT NULL DEFAULT '',
    finder_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_found_image_hash ON found_reports(image_hash);
CREATE INDEX IF NOT EXISTS idx_found_image_hash_analyzed ON found_reports(image_hash) WHERE vision_analysis_json != '';

CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lost_report_id INTEGER NOT NULL,
    found_report_id INTEGER NOT NULL,
    score REAL NOT NULL CHECK (score >= 0 AND score <= 100),
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'verified', 'rejected')),
    created_at TEXT NOT NULL,
    UNIQUE (lost_report_id, found_report_id),
    FOREIGN KEY (lost_report_id) REFERENCES lost_reports(id) ON DELETE CASCADE,
    FOREIGN KEY (found_report_id) REFERENCES found_reports(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_matches_lost_score ON matches(lost_report_id, score DESC);

CREATE TABLE IF NOT EXISTS verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL UNIQUE,
    question TEXT NOT NULL,
    attempts_used INTEGER NOT NULL DEFAULT 0 CHECK (attempts_used >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'passed', 'locked')),
    last_answer TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (match_id) REFERENCES matches(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id INTEGER NOT NULL UNIQUE,
    recipient_name TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    collection_location TEXT NOT NULL,
    collection_instructions TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (match_id) REFERENCES matches(id) ON DELETE CASCADE
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStorage(StorageBackend):
    """SQLite implementation of StorageBackend with parameterized queries and transactions."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._transaction() as conn:
            conn.executescript(SCHEMA_SQL)

    def create_lost_report(self, report: LostReport) -> LostReport:
        now = report.created_at or _utc_now()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO lost_reports (
                    title, description, item_type, colour, brand, distinctive_features,
                    location_text, latitude, longitude, lost_at, reporter_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.title,
                    report.description,
                    report.item_type,
                    report.colour,
                    report.brand,
                    report.distinctive_features,
                    report.location_text,
                    report.latitude,
                    report.longitude,
                    report.lost_at,
                    report.reporter_name,
                    now,
                ),
            )
            report.id = cur.lastrowid
            report.created_at = now
        return report

    def get_lost_report(self, report_id: int) -> LostReport | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM lost_reports WHERE id = ?", (report_id,)).fetchone()
        return _row_to_lost(row) if row else None

    def list_lost_reports(self) -> list[LostReport]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM lost_reports ORDER BY id DESC").fetchall()
        return [_row_to_lost(r) for r in rows]

    def create_found_report(self, report: FoundReport) -> FoundReport:
        now = report.created_at or _utc_now()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO found_reports (
                    title, description, item_type, colour, brand, distinctive_features,
                    location_text, latitude, longitude, found_at, image_filename, image_hash,
                    vision_analysis_json, private_detail, collection_location,
                    collection_instructions, finder_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.title,
                    report.description,
                    report.item_type,
                    report.colour,
                    report.brand,
                    report.distinctive_features,
                    report.location_text,
                    report.latitude,
                    report.longitude,
                    report.found_at,
                    report.image_filename,
                    report.image_hash,
                    report.vision_analysis_json,
                    report.private_detail,
                    report.collection_location,
                    report.collection_instructions,
                    report.finder_name,
                    now,
                ),
            )
            report.id = cur.lastrowid
            report.created_at = now
        return report

    def get_found_report(self, report_id: int) -> FoundReport | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM found_reports WHERE id = ?", (report_id,)).fetchone()
        return _row_to_found(row) if row else None

    def list_found_reports(self) -> list[FoundReport]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM found_reports ORDER BY id DESC").fetchall()
        return [_row_to_found(r) for r in rows]

    def get_found_report_by_image_hash(self, image_hash: str) -> FoundReport | None:
        if not image_hash:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM found_reports WHERE image_hash = ? ORDER BY id DESC LIMIT 1",
                (image_hash,),
            ).fetchone()
        return _row_to_found(row) if row else None

    def get_cached_vision_by_hash(self, image_hash: str) -> FoundReport | None:
        if not image_hash:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM found_reports WHERE image_hash = ? AND vision_analysis_json != '' ORDER BY id DESC LIMIT 1",
                (image_hash,),
            ).fetchone()
        return _row_to_found(row) if row else None

    def update_found_vision_analysis(
        self,
        report_id: int,
        analysis_json: str,
        *,
        item_type: str = "",
        colour: str = "",
        brand: str = "",
        distinctive_features: str = "",
    ) -> FoundReport | None:
        with self._transaction() as conn:
            conn.execute(
                """
                UPDATE found_reports
                SET vision_analysis_json = ?,
                    item_type = CASE WHEN ? != '' THEN ? ELSE item_type END,
                    colour = CASE WHEN ? != '' THEN ? ELSE colour END,
                    brand = CASE WHEN ? != '' THEN ? ELSE brand END,
                    distinctive_features = CASE WHEN ? != '' THEN ? ELSE distinctive_features END
                WHERE id = ?
                """,
                (
                    analysis_json,
                    item_type,
                    item_type,
                    colour,
                    colour,
                    brand,
                    brand,
                    distinctive_features,
                    distinctive_features,
                    report_id,
                ),
            )
        return self.get_found_report(report_id)

    def create_or_update_match(
        self,
        lost_report_id: int,
        found_report_id: int,
        score: float,
        reason: str,
    ) -> MatchRecord:
        now = _utc_now()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO matches (lost_report_id, found_report_id, score, reason, status, created_at)
                VALUES (?, ?, ?, ?, 'pending', ?)
                ON CONFLICT(lost_report_id, found_report_id) DO UPDATE SET
                    score = excluded.score,
                    reason = excluded.reason
                """,
                (lost_report_id, found_report_id, score, reason, now),
            )
            row = conn.execute(
                "SELECT * FROM matches WHERE lost_report_id = ? AND found_report_id = ?",
                (lost_report_id, found_report_id),
            ).fetchone()
        return _row_to_match(row)

    def upsert_matches_batch(
        self,
        items: list[tuple[int, int, float, str]],
    ) -> list[MatchRecord]:
        if not items:
            return []
        now = _utc_now()
        results: list[MatchRecord] = []
        with self._transaction() as conn:
            for lost_report_id, found_report_id, score, reason in items:
                conn.execute(
                    """
                    INSERT INTO matches (lost_report_id, found_report_id, score, reason, status, created_at)
                    VALUES (?, ?, ?, ?, 'pending', ?)
                    ON CONFLICT(lost_report_id, found_report_id) DO UPDATE SET
                        score = excluded.score,
                        reason = excluded.reason
                    """,
                    (lost_report_id, found_report_id, score, reason, now),
                )
                row = conn.execute(
                    "SELECT * FROM matches WHERE lost_report_id = ? AND found_report_id = ?",
                    (lost_report_id, found_report_id),
                ).fetchone()
                results.append(_row_to_match(row))
        return results

    def get_match(self, match_id: int) -> MatchRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
        return _row_to_match(row) if row else None

    def list_matches_for_lost_report(self, lost_report_id: int) -> list[MatchRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM matches WHERE lost_report_id = ? ORDER BY score DESC, id ASC",
                (lost_report_id,),
            ).fetchall()
        return [_row_to_match(r) for r in rows]

    def create_or_get_verification(
        self,
        match_id: int,
        question: str,
        max_attempts: int = 3,
    ) -> VerificationSession:
        now = _utc_now()
        with self._transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
            if existing:
                return _row_to_verification(existing)
            conn.execute(
                """
                INSERT INTO verifications (
                    match_id, question, attempts_used, max_attempts, status, last_answer, created_at, updated_at
                ) VALUES (?, ?, 0, ?, 'pending', '', ?, ?)
                """,
                (match_id, question, max_attempts, now, now),
            )
            row = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return _row_to_verification(row)

    def get_verification_by_match(self, match_id: int) -> VerificationSession | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return _row_to_verification(row) if row else None

    def record_verification_attempt(
        self,
        match_id: int,
        answer: str,
        passed: bool,
    ) -> VerificationSession:
        now = _utc_now()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
            if not row:
                raise ValueError(f"Verification session not found for match {match_id}")

            session = _row_to_verification(row)
            if session.status in ("passed", "locked"):
                return session

            new_attempts = session.attempts_used + 1
            if passed:
                new_status = "passed"
                conn.execute(
                    "UPDATE matches SET status = 'verified' WHERE id = ?", (match_id,)
                )
            elif new_attempts >= session.max_attempts:
                new_status = "locked"
            else:
                new_status = "pending"

            conn.execute(
                """
                UPDATE verifications
                SET attempts_used = ?, status = ?, last_answer = ?, updated_at = ?
                WHERE match_id = ?
                """,
                (new_attempts, new_status, answer, now, match_id),
            )
            updated = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return _row_to_verification(updated)

    def create_notification(
        self,
        match_id: int,
        recipient_name: str,
        message: str,
        collection_location: str,
        collection_instructions: str,
    ) -> NotificationRecord:
        now = _utc_now()
        with self._transaction() as conn:
            conn.execute(
                """
                INSERT INTO notifications (
                    match_id, recipient_name, message, collection_location, collection_instructions, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(match_id) DO UPDATE SET
                    recipient_name = excluded.recipient_name,
                    message = excluded.message,
                    collection_location = excluded.collection_location,
                    collection_instructions = excluded.collection_instructions
                """,
                (match_id, recipient_name, message, collection_location, collection_instructions, now),
            )
            row = conn.execute(
                "SELECT * FROM notifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return _row_to_notification(row)

    def get_notification_by_match(self, match_id: int) -> NotificationRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM notifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return _row_to_notification(row) if row else None


def _row_to_lost(row: sqlite3.Row) -> LostReport:
    return LostReport(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        item_type=row["item_type"],
        colour=row["colour"],
        brand=row["brand"],
        distinctive_features=row["distinctive_features"],
        location_text=row["location_text"],
        latitude=row["latitude"],
        longitude=row["longitude"],
        lost_at=row["lost_at"],
        reporter_name=row["reporter_name"],
        created_at=row["created_at"],
    )


def _row_to_found(row: sqlite3.Row) -> FoundReport:
    return FoundReport(
        id=row["id"],
        title=row["title"],
        description=row["description"],
        item_type=row["item_type"],
        colour=row["colour"],
        brand=row["brand"],
        distinctive_features=row["distinctive_features"],
        location_text=row["location_text"],
        latitude=row["latitude"],
        longitude=row["longitude"],
        found_at=row["found_at"],
        image_filename=row["image_filename"],
        image_hash=row["image_hash"],
        vision_analysis_json=row["vision_analysis_json"],
        private_detail=row["private_detail"],
        collection_location=row["collection_location"],
        collection_instructions=row["collection_instructions"],
        finder_name=row["finder_name"],
        created_at=row["created_at"],
    )


def _row_to_match(row: sqlite3.Row) -> MatchRecord:
    return MatchRecord(
        id=row["id"],
        lost_report_id=row["lost_report_id"],
        found_report_id=row["found_report_id"],
        score=row["score"],
        reason=row["reason"],
        status=row["status"],
        created_at=row["created_at"],
    )


def _row_to_verification(row: sqlite3.Row) -> VerificationSession:
    return VerificationSession(
        id=row["id"],
        match_id=row["match_id"],
        question=row["question"],
        attempts_used=row["attempts_used"],
        max_attempts=row["max_attempts"],
        status=row["status"],
        last_answer=row["last_answer"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_notification(row: sqlite3.Row) -> NotificationRecord:
    return NotificationRecord(
        id=row["id"],
        match_id=row["match_id"],
        recipient_name=row["recipient_name"],
        message=row["message"],
        collection_location=row["collection_location"],
        collection_instructions=row["collection_instructions"],
        created_at=row["created_at"],
    )

