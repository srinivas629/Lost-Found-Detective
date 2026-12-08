import hmac
import secrets
from flask import Flask, abort, request, session

CSRF_SESSION_KEY = "_csrf_token"
PROTECTED_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def generate_csrf_token() -> str:
    """Return the session's CSRF token, creating one if absent."""
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def validate_csrf_token(submitted_token: str | None) -> bool:
    """Verify submitted CSRF token against the session token in constant time."""
    expected = session.get(CSRF_SESSION_KEY)
    if not expected or not submitted_token:
        return False
    return hmac.compare_digest(str(expected), str(submitted_token))


def init_csrf(app: Flask) -> None:
    """Register session-backed CSRF protection and Jinja helper on the Flask app."""
    app.jinja_env.globals["csrf_token"] = generate_csrf_token

    @app.before_request
    def _enforce_csrf():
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
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
        )
        return response

