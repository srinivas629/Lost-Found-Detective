import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from google.genai import types

from app.agents._gemini import (
    PLACEHOLDER_API_KEYS,
    create_gemini_client,
    resolve_gemini_settings,
    strip_code_fences,
)
from app.storage.base import StorageBackend
from app.validation import FIELD_LIMITS

logger = logging.getLogger(__name__)

REQUIRED_FIELDS = ("item_type", "colour", "brand", "distinctive_features")

VISION_PROMPT = (
    "Inspect this found-item photo and return a JSON object with exactly four string keys: "
    '"item_type", "colour", "brand", and "distinctive_features". '
    "Keep each value concise and factual based only on what is visible. "
    'Use "Unknown" for brand if not visible.'
)


@dataclass(slots=True)
class VisionResult:
    status: str  # "ok" or "manual_required"
    item_type: str = ""
    colour: str = ""
    brand: str = ""
    distinctive_features: str = ""
    cached: bool = False
    reason: str = ""


def parse_and_validate_vision_json(raw_text: str) -> dict[str, str]:
    """Parse and validate structured vision JSON against required keys and length limits."""
    text = strip_code_fences(raw_text)

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("Vision response is not valid JSON.") from exc

    if not isinstance(payload, dict):
        raise ValueError("Vision response JSON must be an object.")

    cleaned: dict[str, str] = {}
    for key in REQUIRED_FIELDS:
        if key not in payload:
            raise ValueError(f"Vision response missing required key: {key}.")
        val = payload[key]
        if not isinstance(val, str):
            raise ValueError(f"Vision field '{key}' must be a string.")
        stripped = val.strip()
        if "\x00" in stripped:
            raise ValueError(f"Vision field '{key}' contains invalid characters.")
        max_len = FIELD_LIMITS[key]
        if len(stripped) > max_len:
            raise ValueError(f"Vision field '{key}' exceeds max length {max_len}.")
        cleaned[key] = stripped

    if not cleaned["item_type"]:
        raise ValueError("Vision field 'item_type' cannot be empty.")
    return cleaned


def _detect_image_mime_type(image_bytes: bytes, image_path: str) -> str:
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    ext = os.path.splitext(image_path.lower())[1]
    return "image/png" if ext == ".png" else "image/jpeg"


def _find_cached_analysis(storage: StorageBackend, report) -> dict[str, str] | None:
    if report.vision_analysis_json:
        try:
            return parse_and_validate_vision_json(report.vision_analysis_json)
        except ValueError:
            return None

    if report.image_hash:
        cached_report = storage.get_cached_vision_by_hash(report.image_hash)
        if cached_report and cached_report.vision_analysis_json:
            try:
                return parse_and_validate_vision_json(cached_report.vision_analysis_json)
            except ValueError:
                return None
    return None


def analyze_found_item_image(
    storage: StorageBackend,
    report_id: int,
    image_path: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    client_factory: Callable[[str], object] | None = None,
) -> VisionResult:
    """Analyse a found-item photo once with Gemini, caching and reusing results via storage."""
    report = storage.get_found_report(report_id)
    if report is None:
        raise ValueError(f"Found report {report_id} not found.")

    cached = _find_cached_analysis(storage, report)
    if cached is not None:
        if not report.vision_analysis_json:
            storage.update_found_vision_analysis(
                report_id,
                json.dumps(cached),
                item_type=cached["item_type"],
                colour=cached["colour"],
                brand=cached["brand"],
                distinctive_features=cached["distinctive_features"],
            )
        return VisionResult(
            status="ok",
            item_type=cached["item_type"],
            colour=cached["colour"],
            brand=cached["brand"],
            distinctive_features=cached["distinctive_features"],
            cached=True,
            reason="cached",
        )

    resolved_key, resolved_model = resolve_gemini_settings(api_key, model)
    if resolved_key in PLACEHOLDER_API_KEYS:
        storage.update_found_vision_analysis(report_id, "", vision_status="manual_required")
        return VisionResult(status="manual_required", reason="missing_api_key")

    try:
        with open(image_path, "rb") as fh:
            image_bytes = fh.read()
    except OSError:
        logger.warning("Vision analysis could not read image file for report %s.", report_id)
        storage.update_found_vision_analysis(report_id, "", vision_status="manual_required")
        return VisionResult(status="manual_required", reason="image_unreadable")

    mime_type = _detect_image_mime_type(image_bytes, image_path)
    factory = client_factory or create_gemini_client

    try:
        client: Any = factory(resolved_key)
        image_part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
        config = types.GenerateContentConfig(response_mime_type="application/json")
        response = client.models.generate_content(
            model=resolved_model,
            contents=[VISION_PROMPT, image_part],
            config=config,
        )
        raw_text = getattr(response, "text", "") or ""
    except Exception:
        logger.warning("Vision API request failed for report %s.", report_id)
        storage.update_found_vision_analysis(report_id, "", vision_status="manual_required")
        return VisionResult(status="manual_required", reason="api_error")

    try:
        validated = parse_and_validate_vision_json(raw_text)
    except ValueError:
        logger.warning("Vision API returned invalid structured output for report %s.", report_id)
        storage.update_found_vision_analysis(report_id, "", vision_status="manual_required")
        return VisionResult(status="manual_required", reason="invalid_response")

    storage.update_found_vision_analysis(
        report_id,
        json.dumps(validated),
        item_type=validated["item_type"],
        colour=validated["colour"],
        brand=validated["brand"],
        distinctive_features=validated["distinctive_features"],
        vision_status="ok",
    )

    return VisionResult(
        status="ok",
        item_type=validated["item_type"],
        colour=validated["colour"],
        brand=validated["brand"],
        distinctive_features=validated["distinctive_features"],
        cached=False,
        reason="ok",
    )
