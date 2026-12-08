import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from app.models import (
    FoundReport,
    LostReport,
    MatchRecord,
    NotificationRecord,
    VerificationSession,
)
from app.storage._mappers import (
    merge_vision_field,
    row_to_found,
    row_to_lost,
    row_to_match,
    row_to_notification,
    row_to_verification,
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
    vision_status TEXT NOT NULL DEFAULT 'pending',
    ai_item_type TEXT NOT NULL DEFAULT '',
    ai_colour TEXT NOT NULL DEFAULT '',
    ai_brand TEXT NOT NULL DEFAULT '',
    ai_distinctive_features TEXT NOT NULL DEFAULT '',
    private_detail TEXT NOT NULL DEFAULT '',
    collection_location TEXT NOT NULL DEFAULT '',
    collection_instructions TEXT NOT NULL DEFAULT '',
    finder_name TEXT NOT NULL DEFAULT '',
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    claim_locked INTEGER NOT NULL DEFAULT 0,
    claimed INTEGER NOT NULL DEFAULT 0,
    claimed_match_id INTEGER,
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
    claim_token TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (match_id) REFERENCES matches(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_verifications_match ON verifications(match_id);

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

_MIGRATIONS: list[tuple[str, str, str]] = [
    ("found_reports", "vision_status", "TEXT NOT NULL DEFAULT 'pending'"),
    ("found_reports", "ai_item_type", "TEXT NOT NULL DEFAULT ''"),
    ("found_reports", "ai_colour", "TEXT NOT NULL DEFAULT ''"),
    ("found_reports", "ai_brand", "TEXT NOT NULL DEFAULT ''"),
    ("found_reports", "ai_distinctive_features", "TEXT NOT NULL DEFAULT ''"),
    ("found_reports", "failed_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("found_reports", "claim_locked", "INTEGER NOT NULL DEFAULT 0"),
    ("found_reports", "claimed", "INTEGER NOT NULL DEFAULT 0"),
    ("found_reports", "claimed_match_id", "INTEGER"),
    ("verifications", "claim_token", "TEXT NOT NULL DEFAULT ''"),
]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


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
            for table, column, ddl in _MIGRATIONS:
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                if column not in cols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_verifications_token ON verifications(claim_token);"
            )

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
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM lost_reports WHERE id = ?", (report_id,)).fetchone()
        return row_to_lost(row) if row else None

    def list_lost_reports(self) -> list[LostReport]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM lost_reports ORDER BY id DESC").fetchall()
        return [row_to_lost(r) for r in rows]

    def create_found_report(self, report: FoundReport) -> FoundReport:
        now = report.created_at or _utc_now()
        with self._transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO found_reports (
                    title, description, item_type, colour, brand, distinctive_features,
                    location_text, latitude, longitude, found_at, image_filename, image_hash,
                    vision_analysis_json, vision_status, ai_item_type, ai_colour, ai_brand,
                    ai_distinctive_features, private_detail, collection_location,
                    collection_instructions, finder_name, failed_attempts, claim_locked,
                    claimed, claimed_match_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    report.vision_status,
                    report.ai_item_type,
                    report.ai_colour,
                    report.ai_brand,
                    report.ai_distinctive_features,
                    report.private_detail,
                    report.collection_location,
                    report.collection_instructions,
                    report.finder_name,
                    report.failed_attempts,
                    int(report.claim_locked),
                    int(report.claimed),
                    report.claimed_match_id,
                    now,
                ),
            )
            report.id = cur.lastrowid
            report.created_at = now
        return report

    def get_found_report(self, report_id: int) -> FoundReport | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM found_reports WHERE id = ?", (report_id,)).fetchone()
        return row_to_found(row) if row else None

    def list_found_reports(self) -> list[FoundReport]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM found_reports ORDER BY id DESC").fetchall()
        return [row_to_found(r) for r in rows]

    def get_found_report_by_image_hash(self, image_hash: str) -> FoundReport | None:
        if not image_hash:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM found_reports WHERE image_hash = ? ORDER BY id DESC LIMIT 1",
                (image_hash,),
            ).fetchone()
        return row_to_found(row) if row else None

    def get_cached_vision_by_hash(self, image_hash: str) -> FoundReport | None:
        if not image_hash:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM found_reports WHERE image_hash = ? AND vision_analysis_json != '' ORDER BY id DESC LIMIT 1",
                (image_hash,),
            ).fetchone()
        return row_to_found(row) if row else None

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
        with self._transaction() as conn:
            row = conn.execute("SELECT * FROM found_reports WHERE id = ?", (report_id,)).fetchone()
            if not row:
                return None
            current = row_to_found(row)
            merged_type = merge_vision_field(current.item_type, item_type)
            merged_colour = merge_vision_field(current.colour, colour)
            merged_brand = merge_vision_field(current.brand, brand)
            merged_features = merge_vision_field(current.distinctive_features, distinctive_features)
            conn.execute(
                """
                UPDATE found_reports
                SET vision_analysis_json = ?,
                    vision_status = ?,
                    ai_item_type = ?,
                    ai_colour = ?,
                    ai_brand = ?,
                    ai_distinctive_features = ?,
                    item_type = ?,
                    colour = ?,
                    brand = ?,
                    distinctive_features = ?
                WHERE id = ?
                """,
                (
                    analysis_json,
                    vision_status,
                    item_type,
                    colour,
                    brand,
                    distinctive_features,
                    merged_type,
                    merged_colour,
                    merged_brand,
                    merged_features,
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
        return self.upsert_matches_batch([(lost_report_id, found_report_id, score, reason)])[0]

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
                results.append(row_to_match(row))
        return results

    def get_match(self, match_id: int) -> MatchRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
        return row_to_match(row) if row else None

    def list_matches_for_lost_report(self, lost_report_id: int) -> list[MatchRecord]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM matches WHERE lost_report_id = ? ORDER BY score DESC, id ASC",
                (lost_report_id,),
            ).fetchall()
        return [row_to_match(r) for r in rows]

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
                return row_to_verification(existing)
            conn.execute(
                """
                INSERT INTO verifications (
                    match_id, question, attempts_used, max_attempts, status, last_answer, claim_token, created_at, updated_at
                ) VALUES (?, ?, 0, ?, 'pending', '', '', ?, ?)
                """,
                (match_id, question, max_attempts, now, now),
            )
            row = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return row_to_verification(row)

    def get_verification_by_match(self, match_id: int) -> VerificationSession | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return row_to_verification(row) if row else None

    def get_verification_by_claim_token(self, claim_token: str) -> VerificationSession | None:
        if not claim_token:
            return None
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM verifications WHERE claim_token = ?", (claim_token,)
            ).fetchone()
        return row_to_verification(row) if row else None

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

            session = row_to_verification(row)
            if session.status in ("passed", "locked"):
                return session

            match_row = conn.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
            found_row = (
                conn.execute(
                    "SELECT * FROM found_reports WHERE id = ?",
                    (match_row["found_report_id"],),
                ).fetchone()
                if match_row
                else None
            )
            if found_row and (found_row["claimed"] or found_row["claim_locked"]):
                conn.execute(
                    "UPDATE verifications SET status = 'locked', updated_at = ? WHERE match_id = ?",
                    (now, match_id),
                )
                locked = conn.execute(
                    "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
                ).fetchone()
                return row_to_verification(locked)

            new_attempts = session.attempts_used + 1
            claim_token = session.claim_token
            if passed:
                new_status = "passed"
                claim_token = claim_token or secrets.token_urlsafe(24)
                conn.execute("UPDATE matches SET status = 'verified' WHERE id = ?", (match_id,))
                if found_row:
                    conn.execute(
                        "UPDATE found_reports SET claimed = 1, claimed_match_id = ? WHERE id = ?",
                        (match_id, found_row["id"]),
                    )
            else:
                total_failed = (int(found_row["failed_attempts"]) + 1) if found_row else new_attempts
                is_locked = new_attempts >= session.max_attempts or total_failed >= session.max_attempts
                new_status = "locked" if is_locked else "pending"
                if found_row:
                    conn.execute(
                        "UPDATE found_reports SET failed_attempts = ?, claim_locked = ? WHERE id = ?",
                        (total_failed, int(is_locked), found_row["id"]),
                    )

            conn.execute(
                """
                UPDATE verifications
                SET attempts_used = ?, status = ?, last_answer = ?, claim_token = ?, updated_at = ?
                WHERE match_id = ?
                """,
                (new_attempts, new_status, answer, claim_token, now, match_id),
            )
            updated = conn.execute(
                "SELECT * FROM verifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return row_to_verification(updated)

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
        return row_to_notification(row)

    def get_notification_by_match(self, match_id: int) -> NotificationRecord | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM notifications WHERE match_id = ?", (match_id,)
            ).fetchone()
        return row_to_notification(row) if row else None
