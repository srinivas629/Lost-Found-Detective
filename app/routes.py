import os
import re
import threading
from typing import cast

from flask import (
    Flask,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)

from app.agents._gemini import get_gemini_config
from app.agents.matcher_agent import rank_matches_for_lost_report
from app.agents.notifier_agent import get_verified_notification, notify_verified_claim
from app.agents.verifier_agent import evaluate_verification_answer, start_verification
from app.agents.vision_agent import VisionResult, analyze_found_item_image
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

_REF_RE = re.compile(r"^LFD-(LOST|FOUND)-(\d+)$", re.IGNORECASE)


def _storage() -> StorageBackend:
    return cast(StorageBackend, current_app.extensions["storage"])


def _grant_session_claim(match_id: int, claim_token: str = "") -> None:
    verified = list(session.get("verified_matches", []))
    if match_id not in verified:
        verified.append(match_id)
        session["verified_matches"] = verified
    if claim_token:
        tokens = list(session.get("claim_tokens", []))
        if claim_token not in tokens:
            tokens.append(claim_token)
            session["claim_tokens"] = tokens


def _has_session_claim(match_id: int, claim_token: str = "") -> bool:
    if match_id in session.get("verified_matches", []):
        return True
    return bool(claim_token and claim_token in session.get("claim_tokens", []))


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
            return render_template("report_lost.html", errors=exc.errors, form_data=request.form), 400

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
        if lost.id is not None:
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
            return render_template("report_found.html", errors=errors, form_data=request.form), 400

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
        gem = get_gemini_config(current_app.config)

        if current_app.config.get("VISION_ASYNC", False) and found.id is not None:
            threading.Thread(
                target=analyze_found_item_image,
                args=(storage, found.id, image_path),
                kwargs={
                    "api_key": gem.api_key,
                    "model": gem.model,
                    "client_factory": gem.client_factory,
                },
                daemon=True,
            ).start()
            vision_result = VisionResult(status="pending", reason="queued")
        else:
            vision_result = analyze_found_item_image(
                storage,
                found.id,  # type: ignore[arg-type]
                image_path,
                api_key=gem.api_key,
                model=gem.model,
                client_factory=gem.client_factory,
            )

        updated_found = storage.get_found_report(found.id) if found.id is not None else found
        return render_template(
            "found_submitted.html",
            found=serialize_found_report_public(updated_found or found),
            vision=vision_result,
        )

    @app.get("/matches/<int:lost_id>")
    def view_matches(lost_id: int):
        storage = _storage()
        lost = storage.get_lost_report(lost_id)
        if lost is None:
            abort(404)

        all_found = storage.list_found_reports()
        found_by_id = {f.id: f for f in all_found if f.id is not None}
        existing_matches = storage.list_matches_for_lost_report(lost_id)
        matched_found_ids = {m.found_report_id for m in existing_matches}
        open_found_ids = {f.id for f in all_found if f.id is not None and not f.claimed and not f.claim_locked}

        if not existing_matches or (open_found_ids - matched_found_ids):
            matches = rank_matches_for_lost_report(storage, lost_id)
        else:
            matches = [m for m in existing_matches if m.found_report_id in open_found_ids or m.status == "verified"]

        candidates = []
        has_new_match = False
        for match in matches:
            found = found_by_id.get(match.found_report_id)
            if found is None or ((found.claimed or found.claim_locked) and match.status != "verified"):
                continue
            is_new = bool(lost.created_at and found.created_at and found.created_at > lost.created_at)
            has_new_match = has_new_match or is_new
            candidates.append(
                {
                    "match": serialize_match_public(match),
                    "found": serialize_found_report_public(found),
                    "is_new": is_new,
                }
            )

        return render_template(
            "matches.html",
            lost=serialize_lost_report_public(lost),
            candidates=candidates,
            has_new_match=has_new_match,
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

        existing_session = storage.get_verification_by_match(match_id)
        if match.status == "verified":
            if existing_session and _has_session_claim(match_id, existing_session.claim_token):
                notify_verified_claim(storage, match_id)
                return redirect(url_for("view_result", match_id=match_id))
            return render_template(
                "error.html",
                code=403,
                title="Item already claimed",
                message="This found item has already been claimed by a verified owner.",
                action_url=url_for("view_matches", lost_id=lost.id),
                action_label="Back to matches",
            ), 403

        gem = get_gemini_config(current_app.config)
        session_obj = start_verification(
            storage,
            match_id,
            max_attempts=current_app.config.get("VERIFICATION_MAX_ATTEMPTS", 3),
            api_key=gem.api_key,
            model=gem.model,
            client_factory=gem.client_factory,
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
                    api_key=gem.api_key,
                    model=gem.model,
                    client_factory=gem.client_factory,
                )
            except ValueError as exc:
                error_msg = str(exc)
                status_code = 400
            else:
                session_obj = storage.get_verification_by_match(match_id) or session_obj
                if eval_res.passed:
                    notify_verified_claim(storage, match_id)
                    _grant_session_claim(match_id, eval_res.claim_token)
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

        session_obj = storage.get_verification_by_match(match_id)
        notification = get_verified_notification(storage, match_id)
        if (
            notification is None
            or session_obj is None
            or not _has_session_claim(match_id, session_obj.claim_token)
        ):
            return (
                render_template(
                    "error.html",
                    code=403,
                    title="Verification required",
                    message="Only the verified claimant in this session can view collection instructions.",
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
            claim_token=session_obj.claim_token,
        )

    @app.get("/result/claim/<string:claim_token>")
    def view_result_by_token(claim_token: str):
        storage = _storage()
        session_obj = storage.get_verification_by_claim_token(claim_token)
        if session_obj is None or session_obj.status != "passed":
            abort(404)
        _grant_session_claim(session_obj.match_id, claim_token)
        return redirect(url_for("view_result", match_id=session_obj.match_id))

    @app.get("/case")
    def case_lookup():
        ref = request.args.get("ref", "").strip().upper()
        if not ref:
            return render_template("case_lookup.html", error_msg=None, ref_value="")
        m = _REF_RE.match(ref)
        if not m:
            return render_template(
                "case_lookup.html",
                error_msg="Enter a valid reference code such as LFD-LOST-0001 or LFD-FOUND-0001.",
                ref_value=ref,
            ), 400
        kind, raw_id = m.group(1).upper(), int(m.group(2))
        storage = _storage()
        if kind == "LOST":
            if storage.get_lost_report(raw_id) is None:
                return render_template("case_lookup.html", error_msg="Lost report not found.", ref_value=ref), 404
            return redirect(url_for("view_matches", lost_id=raw_id))
        found = storage.get_found_report(raw_id)
        if found is None:
            return render_template("case_lookup.html", error_msg="Found report not found.", ref_value=ref), 404
        return render_template(
            "found_submitted.html",
            found=serialize_found_report_public(found),
            vision=VisionResult(status=found.vision_status, reason=found.vision_status),
        )

    @app.get("/found-image/<int:found_id>")
    def found_image(found_id: int):
        storage = _storage()
        found = storage.get_found_report(found_id)
        if found is None or not found.image_filename:
            abort(404)
        upload_dir = os.path.abspath(current_app.config["UPLOAD_FOLDER"])
        return send_from_directory(upload_dir, found.image_filename, max_age=3600)
