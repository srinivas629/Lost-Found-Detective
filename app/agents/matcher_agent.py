"""Deterministic Matcher Agent for Lost & Found Detective.

Formula (total = 100%):
    score = 100 * (
        0.25 * item_type_score
      + 0.15 * colour_score
      + 0.25 * description_score
      + 0.15 * time_score
      + 0.20 * location_score
    )

Each component is normalized to [0.0, 1.0], and missing fields explicitly
score 0.0 rather than receiving default points. Similarity scores represent
matching evidence, not proof of ownership.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
import math
import re

from app.models import FoundReport, LostReport, MatchRecord
from app.storage.base import StorageBackend

WEIGHTS = {
    "item_type": 0.25,
    "colour": 0.15,
    "description": 0.25,
    "time": 0.15,
    "location": 0.20,
}

TIME_WINDOW_HOURS = 168.0  # 7 days -> linear decay reaches 0.0 at >= 168 hours
MAX_DISTANCE_KM = 10.0  # Haversine decay reaches 0.0 at >= 10 km
EARTH_RADIUS_KM = 6371.0

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset({"a", "an", "and", "at", "by", "for", "in", "near", "of", "on", "the", "to", "with"})

_ITEM_CATEGORY_MAP = {
    "billfold": "wallet",
    "purse": "wallet",
    "wallet": "wallet",
    "cardholder": "wallet",
    "cellphone": "phone",
    "mobile": "phone",
    "smartphone": "phone",
    "iphone": "phone",
    "phone": "phone",
    "key": "key",
    "keys": "key",
    "house key": "key",
    "car key": "key",
    "keychain": "key",
    "backpack": "bag",
    "handbag": "bag",
    "rucksack": "bag",
    "tote": "bag",
    "bag": "bag",
    "eyeglasses": "glasses",
    "sunglasses": "glasses",
    "spectacles": "glasses",
    "glasses": "glasses",
    "earbuds": "headphones",
    "airpods": "headphones",
    "earphones": "headphones",
    "headphones": "headphones",
    "smartwatch": "watch",
    "wristwatch": "watch",
    "watch": "watch",
    "notebook": "laptop",
    "macbook": "laptop",
    "laptop": "laptop",
    "flask": "bottle",
    "water bottle": "bottle",
    "bottle": "bottle",
    "id card": "card",
    "debit card": "card",
    "credit card": "card",
    "card": "card",
    "umbrella": "umbrella",
}

_COLOUR_FAMILY_MAP = {
    "black": "black",
    "charcoal": "black",
    "jet": "black",
    "blue": "blue",
    "cobalt": "blue",
    "cobalt blue": "blue",
    "navy": "blue",
    "navy blue": "blue",
    "sky blue": "blue",
    "royal blue": "blue",
    "red": "red",
    "crimson": "red",
    "maroon": "red",
    "burgundy": "red",
    "green": "green",
    "olive": "green",
    "emerald": "green",
    "mint": "green",
    "yellow": "yellow",
    "gold": "yellow",
    "golden": "yellow",
    "mustard": "yellow",
    "grey": "grey",
    "gray": "grey",
    "silver": "grey",
    "white": "white",
    "ivory": "white",
    "cream": "white",
    "brown": "brown",
    "tan": "brown",
    "beige": "brown",
    "khaki": "brown",
    "pink": "pink",
    "purple": "purple",
    "violet": "purple",
    "lavender": "purple",
    "orange": "orange",
}


@dataclass(slots=True)
class MatchEvaluation:
    lost_report_id: int | None
    found_report_id: int | None
    score: float
    components: dict[str, float]
    reason: str


def _normalize_text(value: str) -> str:
    tokens = _TOKEN_RE.findall((value or "").lower())
    return " ".join(tokens)


def _content_tokens(value: str) -> set[str]:
    tokens = set(_TOKEN_RE.findall((value or "").lower()))
    filtered = tokens - _STOPWORDS
    return filtered or tokens


def _text_similarity(a: str, b: str) -> float:
    norm_a = _normalize_text(a)
    norm_b = _normalize_text(b)
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0
    tokens_a = _content_tokens(norm_a)
    tokens_b = _content_tokens(norm_b)
    union = tokens_a | tokens_b
    jaccard = len(tokens_a & tokens_b) / len(union) if union else 0.0
    seq_ratio = SequenceMatcher(None, norm_a, norm_b).ratio()
    return max(0.0, min(1.0, 0.6 * jaccard + 0.4 * seq_ratio))


def _lookup_mapped_category(
    norm_value: str,
    tokens: set[str],
    mapping: dict[str, str],
) -> str | None:
    cat = mapping.get(norm_value)
    if cat:
        return cat
    for tok in tokens:
        cat = mapping.get(tok)
        if cat:
            return cat
    return None


def score_item_type(lost_type: str, found_type: str) -> float:
    """Compare item types using normalized exact and category matching."""
    norm_a = _normalize_text(lost_type)
    norm_b = _normalize_text(found_type)
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0

    cat_a = _ITEM_CATEGORY_MAP.get(norm_a)
    cat_b = _ITEM_CATEGORY_MAP.get(norm_b)
    if cat_a and cat_b and cat_a == cat_b:
        return 1.0

    tokens_a = _content_tokens(norm_a)
    tokens_b = _content_tokens(norm_b)
    cat_a = _lookup_mapped_category(norm_a, tokens_a, _ITEM_CATEGORY_MAP)
    cat_b = _lookup_mapped_category(norm_b, tokens_b, _ITEM_CATEGORY_MAP)
    if cat_a and cat_b and cat_a == cat_b:
        return 0.85

    if tokens_a & tokens_b:
        return 0.7
    return 0.0


def score_colour(lost_colour: str, found_colour: str) -> float:
    """Compare colours using normalized exact and colour-family matching."""
    norm_a = _normalize_text(lost_colour)
    norm_b = _normalize_text(found_colour)
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0

    fam_a = _COLOUR_FAMILY_MAP.get(norm_a)
    fam_b = _COLOUR_FAMILY_MAP.get(norm_b)
    if fam_a and fam_b and fam_a == fam_b:
        return 0.85

    tokens_a = _content_tokens(norm_a)
    tokens_b = _content_tokens(norm_b)
    fam_a = _lookup_mapped_category(norm_a, tokens_a, _COLOUR_FAMILY_MAP)
    fam_b = _lookup_mapped_category(norm_b, tokens_b, _COLOUR_FAMILY_MAP)
    if fam_a and fam_b and fam_a == fam_b:
        return 0.75

    if tokens_a & tokens_b:
        return 0.6
    return 0.0


def score_description(lost: LostReport, found: FoundReport) -> float:
    """Compare title, description, brand, and distinctive features."""
    lost_text = " ".join(
        p for p in (lost.title, lost.description, lost.brand, lost.distinctive_features) if p
    )
    found_text = " ".join(
        p for p in (found.title, found.description, found.brand, found.distinctive_features) if p
    )
    return _text_similarity(lost_text, found_text)


def _parse_iso_utc(raw: str) -> datetime | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def score_time(lost_at: str, found_at: str, *, window_hours: float = TIME_WINDOW_HOURS) -> float:
    """Linear time-decay score reaching 0.0 after window_hours (default 168h / 7 days)."""
    dt_lost = _parse_iso_utc(lost_at)
    dt_found = _parse_iso_utc(found_at)
    if dt_lost is None or dt_found is None or window_hours <= 0:
        return 0.0
    delta_hours = abs((dt_found - dt_lost).total_seconds()) / 3600.0
    return max(0.0, min(1.0, 1.0 - (delta_hours / window_hours)))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS84 points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def score_location(lost: LostReport, found: FoundReport, *, max_km: float = MAX_DISTANCE_KM) -> float:
    """Use Haversine distance when coordinates exist; otherwise compare normalized location text."""
    if (
        lost.latitude is not None
        and lost.longitude is not None
        and found.latitude is not None
        and found.longitude is not None
        and max_km > 0
    ):
        dist = haversine_km(lost.latitude, lost.longitude, found.latitude, found.longitude)
        return max(0.0, min(1.0, 1.0 - (dist / max_km)))
    return _text_similarity(lost.location_text, found.location_text)


def _build_reason(total_score: float, components: dict[str, float]) -> str:
    labels = {
        "item_type": "item type",
        "colour": "colour",
        "description": "description",
        "time": "time window",
        "location": "location",
    }
    strong = [labels[k] for k, v in components.items() if v >= 0.6]
    if strong:
        signals = ", ".join(strong)
        return f"Similarity estimate {total_score:.1f}% based on matching {signals} (not proof of ownership)."
    return f"Similarity estimate {total_score:.1f}% with limited matching signals (not proof of ownership)."


def evaluate_match(lost: LostReport, found: FoundReport) -> MatchEvaluation:
    """Deterministically evaluate similarity between one lost report and one found report."""
    components = {
        "item_type": round(score_item_type(lost.item_type, found.item_type), 4),
        "colour": round(score_colour(lost.colour, found.colour), 4),
        "description": round(score_description(lost, found), 4),
        "time": round(score_time(lost.lost_at, found.found_at), 4),
        "location": round(score_location(lost, found), 4),
    }

    weighted = sum(WEIGHTS[key] * components[key] for key in WEIGHTS)
    total_score = round(max(0.0, min(100.0, weighted * 100.0)), 2)
    reason = _build_reason(total_score, components)

    return MatchEvaluation(
        lost_report_id=lost.id,
        found_report_id=found.id,
        score=total_score,
        components=components,
        reason=reason,
    )


def rank_matches_for_lost_report(
    storage: StorageBackend,
    lost_report_id: int,
    *,
    min_score: float = 0.0,
) -> list[MatchRecord]:
    """Compare a lost report against all found reports, persist ranked matches, and return sorted list."""
    lost = storage.get_lost_report(lost_report_id)
    if lost is None:
        raise ValueError(f"Lost report {lost_report_id} not found.")

    seen_found_ids: set[int] = set()
    persisted: list[MatchRecord] = []

    for found in storage.list_found_reports():
        if found.id is None or found.id in seen_found_ids:
            continue
        seen_found_ids.add(found.id)

        evaluation = evaluate_match(lost, found)
        if evaluation.score < min_score:
            continue

        record = storage.create_or_update_match(
            lost_report_id=lost_report_id,
            found_report_id=found.id,
            score=evaluation.score,
            reason=evaluation.reason,
        )
        persisted.append(record)

    persisted.sort(key=lambda m: (-m.score, m.found_report_id))
    return persisted

