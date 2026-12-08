from abc import ABC, abstractmethod

from app.models import (
    FoundReport,
    LostReport,
    MatchRecord,
    NotificationRecord,
    VerificationSession,
)


class StorageBackend(ABC):
    """Abstract storage contract implemented by SQLite and Firestore adapters."""

    @abstractmethod
    def init_db(self) -> None:
        """Initialize storage schema/collections."""

    @abstractmethod
    def create_lost_report(self, report: LostReport) -> LostReport:
        """Persist a new lost-item report."""

    @abstractmethod
    def get_lost_report(self, report_id: int) -> LostReport | None:
        """Fetch a lost-item report by ID."""

    @abstractmethod
    def list_lost_reports(self) -> list[LostReport]:
        """List all lost-item reports, newest first."""

    @abstractmethod
    def create_found_report(self, report: FoundReport) -> FoundReport:
        """Persist a new found-item report."""

    @abstractmethod
    def get_found_report(self, report_id: int) -> FoundReport | None:
        """Fetch a found-item report by ID."""

    @abstractmethod
    def list_found_reports(self) -> list[FoundReport]:
        """List all found-item reports, newest first."""

    @abstractmethod
    def get_found_report_by_image_hash(self, image_hash: str) -> FoundReport | None:
        """Find an existing found report with the given image hash."""

    @abstractmethod
    def get_cached_vision_by_hash(self, image_hash: str) -> FoundReport | None:
        """Find an existing found report with cached vision analysis for the given image hash."""

    @abstractmethod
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
        """Merge AI vision analysis without overwriting user-entered attributes."""

    @abstractmethod
    def create_or_update_match(
        self,
        lost_report_id: int,
        found_report_id: int,
        score: float,
        reason: str,
    ) -> MatchRecord:
        """Insert or update a match record for a lost/found pair."""

    def upsert_matches_batch(
        self,
        items: list[tuple[int, int, float, str]],
    ) -> list[MatchRecord]:
        """Insert or update multiple match records (batch overrideable)."""
        return [
            self.create_or_update_match(lost_id, found_id, score, reason)
            for lost_id, found_id, score, reason in items
        ]

    @abstractmethod
    def get_match(self, match_id: int) -> MatchRecord | None:
        """Fetch a match record by ID."""

    @abstractmethod
    def list_matches_for_lost_report(self, lost_report_id: int) -> list[MatchRecord]:
        """List ranked match records for a lost report, highest score first."""

    @abstractmethod
    def create_or_get_verification(
        self,
        match_id: int,
        question: str,
        max_attempts: int = 3,
    ) -> VerificationSession:
        """Create a verification session for a match or return the existing one."""

    @abstractmethod
    def get_verification_by_match(self, match_id: int) -> VerificationSession | None:
        """Fetch a verification session by match ID."""

    @abstractmethod
    def get_verification_by_claim_token(self, claim_token: str) -> VerificationSession | None:
        """Fetch a verification session by its secret claim token."""

    @abstractmethod
    def record_verification_attempt(
        self,
        match_id: int,
        answer: str,
        passed: bool,
    ) -> VerificationSession:
        """Record a verification attempt and update session, match, and found item state."""

    @abstractmethod
    def create_notification(
        self,
        match_id: int,
        recipient_name: str,
        message: str,
        collection_location: str,
        collection_instructions: str,
    ) -> NotificationRecord:
        """Persist an in-app collection notification for a verified match."""

    @abstractmethod
    def get_notification_by_match(self, match_id: int) -> NotificationRecord | None:
        """Fetch the collection notification for a match, if any."""
