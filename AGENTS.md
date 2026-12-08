# Project Rules — Lost & Found Detective

## 1. Project goal
Build a hackathon-ready AI-powered Lost & Found web application for a solo developer with roughly four hours and no budget.

The application must let people report lost items and found items, analyse found-item photos, identify likely matches, verify a claimant using a private detail supplied by the finder, and show collection instructions after successful verification.

Implement four separate Python modules with clear responsibilities: Vision Agent, Matcher Agent, Verifier Agent, and Notifier Agent. They are coordinated by a simple Flask workflow/orchestrator. Do not introduce an autonomous-agent framework.

## 2. Source of truth for the landing-page design
The file `reference/landing-page-reference.html` is the visual and content reference for the landing page. Inspect the complete file before implementing the page.

Preserve its visual direction and main content structure:
- airy editorial layout, cream/off-white surfaces, dark text, cobalt-blue accent;
- Lora-style serif headings and clean sans-serif body text, with system fallbacks;
- large illustrated hero section and clear call to action;
- five-stage case-file workflow: Report, Analyse, Match, Verify, Recover;
- four AI-agent cards;
- technology-stack grid;
- simple footer.

Do not blindly copy bugs, placeholder links, hard-coded personal details, fake results, or third-party image hotlinks from the reference. Recreate illustrations with local CSS or inline SVG when possible. Do not use external image URLs unless the project owner confirms that the assets are permitted and stable. Keep the layout lightweight and responsive.

## 3. Required stack
- Python 3.11+
- Flask
- Jinja templates, plain HTML5 and CSS3
- Vanilla JavaScript only where needed
- Google Gemini through the supported `google-genai` Python SDK
- Firebase Firestore on the free Spark plan when configured
- SQLite as a local fallback so the demo still runs without Firebase credentials
- pytest
- python-dotenv

Keep dependencies minimal. Do not use React, Vue, Bootstrap, Tailwind build tooling, Node.js, LangChain, LangGraph, CrewAI, paid APIs, paid hosting, or paid services.

## 4. Implementation priorities
The working demo is more important than architectural complexity. Prioritise this complete happy path:
1. Submit a lost-item report.
2. Submit a found-item report with a JPG/PNG image.
3. Analyse the image once and persist the result.
4. Compare lost and found reports and show ranked candidate matches.
5. Ask a verification question derived from a finder-only private detail.
6. Check the claimant's answer.
7. Show collection instructions only after successful verification.

Use SQLite first for reliable local development. Add a Firestore adapter behind the same storage interface. When Firestore credentials and configuration are present, the Firestore adapter must perform real reads/writes; otherwise use SQLite and clearly label the active backend. Never claim Firestore is active when it is not.

## 5. Four-agent responsibilities

### Vision Agent
- Input: one uploaded image.
- Use Gemini to return validated structured fields: `item_type`, `colour`, `brand`, and `distinctive_features`.
- Persist the result and reuse it on later requests. Do not analyse the same item image again unless the image changes.
- On API failure, preserve the report and allow manual attributes. Never invent an AI result.

### Matcher Agent
- Use deterministic Python, not Gemini, to calculate scores.
- Compare item type, colour, description similarity, time closeness, and location closeness.
- Use fixed, documented weights totalling 100%: item type 25%, colour 15%, description 25%, time 15%, location 20%.
- Normalize each component to 0–1, produce a score from 0–100, and return a short reason.
- Use a documented time-decay function and Haversine distance when coordinates are available. If coordinates are missing, use normalized location-text similarity.
- A match score is similarity evidence, not proof of ownership.

### Verifier Agent
- Keep the finder's private detail server-side only.
- Generate a question that does not disclose or repeat the expected answer.
- Use Gemini for question generation and answer evaluation when configured.
- Validate Gemini output. On API failure, use a conservative normalized exact-answer fallback; do not use a permissive fuzzy threshold that may approve guesses.
- Limit verification attempts (default: three) and never return the private detail or expected answer in HTML, JSON, logs, or errors.
- Describe this as an ownership check, not guaranteed identity proof.

### Notifier Agent
- Generate and persist an in-app collection notification after verification succeeds.
- Include the collection location and instructions supplied by the finder.
- Do not show collection details before verification.
- Do not implement email or SMS in the MVP unless explicitly requested later.

## 6. Security rules
- Load secrets only from `.env`; commit `.env.example` with placeholders, never real credentials.
- `.gitignore` must exclude `.env`, virtual environments, `__pycache__`, `*.db`, uploads, service-account JSON files, and generated caches.
- Validate every input server-side and impose sensible field-length limits.
- Accept JPG/JPEG/PNG only and enforce a 2 MB upload limit. Verify actual file content, not only the supplied filename or MIME header.
- Generate random safe upload filenames. Never use a user-supplied filename as a path.
- Keep uploaded files outside publicly listable directories; serve only approved images safely.
- Use parameterized database operations.
- Keep finder-only private details out of public listings, match cards, ordinary API responses, logs, and error messages.
- Rely on Jinja autoescaping; do not mark user content as `safe`.
- Use a secure Flask secret key from environment configuration. Protect state-changing forms with CSRF protection or a small, reviewed equivalent.
- Return generic user-facing errors; log no secrets, API keys, or private answers.

## 7. Testing rules
- Use pytest and temporary SQLite databases.
- Mock Gemini calls so all tests run offline and consume no API quota.
- Add unit tests for input/file validation, matching-score components and total, verification success/failure/attempt limits, and private-detail non-disclosure.
- Add route tests and one end-to-end test for report lost → report found → match → verify → notify.
- Run the relevant tests after each task. Run the full suite before finalization.
- Never report tests as passing unless they were actually run. State clearly when a browser/manual check could not be performed.

## 8. Accessibility and UX rules
- Use semantic `header`, `nav`, `main`, `section`, `form`, and `footer` elements.
- Give every form control a visible associated label and useful validation text.
- Provide meaningful alt text for informative images; use empty alt text for decorative illustrations.
- Use `aria-live` for dynamic success/error/result messages where appropriate and `aria-describedby` for hints.
- Ensure keyboard navigation and visible focus styles.
- Target WCAG AA contrast (at least 4.5:1 for normal text).
- Support narrow mobile screens and `prefers-reduced-motion`.
- Content must remain visible if JavaScript is disabled or animation APIs are unavailable. JavaScript may enhance the page but must not be required to reveal core content.
- Use real navigation links for section jumps. Do not use `role="tablist"` or `role="tab"` unless implementing the full ARIA tab keyboard interaction model.

## 9. Landing-page accuracy rules
- Make every navigation link point to a real section or route.
- Make “Report lost” and “Report found” calls to action open the actual report forms once those routes exist.
- Do not leave `href="#demo"` pointing to the same CTA or leave dead `github.com` placeholders.
- Mark example scores and sample conversations as illustrative, not live results.
- Do not promise that AI will definitely find an item or prevent all false claims. Use accurate language such as “suggests possible matches” and “helps verify a claim.”
- Only list services that are actually integrated. Describe Firestore as optional/fallback until real Firestore operations are configured and verified.
- Remove unrelated hard-coded people, social handles, repository links, and old hackathon names from the reference.

## 10. Repository rules
- Public GitHub repository, one branch named `main`, total repository size under 10 MB.
- Do not commit `.env`, credentials, uploaded files, databases, datasets, binaries, or `node_modules`.
- Keep source files focused and reasonably small (about 150 lines where practical). Do not split code into needless tiny files just to meet a line count.
- Keep the project runnable locally with a documented command.

## 11. Antigravity working protocol
- Work on one numbered task at a time. Do not start later tasks automatically.
- Use Planning/Plan mode. Before editing, present a short implementation plan, files to be created/changed, test commands, and risks; wait for explicit approval.
- After approval, implement only the current task. Do not silently expand scope.
- After the task, report: files changed, what works, commands run, exact test results, and any unresolved issue.
- If a required credential or external service is unavailable, implement and test the documented fallback rather than pretending the integration works.
- Do not push to GitHub, create a public repository, or publish secrets without explicit user approval.
