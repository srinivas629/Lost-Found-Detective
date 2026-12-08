import logging
import os
from collections.abc import Mapping

from app.storage.base import StorageBackend
from app.storage.firestore_repo import FirestoreStorage
from app.storage.sqlite_repo import SQLiteStorage

logger = logging.getLogger(__name__)


def _parse_bool(value: object, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def create_storage_backend(config: Mapping[str, object]) -> tuple[StorageBackend, str]:
    """Select and initialize SQLite or Firestore storage according to config & fallback policy."""
    requested = str(config.get("STORAGE_BACKEND", "sqlite")).strip().lower() or "sqlite"
    allow_fallback = _parse_bool(config.get("STORAGE_ALLOW_SQLITE_FALLBACK", True), default=True)
    db_path = str(config.get("DATABASE_PATH", "lost_and_found.db"))

    if requested not in ("sqlite", "firestore", "auto"):
        raise ValueError(f"Unsupported STORAGE_BACKEND: {requested}")

    if requested in ("firestore", "auto"):
        project_id = str(config.get("FIRESTORE_PROJECT_ID", "")).strip()
        creds_path = str(config.get("GOOGLE_APPLICATION_CREDENTIALS", "")).strip()
        client_factory = config.get("FIRESTORE_CLIENT_FACTORY")

        missing_config = not project_id or (not creds_path and client_factory is None)
        missing_file = bool(creds_path) and not os.path.isfile(creds_path) and client_factory is None

        if not missing_config and not missing_file:
            try:
                repo = FirestoreStorage(
                    project_id=project_id,
                    credentials_path=creds_path,
                    client_factory=client_factory,  # type: ignore[arg-type]
                )
                repo.init_db()
                return repo, "firestore"
            except Exception as exc:
                if not allow_fallback and requested == "firestore":
                    raise RuntimeError("Firestore initialization failed and SQLite fallback is disabled.") from exc
                logger.warning("Firestore initialization failed (%s); falling back to SQLite.", type(exc).__name__)
        else:
            if not allow_fallback and requested == "firestore":
                raise RuntimeError(
                    "Firestore backend selected, but FIRESTORE_PROJECT_ID or GOOGLE_APPLICATION_CREDENTIALS is missing/invalid."
                )
            if requested == "firestore":
                logger.warning("Firestore credentials/project not configured; falling back to SQLite.")

    sqlite_repo = SQLiteStorage(db_path)
    sqlite_repo.init_db()
    return sqlite_repo, "sqlite"


__all__ = ["FirestoreStorage", "SQLiteStorage", "StorageBackend", "create_storage_backend"]
