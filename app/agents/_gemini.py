import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_TIMEOUT_MS = 15_000
PLACEHOLDER_API_KEYS = frozenset({"", "your-gemini-api-key-here"})


@dataclass(frozen=True, slots=True)
class GeminiConfig:
    api_key: str
    model: str
    client_factory: Callable[[str], Any] | None = None


def get_gemini_config(config: Mapping[str, Any]) -> GeminiConfig:
    """Build centralized GeminiConfig from Flask app config."""
    return GeminiConfig(
        api_key=str(config.get("GEMINI_API_KEY", "")).strip(),
        model=str(config.get("GEMINI_MODEL", "")).strip() or DEFAULT_GEMINI_MODEL,
        client_factory=config.get("GEMINI_CLIENT_FACTORY"),
    )


def resolve_gemini_settings(api_key: str | None, model: str | None) -> tuple[str, str]:
    """Resolve Gemini API key and model name from explicit args or environment."""
    resolved_key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
    resolved_model = (model or os.environ.get("GEMINI_MODEL", "")).strip() or DEFAULT_GEMINI_MODEL
    return resolved_key, resolved_model


def create_gemini_client(api_key: str, *, timeout_ms: int = DEFAULT_GEMINI_TIMEOUT_MS) -> genai.Client:
    """Create a google-genai Client configured with a bounded HTTP timeout."""
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=timeout_ms),
    )


def strip_code_fences(raw_text: str) -> str:
    """Strip optional markdown code fences from an LLM JSON response."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text
