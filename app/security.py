import hmac
import secrets
import threading
import time
from collections import defaultdict, deque

from flask import Flask, abort, request, session

CSRF_SESSION_KEY = "_csrf_token"
PROTECTED_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class RateLimiter:
    """Thread-safe sliding-window in-memory rate limiter keyed by client IP and bucket."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def allow(self, client_key: str, bucket: str, *, limit: int, window_seconds: int = 60) -> bool:
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (client_key, bucket)
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


def generate_csrf_token() -> str:
    """Return the session's CSRF token, creating one if absent."""
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return str(token)


def validate_csrf_token(submitted_token: str | None) -> bool:
    """Verify submitted CSRF token against the session token in constant time."""
    expected = session.get(CSRF_SESSION_KEY)
    if not expected or not submitted_token:
        return False
    return hmac.compare_digest(str(expected), str(submitted_token))


def _client_identifier() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded or request.remote_addr or "unknown"


def init_csrf(app: Flask) -> None:
    """Register CSRF protection, rate limiting, and security headers on the Flask app."""
    app.jinja_env.globals["csrf_token"] = generate_csrf_token
    limiter = RateLimiter()
    app.extensions["rate_limiter"] = limiter

    @app.before_request
    def _enforce_csrf_and_rate_limit() -> None:
        if request.method in PROTECTED_METHODS and app.config.get("RATE_LIMIT_ENABLED", True):
            path = request.path or ""
            if path.startswith("/verify"):
                limit = int(app.config.get("RATE_LIMIT_VERIFY_MAX", 10))
                if not limiter.allow(_client_identifier(), "verify", limit=limit):
                    abort(429, description="Too many verification attempts. Please wait a minute.")
            elif path.startswith("/report"):
                limit = int(app.config.get("RATE_LIMIT_REPORT_MAX", 20))
                if not limiter.allow(_client_identifier(), "report", limit=limit):
                    abort(429, description="Too many report submissions. Please wait a minute.")

        if not app.config.get("CSRF_ENABLED", True):
            return
        if request.method not in PROTECTED_METHODS:
            return
        submitted = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not validate_csrf_token(submitted):
            abort(403, description="Invalid or missing CSRF token.")

    @app.after_request
    def _set_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
            "img-src 'self' data:; object-src 'none'; base-uri 'self'; "
            "frame-ancestors 'none'; form-action 'self'",
        )
        if request.is_secure or app.config.get("SESSION_COOKIE_SECURE"):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response
