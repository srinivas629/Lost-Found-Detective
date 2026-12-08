from dataclasses import dataclass
import json
import logging
import os
import re
from typing import Callable

from google import genai
from google.genai import types

from app.models import VerificationSession
from app.storage.base import StorageBackend
from app.validation import FIELD_LIMITS, validate_text

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_MAX_ATTEMPTS = 3
PLACEHOLDER_API_KEYS = frozenset({"", "your-gemini-api-key-here"})

FALLBACK_QUESTION = (
    "Please describe the specific private detail, marking, or item inside or attached "
    "to this found item that only the owner would know."
)

_FILLER_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "at",
        "attached",
        "back",
        "contains",
        "for",
        "front",
        "has",
        "have",
        "in",
        "inside",
        "is",
        "item",
        "of",
        "on",
        "or",
        "pocket",
        "side",
        "the",
        "this",
        "that",
        "to",
        "was",
        "were",
        "with",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(slots=True)
class VerificationEvaluation:
    match_id: int
    passed: bool
    status: str  # "pending", "passed", "locked"
    attempts_used: int
    max_attempts: int
    attempts_remaining: int
    reason: str
    used_fallback: bool = False


def _normalize_exact(text: str) -> str:
    tokens = _TOKEN_RE.findall((text or "").lower())
    return " ".join(tokens)


def _strip_code_fences(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _contains_private_detail(candidate_text: str, private_detail: str) -> bool:
    """Return True if candidate_text repeats or reveals identifying parts of private_detail."""
    norm_candidate = _normalize_exact(candidate_text)
    norm_detail = _normalize_exact(private_detail)
    if not norm_candidate or not norm_detail:
        return False
    if norm_detail in norm_candidate:
        return True

    candidate_tokens = set(norm_candidate.split())
    detail_numbers = {tok for tok in norm_detail.split() if any(ch.isdigit() for ch in tok)}
    if detail_numbers & candidate_tokens:
        return True

    meaningful = [tok for tok in norm_detail.split() if tok not in _FILLER_WORDS and len(tok) >= 2]
    if not meaningful:
        return False

    overlap = [tok for tok in meaningful if tok in candidate_tokens]
    if len(meaningful) <= 2:
        return len(overlap) >= 1
    return len(overlap) >= 2 or any(len(tok) >= 4 for tok in overlap)


def _default_client_factory(api_key: str):
    return genai.Client(api_key=api_key)


def _generate_question_with_gemini(
    *,
    item_title: str,
    private_detail: str,
    api_key: str,
    model: str,
    client_factory: Callable[[str], object],
) -> str | None:
    prompt = (
        "Generate one concise ownership-check question for a claimant of a found item. "
        "Ask about the private detail below WITHOUT repeating, quoting, or hinting at any "
        "specific words, names, brands, colours, or numbers from the private detail. "
        'Return JSON only: {"question": "<question>"}\n'
        f"Item summary: {item_title}\n"
        f"Finder private detail (secret): {private_detail}"
    )

    try:
        client = client_factory(api_key)
        config = types.GenerateContentConfig(response_mime_type="application/json")
        for _attempt in range(2):
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=config,
            )
            raw_text = _strip_code_fences(getattr(response, "text", "") or "")
            payload = json.loads(raw_text)
            if not isinstance(payload, dict):
                continue
            question = payload.get("question")
            if not isinstance(question, str):
                continue
            cleaned = question.strip()
            if not cleaned or len(cleaned) > 240 or "\x00" in cleaned:
                continue
            if _contains_private_detail(cleaned, private_detail):
                continue
            return cleaned
    except Exception:
        logger.warning("Verifier question generation failed; using generic fallback.")
        return None
    return None


def start_verification(
    storage: StorageBackend,
    match_id: int,
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    api_key: str | None = None,
    model: str | None = None,
    client_factory: Callable[[str], object] | None = None,
) -> VerificationSession:
    """Create or return an ownership-check session without disclosing the private detail."""
    existing = storage.get_verification_by_match(match_id)
    if existing is not None:
        return existing

    match = storage.get_match(match_id)
    if match is None:
        raise ValueError(f"Match {match_id} not found.")
    found = storage.get_found_report(match.found_report_id)
    if found is None:
        raise ValueError(f"Found report {match.found_report_id} not found.")

    resolved_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
    resolved_model = (model or os.environ.get("GEMINI_MODEL", "")).strip() or DEFAULT_GEMINI_MODEL
    factory = client_factory or _default_client_factory

    question: str | None = None
    if resolved_key not in PLACEHOLDER_API_KEYS and found.private_detail:
        question = _generate_question_with_gemini(
            item_title=found.title,
            private_detail=found.private_detail,
            api_key=resolved_key,
            model=resolved_model,
            client_factory=factory,
        )

    final_question = question or FALLBACK_QUESTION
    return storage.create_or_get_verification(match_id, final_question, max_attempts=max_attempts)


def _evaluate_answer_exact_fallback(answer: str, private_detail: str) -> tuple[bool, str]:
    norm_ans = _normalize_exact(answer)
    norm_expected = _normalize_exact(private_detail)
    passed = bool(norm_ans and norm_expected and norm_ans == norm_expected)
    if passed:
        return True, "Ownership check passed (exact detail match; not proof of legal identity)."
    return False, "Answer did not match the finder's private detail."


def _evaluate_answer_with_gemini(
    *,
    question: str,
    answer: str,
    private_detail: str,
    api_key: str,
    model: str,
    client_factory: Callable[[str], object],
) -> tuple[bool, str] | None:
    prompt = (
        "Evaluate whether the claimant's answer matches the finder's secret private detail. "
        "Be conservative: approve only if the answer clearly identifies the private detail. "
        "Never repeat or reveal the secret detail in your reason. "
        'Return JSON only: {"match": true or false, "reason": "<short safe reason>"}\n'
        f"Question asked: {question}\n"
        f"Claimant answer: {answer}\n"
        f"Finder private detail (secret): {private_detail}"
    )

    try:
        client = client_factory(api_key)
        config = types.GenerateContentConfig(response_mime_type="application/json")
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=config,
        )
        raw_text = _strip_code_fences(getattr(response, "text", "") or "")
        payload = json.loads(raw_text)
        if not isinstance(payload, dict):
            return None
        decision = payload.get("match")
        reason = payload.get("reason")
        if not isinstance(decision, bool) or not isinstance(reason, str):
            return None
        cleaned_reason = reason.strip()
        if not cleaned_reason or len(cleaned_reason) > 200 or "\x00" in cleaned_reason:
            cleaned_reason = (
                "Ownership check passed (not proof of legal identity)."
                if decision
                else "Answer did not match the finder's private detail."
            )
        if _contains_private_detail(cleaned_reason, private_detail):
            cleaned_reason = (
                "Ownership check passed (not proof of legal identity)."
                if decision
                else "Answer did not match the finder's private detail."
            )
        return decision, cleaned_reason
    except Exception:
        logger.warning("Verifier answer evaluation failed for verification; using exact fallback.")
        return None


def evaluate_verification_answer(
    storage: StorageBackend,
    match_id: int,
    answer: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    client_factory: Callable[[str], object] | None = None,
) -> VerificationEvaluation:
    """Evaluate a claimant's ownership-check answer and persist attempt state."""
    cleaned_answer = validate_text(
        answer,
        "Verification answer",
        required=True,
        max_length=FIELD_LIMITS["answer"],
    )

    session = storage.get_verification_by_match(match_id)
    if session is None:
        raise ValueError(f"Verification session not found for match {match_id}.")

    if session.status == "passed":
        return VerificationEvaluation(
            match_id=match_id,
            passed=True,
            status="passed",
            attempts_used=session.attempts_used,
            max_attempts=session.max_attempts,
            attempts_remaining=max(0, session.max_attempts - session.attempts_used),
            reason="Ownership check already passed (not proof of legal identity).",
        )

    if session.status == "locked" or session.attempts_used >= session.max_attempts:
        return VerificationEvaluation(
            match_id=match_id,
            passed=False,
            status="locked",
            attempts_used=session.attempts_used,
            max_attempts=session.max_attempts,
            attempts_remaining=0,
            reason="Maximum verification attempts reached. Verification is locked.",
        )

    match = storage.get_match(match_id)
    if match is None:
        raise ValueError(f"Match {match_id} not found.")
    found = storage.get_found_report(match.found_report_id)
    if found is None:
        raise ValueError(f"Found report {match.found_report_id} not found.")

    resolved_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
    resolved_model = (model or os.environ.get("GEMINI_MODEL", "")).strip() or DEFAULT_GEMINI_MODEL
    factory = client_factory or _default_client_factory

    used_fallback = False
    gemini_result = None
    if resolved_key not in PLACEHOLDER_API_KEYS:
        gemini_result = _evaluate_answer_with_gemini(
            question=session.question,
            answer=cleaned_answer,
            private_detail=found.private_detail,
            api_key=resolved_key,
            model=resolved_model,
            client_factory=factory,
        )

    if gemini_result is not None:
        passed, reason = gemini_result
    else:
        used_fallback = True
        passed, reason = _evaluate_answer_exact_fallback(cleaned_answer, found.private_detail)

    updated = storage.record_verification_attempt(match_id, cleaned_answer, passed)
    remaining = max(0, updated.max_attempts - updated.attempts_used)
    if updated.status == "locked":
        reason = "Answer did not match. Maximum verification attempts reached."

    return VerificationEvaluation(
        match_id=match_id,
        passed=passed,
        status=updated.status,
        attempts_used=updated.attempts_used,
        max_attempts=updated.max_attempts,
        attempts_remaining=remaining,
        reason=reason,
        used_fallback=used_fallback,
    )

