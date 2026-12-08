import os
from dotenv import load_dotenv
import click
from flask import Flask, render_template

from app.routes import register_routes
from app.security import init_csrf
from app.seed import seed_demo_data
from app.storage import create_storage_backend


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application."""
    load_dotenv()

    is_prod = os.environ.get("FLASK_ENV", "development").strip().lower() == "production"
    secret_key = (
        os.environ.get("FLASK_SECRET_KEY")
        or os.environ.get("SECRET_KEY")
        or "dev-insecure-key"
    )

    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=secret_key,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=is_prod,
        STORAGE_BACKEND=os.environ.get("STORAGE_BACKEND", "sqlite"),
        STORAGE_ALLOW_SQLITE_FALLBACK=os.environ.get("STORAGE_ALLOW_SQLITE_FALLBACK", "true"),
        DATABASE_PATH=os.environ.get("DATABASE_PATH", "lost_and_found.db"),
        FIRESTORE_PROJECT_ID=os.environ.get("FIRESTORE_PROJECT_ID", ""),
        GOOGLE_APPLICATION_CREDENTIALS=os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", ""),
        UPLOAD_FOLDER=os.environ.get("UPLOAD_FOLDER", "uploads"),
        MAX_CONTENT_LENGTH=int(os.environ.get("MAX_CONTENT_LENGTH", 2 * 1024 * 1024)),
        GEMINI_API_KEY=os.environ.get("GEMINI_API_KEY", ""),
        GEMINI_MODEL=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        VERIFICATION_MAX_ATTEMPTS=int(os.environ.get("VERIFICATION_MAX_ATTEMPTS", 3)),
        CSRF_ENABLED=True,
    )

    if test_config is not None:
        app.config.update(test_config)

    if is_prod and app.config["SECRET_KEY"] == "dev-insecure-key":
        app.logger.warning("Production environment started without a configured FLASK_SECRET_KEY/SECRET_KEY.")

    init_csrf(app)

    storage, backend_name = create_storage_backend(app.config)
    app.extensions["storage"] = storage
    app.extensions["storage_backend_name"] = backend_name
    app.logger.info("Active storage backend: %s", backend_name)

    register_routes(app)

    @app.errorhandler(400)
    def bad_request(_err):
        return render_template("error.html", code=400, title="Bad request", message="Please check your submission and try again."), 400

    @app.errorhandler(403)
    def forbidden(_err):
        return render_template("error.html", code=403, title="Action blocked", message="This request could not be authorized."), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("error.html", code=404, title="Not found", message="The requested record or page could not be found."), 404

    @app.errorhandler(413)
    def payload_too_large(_err):
        return render_template("error.html", code=413, title="File too large", message="Uploaded files must be 2 MB or smaller."), 413

    @app.errorhandler(500)
    def server_error(_err):
        return render_template("error.html", code=500, title="Server error", message="Something went wrong. Please try again."), 500

    @app.cli.command("seed")
    @click.option("--reset", is_flag=True, help="Clear existing SQLite tables before seeding.")
    def seed_command(reset: bool) -> None:
        """Seed illustrative demo reports."""
        result = seed_demo_data(app.extensions["storage"], reset=reset)
        click.echo(
            f"Seeded {result['lost_created']} lost and {result['found_created']} found "
            f"illustrative demo reports (backend={app.extensions['storage_backend_name']})."
        )

    return app

