import hashlib
import math
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO

from PIL import Image, UnidentifiedImageError
from werkzeug.datastructures import FileStorage

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB
ALLOWED_EXTENSIONS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}
FORMAT_TO_EXT = {"JPEG": "jpg", "PNG": "png"}

FIELD_LIMITS = {
    "title": 120,
    "description": 1500,
    "item_type": 60,
    "colour": 40,
    "brand": 60,
    "distinctive_features": 500,
    "location_text": 200,
    "reporter_name": 80,
    "finder_name": 80,
    "private_detail": 500,
    "collection_location": 200,
    "collection_instructions": 500,
    "answer": 300,
}


@dataclass(slots=True)
class SavedImage:
    filename: str
    image_hash: str
    image_format: str
    size_bytes: int


class ValidationError(ValueError):
    """Raised when one or more input fields fail validation."""

    def __init__(self, errors: dict[str, str]) -> None:
        self.errors = errors
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))


def validate_text(
    value: str | None,
    field_name: str,
    *,
    required: bool = True,
    max_length: int = 200,
    min_length: int = 1,
) -> str:
    """Validate and normalize a text input."""
    cleaned = (value or "").strip()
    if "\x00" in cleaned:
        raise ValueError(f"{field_name} contains invalid characters.")
    if not cleaned:
        if required:
            raise ValueError(f"{field_name} is required.")
        return ""
    if len(cleaned) < min_length:
        raise ValueError(f"{field_name} must be at least {min_length} characters.")
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} must be {max_length} characters or fewer.")
    return cleaned


def validate_report_type(value: str | None) -> str:
    """Validate report type as 'lost' or 'found'."""
    cleaned = (value or "").strip().lower()
    if cleaned not in ("lost", "found"):
        raise ValueError("Report type must be 'lost' or 'found'.")
    return cleaned


def validate_timestamp(
    value: str | None,
    field_name: str = "Timestamp",
    *,
    required: bool = False,
) -> str:
    """Validate an ISO-8601 date/time string and return normalized ISO format."""
    cleaned = (value or "").strip()
    if not cleaned:
        if required:
            raise ValueError(f"{field_name} is required.")
        return ""
    candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid date/time.") from exc
    return parsed.isoformat()


def validate_coordinates(
    lat_raw: str | float | None,
    lon_raw: str | float | None,
) -> tuple[float | None, float | None]:
    """Validate optional latitude and longitude pair."""
    lat_str = "" if lat_raw is None else str(lat_raw).strip()
    lon_str = "" if lon_raw is None else str(lon_raw).strip()
    if not lat_str and not lon_str:
        return None, None
    if not lat_str or not lon_str:
        raise ValueError("Both latitude and longitude must be provided together.")
    lat = _parse_finite_float(lat_str, -90.0, 90.0)
    lon = _parse_finite_float(lon_str, -180.0, 180.0)
    return lat, lon


def _parse_finite_float(raw: str, low: float, high: float) -> float:
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("Coordinates must be valid numbers.") from exc
    if not math.isfinite(value):
        raise ValueError("Coordinates must be finite numbers.")
    if not (low <= value <= high):
        raise ValueError("Coordinates are out of valid range.")
    return value


def validate_lost_report_form(form: Mapping[str, str]) -> dict:
    """Validate lost-item report submission fields."""
    errors: dict[str, str] = {}
    cleaned: dict = {}

    _collect_text(form, cleaned, errors, "title", "Title", required=True)
    _collect_text(form, cleaned, errors, "description", "Description", required=True)
    _collect_text(form, cleaned, errors, "item_type", "Item type", required=False)
    _collect_text(form, cleaned, errors, "colour", "Colour", required=False)
    _collect_text(form, cleaned, errors, "brand", "Brand", required=False)
    _collect_text(form, cleaned, errors, "distinctive_features", "Distinctive features", required=False)
    _collect_text(form, cleaned, errors, "location_text", "Location", required=True)
    _collect_text(form, cleaned, errors, "reporter_name", "Your name", required=False)

    try:
        cleaned["lost_at"] = validate_timestamp(form.get("lost_at"), "Time lost", required=False)
    except ValueError as exc:
        errors["lost_at"] = str(exc)

    try:
        lat, lon = validate_coordinates(form.get("latitude"), form.get("longitude"))
        cleaned["latitude"] = lat
        cleaned["longitude"] = lon
    except ValueError as exc:
        errors["coordinates"] = str(exc)

    if errors:
        raise ValidationError(errors)
    return cleaned


def validate_found_report_form(form: Mapping[str, str]) -> dict:
    """Validate found-item report submission fields."""
    errors: dict[str, str] = {}
    cleaned: dict = {}

    _collect_text(form, cleaned, errors, "title", "Title", required=True)
    _collect_text(form, cleaned, errors, "description", "Description", required=True)
    _collect_text(form, cleaned, errors, "item_type", "Item type", required=False)
    _collect_text(form, cleaned, errors, "colour", "Colour", required=False)
    _collect_text(form, cleaned, errors, "brand", "Brand", required=False)
    _collect_text(form, cleaned, errors, "distinctive_features", "Distinctive features", required=False)
    _collect_text(form, cleaned, errors, "location_text", "Location found", required=True)
    _collect_text(form, cleaned, errors, "finder_name", "Finder name", required=False)
    _collect_text(form, cleaned, errors, "private_detail", "Private verification detail", required=True)
    _collect_text(form, cleaned, errors, "collection_location", "Collection location", required=True)
    _collect_text(form, cleaned, errors, "collection_instructions", "Collection instructions", required=True)

    try:
        cleaned["found_at"] = validate_timestamp(form.get("found_at"), "Time found", required=False)
    except ValueError as exc:
        errors["found_at"] = str(exc)

    try:
        lat, lon = validate_coordinates(form.get("latitude"), form.get("longitude"))
        cleaned["latitude"] = lat
        cleaned["longitude"] = lon
    except ValueError as exc:
        errors["coordinates"] = str(exc)

    if errors:
        raise ValidationError(errors)
    return cleaned


def validate_and_save_image(
    file_storage: FileStorage | None,
    upload_folder: str,
    *,
    max_bytes: int = MAX_IMAGE_BYTES,
) -> SavedImage:
    """Validate an uploaded JPG/PNG image by inspecting bytes and save with a random name."""
    if file_storage is None or not file_storage.filename:
        raise ValueError("An image file (JPG or PNG) is required.")

    raw_name = os.path.basename(file_storage.filename.replace("\\", "/"))
    _, ext = os.path.splitext(raw_name.lower())
    expected_format = ALLOWED_EXTENSIONS.get(ext)
    if expected_format is None:
        raise ValueError("Only JPG, JPEG, and PNG images are allowed.")

    stream = file_storage.stream
    stream.seek(0)
    raw_bytes = stream.read(max_bytes + 1)
    if not raw_bytes:
        raise ValueError("Uploaded image file is empty.")
    if len(raw_bytes) > max_bytes:
        raise ValueError("Image file exceeds the 2 MB size limit.")

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(BytesIO(raw_bytes)) as img_check:
            detected_format = img_check.format or ""
            width, height = img_check.size
            img_check.load()
            if detected_format not in FORMAT_TO_EXT:
                raise ValueError("Only JPG and PNG image formats are supported.")
            if detected_format != expected_format:
                raise ValueError("File extension does not match the actual image content.")
            if width <= 0 or height <= 0:
                raise ValueError("Uploaded image has invalid dimensions.")
            clean_mode = "RGB" if detected_format == "JPEG" and img_check.mode not in ("RGB", "L") else img_check.mode
            converted = img_check.convert(clean_mode) if clean_mode != img_check.mode else img_check
            sanitized = Image.new(converted.mode, converted.size)
            data_fn = getattr(converted, "get_flattened_data", converted.getdata)
            sanitized.putdata(list(data_fn()))
            clean_buf = BytesIO()
            sanitized.save(clean_buf, format=detected_format)
            clean_bytes = clean_buf.getvalue()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Uploaded file is not a valid JPG or PNG image.") from exc

    safe_ext = FORMAT_TO_EXT[detected_format]
    safe_filename = f"{secrets.token_hex(16)}.{safe_ext}"
    image_hash = hashlib.sha256(raw_bytes).hexdigest()

    base_dir = os.path.abspath(upload_folder)
    os.makedirs(base_dir, exist_ok=True)
    target_path = os.path.abspath(os.path.join(base_dir, safe_filename))
    if not target_path.startswith(base_dir + os.sep):
        raise ValueError("Invalid upload destination.")

    with open(target_path, "wb") as fh:
        fh.write(clean_bytes)

    return SavedImage(
        filename=safe_filename,
        image_hash=image_hash,
        image_format=detected_format,
        size_bytes=len(clean_bytes),
    )


def _collect_text(
    form: Mapping[str, str],
    cleaned: dict,
    errors: dict[str, str],
    key: str,
    label: str,
    *,
    required: bool,
) -> None:
    try:
        cleaned[key] = validate_text(
            form.get(key),
            label,
            required=required,
            max_length=FIELD_LIMITS[key],
        )
    except ValueError as exc:
        errors[key] = str(exc)

