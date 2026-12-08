import os

from flask import (
    Flask,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)

from app.agents.matcher_agent import rank_matches_for_lost_report
from app.agents.notifier_agent import get_verified_notification, notify_verified_claim
from app.agents.verifier_agent import evaluate_verification_answer, start_verification
from app.agents.vision_agent import analyze_found_item_image
from app.models import (
    FoundReport,
    LostReport,
    serialize_found_report_public,
    serialize_lost_report_public,
    serialize_match_public,
    serialize_notification,
    serialize_verification_public,
)
from app.storage.base import StorageBackend
from app.validation import (
    ValidationError,
    validate_and_save_image,
    validate_found_report_form,
    validate_lost_report_form,
)


def _storage() -> StorageBackend:
    return current_app.extensions["storage"]


def register_routes(app: Flask) -> None:
    """Register all application routes on the Flask instance."""

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/health")
    @app.get("/healthz")
    def health():
        return jsonify({"status": "ok"}), 200

    @app.route("/report/lost", methods=["GET", "POST"])
    def report_lost():
        if request.method == "GET":
            return render_template("report_lost.html", errors={}, form_data={})

        try:
            cleaned = validate_lost_report_form(request.form)
        except ValidationError as exc:
            return (
                render_template(
                    "report_lost.html",
                    errors=exc.errors,
                    form_data=request.form,
                ),
                400,
            )

        storage = _storage()
        lost = storage.create_lost_report(
            LostReport(
                id=None,
                title=cleaned["title"],
                description=cleaned["description"],
                item_type=cleaned["item_type"],
                colour=cleaned["colour"],
                brand=cleaned["brand"],
                distinctive_features=cleaned["distinctive_features"],
                location_text=cleaned["location_text"],
                latitude=cleaned["latitude"],
                longitude=cleaned["longitude"],
                lost_at=cleaned["lost_at"],
                reporter_name=cleaned["reporter_name"],
            )
        )
        rank_matches_for_lost_report(storage, lost.id)
        return redirect(url_for("view_matches", lost_id=lost.id))

    @app.route("/report/found", methods=["GET", "POST"])
    def report_found():
        if request.method == "GET":
            return render_template("report_found.html", errors={}, form_data={})

        errors: dict[str, str] = {}
        cleaned: dict = {}
        try:
            cleaned = validate_found_report_form(request.form)
        except ValidationError as exc:
            errors.update(exc.errors)

        saved_image = None
        upload_folder = current_app.config["UPLOAD_FOLDER"]
        max_bytes = current_app.config["MAX_CONTENT_LENGTH"]

        if not errors:
            try:
                saved_image = validate_and_save_image(
                    request.files.get("photo"),
                    upload_folder,
                    max_bytes=max_bytes,
                )
            except ValueError as exc:
                errors["photo"] = str(exc)

        if errors or saved_image is None:
            return (
                render_template(
                    "report_found.html",
                    errors=errors,
                    form_data=request.form,
                ),
                400,
            )

        storage = _storage()
        found = storage.create_found_report(
            FoundReport(
                id=None,
                title=cleaned["title"],
                description=cleaned["description"],
                item_type=cleaned["item_type"],
                colour=cleaned["colour"],
                brand=cleaned["brand"],
                distinctive_features=cleaned["distinctive_features"],
                location_text=cleaned["location_text"],
                latitude=cleaned["latitude"],
                longitude=cleaned["longitude"],
                found_at=cleaned["found_at"],
                image_filename=saved_image.filename,
                image_hash=saved_image.image_hash,
                private_detail=cleaned["private_detail"],
                collection_location=cleaned["collection_location"],
                collection_instructions=cleaned["collection_instructions"],
                finder_name=cleaned["finder_name"],
            )
        )

        image_path = os.path.join(os.path.abspath(upload_folder), saved_image.filename)
        vision_result = analyze_found_item_image(
            storage,
            found.id,
            image_path,
            api_key=current_app.config.get("GEMINI_API_KEY", ""),
            model=current_app.config.get("GEMINI_MODEL", ""),
            client_factory=current_app.config.get("GEMINI_CLIENT_FACTORY"),
        )

        updated_found = storage.get_found_report(found.id) or found
        return render_template(
            "found_submitted.html",
            found=serialize_found_report_public(updated_found),
            vision=vision_result,
        )

    @app.get("/matches/<int:lost_id>")
    def view_matches(lost_id: int):
        storage = _storage()
        lost = storage.get_lost_report(lost_id)
        if lost is None:
            abort(404)

        found_by_id = {
            found.id: found
            for found in storage.list_found_reports()
            if found.id is not None
        }
        matches = rank_matches_for_lost_report(storage, lost_id)
        candidates = []
        for match in matches:
            found = found_by_id.get(match.found_report_id)
            if found is None:
                continue
            candidates.append(
                {
                    "match": serialize_match_public(match),
                    "found": serialize_found_report_public(found),
                }
            )

        return render_template(
            "matches.html",
            lost=serialize_lost_report_public(lost),
            candidates=candidates,
        )

    @app.route("/verify/<int:match_id>", methods=["GET", "POST"])
    def verify_match(match_id: int):
        storage = _storage()
        match = storage.get_match(match_id)
        if match is None:
            abort(404)

        lost = storage.get_lost_report(match.lost_report_id)
        found = storage.get_found_report(match.found_report_id)
        if lost is None or found is None:
            abort(404)

        if match.status == "verified":
            notify_verified_claim(storage, match_id)
            return redirect(url_for("view_result", match_id=match_id))

        session_obj = start_verification(
            storage,
            match_id,
            max_attempts=current_app.config.get("VERIFICATION_MAX_ATTEMPTS", 3),
            api_key=current_app.config.get("GEMINI_API_KEY", ""),
            model=current_app.config.get("GEMINI_MODEL", ""),
            client_factory=current_app.config.get("GEMINI_CLIENT_FACTORY"),
        )

        feedback = None
        error_msg = None
        status_code = 200

        if request.method == "POST":
            try:
                eval_res = evaluate_verification_answer(
                    storage,
                    match_id,
                    request.form.get("answer", ""),
                    api_key=current_app.config.get("GEMINI_API_KEY", ""),
                    model=current_app.config.get("GEMINI_MODEL", ""),
                    client_factory=current_app.config.get("GEMINI_CLIENT_FACTORY"),
                )
            except ValueError as exc:
                error_msg = str(exc)
                status_code = 400
            else:
                session_obj = storage.get_verification_by_match(match_id) or session_obj
                if eval_res.passed:
                    notify_verified_claim(storage, match_id)
                    return redirect(url_for("view_result", match_id=match_id))
                feedback = eval_res.reason

        return (
            render_template(
                "verify.html",
                match=serialize_match_public(match),
                lost=serialize_lost_report_public(lost),
                found=serialize_found_report_public(found),
                verification=serialize_verification_public(session_obj),
                feedback=feedback,
                error_msg=error_msg,
            ),
            status_code,
        )

    @app.get("/result/<int:match_id>")
    def view_result(match_id: int):
        storage = _storage()
        match = storage.get_match(match_id)
        if match is None:
            abort(404)

        lost = storage.get_lost_report(match.lost_report_id)
        found = storage.get_found_report(match.found_report_id)
        if lost is None or found is None:
            abort(404)

        notification = get_verified_notification(storage, match_id)
        if notification is None:
            return (
                render_template(
                    "error.html",
                    code=403,
                    title="Verification required",
                    message="Ownership verification must succeed before collection instructions can be viewed.",
                    action_url=url_for("verify_match", match_id=match_id),
                    action_label="Go to ownership check",
                ),
                403,
            )

        return render_template(
            "result.html",
            match=serialize_match_public(match),
            lost=serialize_lost_report_public(lost),
            found=serialize_found_report_public(found),
            notification=serialize_notification(notification),
        )

    @app.get("/found-image/<int:found_id>")
    def found_image(found_id: int):
        storage = _storage()
        found = storage.get_found_report(found_id)
        if found is None or not found.image_filename:
            abort(404)
        upload_dir = os.path.abspath(current_app.config["UPLOAD_FOLDER"])
        return send_from_directory(upload_dir, found.image_filename, max_age=3600)

