# Lost & Found Detective

AI-powered Lost & Found web application built with **Python**, **Flask**, **Google Gemini (`google-genai`)**, and **SQLite** (with an optional **Firebase Firestore** adapter on the free Spark plan).

## Judges' Quick Tour

1. **Live URL**: `https://lost-found-detective-827r.onrender.com/` (local: `http://127.0.0.1:5000/`).
2. **Try the Seeded Wallet Demo** (auto-seeded on empty startup):
   - Click **Try the wallet demo** on the home page (or visit `/case?ref=LFD-LOST-0001`).
   - Open the top match (**Found Black Leather Wallet [Illustrative Demo]**) and click **Verify ownership**.
   - Demo answer for the seeded wallet's private detail: **`SBI debit card`**.
   - Once verified, pickup instructions appear at `/result/<match_id>` along with a private return link (`/result/claim/<token>`), and the item is marked claimed so no second claimant can claim it.
3. **Architecture**:

```mermaid
flowchart LR
    U[User / Browser] --> R[Flask Orchestrator\napp/routes.py]
    R --> V[Vision Agent\ngemini-3.5-flash-lite]
    R --> M[Matcher Agent\nDeterministic 5-factor]
    R --> VF[Verifier Agent\nNon-leaking Q&A + exact fallback]
    R --> N[Notifier Agent\nGated collection notice]
    V --> S[(StorageBackend\nSQLite / Firestore)]
    M --> S
    VF --> S
    N --> S
```

## Overview & Features

Lost & Found Detective helps people report lost or found items, extract structured visual attributes from found-item photos, rank candidate matches deterministically, verify ownership using a finder-supplied private detail, and reveal pickup instructions only after verification succeeds.

- **Editorial Landing Page**: Warm cream/cobalt case-file walkthrough (`Report → Analyse → Match → Verify → Recover`), four agent cards, and local inline-SVG illustrations.
- **Lost & Found Intake**: Validated forms for lost reports (`/report/lost`) and found reports (`/report/found`) with 2 MB JPG/PNG photo uploads.
- **Four Focused Python Agents**:
  - **Vision Agent** (`app/agents/vision_agent.py`): Extracts `item_type`, `colour`, `brand`, and `distinctive_features` once per distinct image using Gemini and caches the result.
  - **Matcher Agent** (`app/agents/matcher_agent.py`): Deterministic weighted scoring across item type, colour, description, time, and location.
  - **Verifier Agent** (`app/agents/verifier_agent.py`): Generates a non-leaking ownership-check question from a finder-only private detail, evaluates claimant answers, and enforces a 3-attempt limit.
  - **Notifier Agent** (`app/agents/notifier_agent.py`): Creates and persists an in-app collection notice only after verification succeeds.

## Local Setup

1. **Install dependencies** (Python 3.11+):
   ```bash
   pip install -r requirements.txt
   ```
2. **Configure environment variables**:
   Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
   Key settings in `.env`:
   - `FLASK_SECRET_KEY`: Random secret key for Flask sessions and CSRF protection.
   - `GEMINI_API_KEY` / `GEMINI_MODEL`: Optional Google Gemini API key and model (default `gemini-3.5-flash-lite`). Without a key, Vision falls back to manual attributes and Verifier uses a conservative exact-match fallback.
   - `STORAGE_BACKEND`: `sqlite` (default), `firestore`, or `auto`.
   - `STORAGE_ALLOW_SQLITE_FALLBACK`: `true` (default) to fall back to SQLite if Firestore is unconfigured or fails to initialize; `false` to fail fast.
   - `DATABASE_PATH`: Path to SQLite file (default `lost_and_found.db`).
   - `UPLOAD_FOLDER`: Private directory for uploaded images (default `uploads`).
   - `VERIFICATION_MAX_ATTEMPTS`: Maximum ownership-check attempts per match (default `3`).
3. **Seed illustrative demo data (optional)**:
   ```bash
   python -m app.seed --reset
   ```
   *(Or `flask --app run seed --reset`.)*
   This creates 6 clearly labelled `[Illustrative Demo]` text-based reports (3 lost, 3 found) including a matching wallet pair. To test photo analysis in a live demo, upload a JPG or PNG image manually at `/report/found`.
4. **Run the development server**:
   ```bash
   python run.py
   ```
   Open `http://127.0.0.1:5000/`. Startup logs print the active storage backend (`Active storage backend: sqlite` or `firestore`).
5. **Run the test suite & quality checks**:
   ```bash
   python -m pytest --cov=app --cov-fail-under=90 -v
   ruff check app tests
   mypy app
   bandit -r app -ll
   ```

## Architecture & Folder Tree

The application uses a simple Flask orchestrator (`app/routes.py`) coordinating four single-purpose Python agent modules behind a `StorageBackend` interface (`app/storage/base.py`), with no autonomous-agent framework.

```text
.
├── app/
│   ├── __init__.py              # Flask app factory, config, CLI seed command, error handlers
│   ├── models.py                # Dataclasses and public-safe serializers
│   ├── routes.py                # Flask routes and workflow orchestration
│   ├── security.py              # Session-backed CSRF protection
│   ├── seed.py                  # Illustrative demo seed/reset script
│   ├── validation.py            # Input, coordinate, timestamp, and Pillow image validation
│   ├── agents/
│   │   ├── vision_agent.py      # Gemini image analysis + SHA-256 caching + manual fallback
│   │   ├── matcher_agent.py     # Deterministic 5-component similarity scoring
│   │   ├── verifier_agent.py    # Non-leaking question generation & answer evaluation
│   │   └── notifier_agent.py    # Verification-gated in-app collection notices
│   ├── storage/
│   │   ├── base.py              # StorageBackend abstract interface
│   │   ├── sqlite_repo.py       # Parameterized SQLite repository with transactions
│   │   └── firestore_repo.py    # Optional Firebase Firestore adapter
│   ├── static/
│   │   ├── css/landing.css      # Editorial landing page styles
│   │   ├── css/workflow.css     # Workflow form & match card styles
│   │   └── js/landing.js        # Progressive-enhancement animations
│   └── templates/               # Jinja2 HTML5 templates (autoescaped)
├── reference/                   # Supplied landing-page HTML reference (unchanged)
├── tests/                       # Offline pytest suite (temporary SQLite + mocked Gemini/Firestore)
├── uploads/                     # Private upload directory (git-ignored)
├── .env.example
├── requirements.txt
└── run.py
```

## Matching Formula

`app/agents/matcher_agent.py` computes a deterministic `0–100%` similarity estimate:

`score = 100 * (0.25 * item_type + 0.15 * colour + 0.25 * description + 0.15 * time + 0.20 * location)`

- **Item Type (25%) & Colour (15%)**: Normalized exact and category/colour-family matching.
- **Description (25%)**: Standard-library token Jaccard + `difflib.SequenceMatcher` blend across title, description, brand, and distinctive features.
- **Time Closeness (15%)**: Linear decay over a `168`-hour (7-day) window (`max(0, 1 - delta_hours / 168)`).
- **Location Closeness (20%)**: Haversine great-circle distance decay over `10 km` when both reports provide coordinates; normalized location-text similarity when coordinates are absent.
- Missing fields explicitly score `0.0`. Match scores are similarity evidence, not proof of ownership.

## Gemini Usage & Fallbacks

- **Vision Agent**: Calls `google-genai` once per unique image (`image_hash`), validates JSON keys (`item_type`, `colour`, `brand`, `distinctive_features`) and field lengths, and persists the result. If the API key is missing or Gemini fails, the report is preserved in a `manual_required` state.
- **Verifier Agent**: Calls `google-genai` to generate a question without repeating `private_detail` (retrying once or falling back to a generic question if leakage is detected) and evaluates answers conservatively. On API failure or malformed JSON, it falls back to normalized exact comparison—never permissive fuzzy matching.

## Firestore Setup & Fallback Behaviour

- **Default**: SQLite (`STORAGE_BACKEND=sqlite`) works out of the box with zero external credentials.
- **Optional Firestore (Spark / free plan)**:
  1. Create a Firebase project on the Spark plan and enable **Cloud Firestore**.
  2. Download a service-account private key JSON file locally (never commit it; `*.json` is excluded in `.gitignore`).
  3. Set `STORAGE_BACKEND=firestore`, `STORAGE_ALLOW_SQLITE_FALLBACK=false`, `FIRESTORE_PROJECT_ID`, and `GOOGLE_APPLICATION_CREDENTIALS` in `.env`.
  4. Start `python run.py` and verify `Active storage backend: firestore` in startup logs, then test submitting a report and checking the Firestore collections in Firebase Console.
- If `STORAGE_ALLOW_SQLITE_FALLBACK=true` and Firestore is unconfigured or fails to initialize, the app logs a warning and falls back to SQLite.

## Security & Accessibility Notes

- **Security**: Session-backed CSRF tokens on all state-changing forms; Pillow byte-level verification for JPG/JPEG/PNG uploads (2 MB max); random `secrets.token_hex` filenames stored outside public static directories; parameterized SQL queries; Jinja autoescaping; and strict exclusion of `private_detail`, `collection_location`, and `collection_instructions` from public listings and unverified routes.
- **Accessibility**: Semantic landmarks (`header`, `nav`, `main`, `section`, `footer`), skip link, associated `<label>`s, `aria-describedby` hints/errors, `aria-live` status regions, visible `:focus-visible` outlines, `prefers-reduced-motion` support, and full readability without JavaScript.

## Limitations

- Similarity scores are heuristic estimates and cannot guarantee item recovery.
- Ownership checks reduce false claims using a finder-supplied detail but are not proof of legal identity.
- Notifications are in-app only (no email/SMS in this MVP).
- Live Firestore connectivity has not been verified against a remote Firebase project in this environment; automated tests use temporary SQLite databases and mocked Firestore/Gemini clients.

## Evaluation Criteria Alignment

1. **Problem & Clarity**: Clear two-sided workflow (lost vs. found) with illustrative examples and honest capability framing.
2. **Four-Agent Architecture**: Distinct `vision_agent`, `matcher_agent`, `verifier_agent`, and `notifier_agent` modules coordinated by Flask.
3. **Matching Quality**: Documented, deterministic 5-factor formula with Haversine distance and 168-hour time decay.
4. **Verification & Privacy**: Server-side-only `private_detail`, leakage checks, 3-attempt limit, and `403` gating before verification.
5. **Security & Validation**: CSRF protection, Pillow byte inspection, random filenames, parameterized SQL, and no committed secrets.
6. **Reliability & Fallbacks**: Cached vision analysis, manual/exact-match Gemini fallbacks, and SQLite fallback when Firestore is unavailable.
7. **Accessibility & Editorial UX**: Semantic HTML5, keyboard focus, mobile responsiveness, no-JS support, and reduced-motion compliance.
