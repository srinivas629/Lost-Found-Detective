import json
from types import SimpleNamespace

from app.agents.verifier_agent import (
    FALLBACK_QUESTION,
    evaluate_verification_answer,
    start_verification,
)
from app.models import FoundReport, LostReport, serialize_verification_public
from app.storage import SQLiteStorage


class _SequenceModels:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def generate_content(self, *, model, contents, config):
        self.calls += 1
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(text=item)


class _FakeClient:
    def __init__(self, models):
        self.models = models


def _setup_match(tmp_path, private_detail="SBI debit card"):
    storage = SQLiteStorage(str(tmp_path / "verifier.db"))
    storage.init_db()
    lost = storage.create_lost_report(LostReport(id=None, title="Black wallet", description="Lost wallet"))
    found = storage.create_found_report(
        FoundReport(
            id=None,
            title="Black leather wallet",
            description="Wallet near gate",
            private_detail=private_detail,
            collection_location="Security Desk, Gate 2",
            collection_instructions="Bring student ID",
        )
    )
    match = storage.create_or_update_match(lost.id, found.id, 88.0, "High similarity")
    return storage, match


def test_question_generation_valid_and_leak_rejection_fallback(tmp_path):
    storage, match = _setup_match(tmp_path, private_detail="SBI debit card")

    # 1. Attempt 1 leaks a token ("card"); attempt 2 is clean + hint check returns false -> retry succeeds
    ok_models = _SequenceModels(
        [
            json.dumps({"question": "Which bank issued the card in the front pocket?"}),
            json.dumps({"question": "What specific item is inside the front pocket?"}),
            json.dumps({"hints": False}),
        ]
    )
    session = start_verification(
        storage,
        match.id,
        api_key="test-key",
        client_factory=lambda _k: _FakeClient(ok_models),
    )
    assert session.question == "What specific item is inside the front pocket?"
    assert "sbi" not in session.question.lower()
    assert "debit" not in session.question.lower()
    assert ok_models.calls == 3

    # 2. Leaking question on both attempts -> falls back to generic safe question
    (tmp_path / "sub").mkdir(exist_ok=True)
    storage2, match2 = _setup_match(tmp_path / "sub", private_detail="Blue penguin sticker")

    leaky_models = _SequenceModels(
        [
            json.dumps({"question": "Does it have a blue penguin sticker on it?"}),
            json.dumps({"question": "Is there a penguin decal on the bottle?"}),
        ]
    )
    session2 = start_verification(
        storage2,
        match2.id,
        api_key="test-key",
        client_factory=lambda _k: _FakeClient(leaky_models),
    )
    assert session2.question == FALLBACK_QUESTION
    assert "penguin" not in session2.question.lower()


def test_answer_accepted_and_rejected_with_gemini_and_no_leakage(tmp_path):
    storage, match = _setup_match(tmp_path, private_detail="Golden retriever wallpaper")
    models = _SequenceModels(
        [
            json.dumps({"question": "What animal is shown on the lock screen?"}),
            json.dumps({"hints": False}),
            json.dumps({"match": False, "reason": "The answer does not match the recorded detail."}),
            json.dumps(
                {
                    "match": True,
                    # Even if Gemini tries to leak the secret detail in reason, verifier scrubs it
                    "reason": "Confirmed: matches golden retriever wallpaper.",
                }
            ),
        ]
    )
    def factory(_k):
        return _FakeClient(models)

    session = start_verification(storage, match.id, api_key="test-key", client_factory=factory)
    assert "retriever" not in session.question.lower()

    wrong = evaluate_verification_answer(
        storage, match.id, "A cat", api_key="test-key", client_factory=factory
    )
    assert wrong.passed is False
    assert wrong.status == "pending"
    assert wrong.attempts_used == 1
    assert wrong.attempts_remaining == 2
    assert "retriever" not in wrong.reason.lower()

    right = evaluate_verification_answer(
        storage, match.id, "A golden retriever dog", api_key="test-key", client_factory=factory
    )
    assert right.passed is True
    assert right.status == "passed"
    assert storage.get_match(match.id).status == "verified"
    assert "retriever" not in right.reason.lower()

    public_json = json.dumps(serialize_verification_public(storage.get_verification_by_match(match.id)))
    assert "retriever" not in public_json.lower()


def test_malformed_gemini_and_api_failure_use_conservative_exact_fallback(tmp_path):
    storage, match = _setup_match(tmp_path, private_detail="SBI debit card")
    start_verification(storage, match.id, api_key="")  # missing key -> generic fallback

    # Malformed JSON triggers conservative normalized exact fallback
    bad_models = _SequenceModels(["not valid json"])
    fuzzy_guess = evaluate_verification_answer(
        storage,
        match.id,
        "debit card",  # partial guess must NOT pass conservative exact fallback
        api_key="test-key",
        client_factory=lambda _k: _FakeClient(bad_models),
    )
    assert fuzzy_guess.passed is False
    assert fuzzy_guess.used_fallback is True

    # API exception triggers exact fallback; exact normalized answer passes
    err_models = _SequenceModels([RuntimeError("API down")])
    exact_match = evaluate_verification_answer(
        storage,
        match.id,
        "  sbi  debit card! ",
        api_key="test-key",
        client_factory=lambda _k: _FakeClient(err_models),
    )
    assert exact_match.passed is True
    assert exact_match.used_fallback is True
    assert exact_match.status == "passed"


def test_attempt_limit_locks_after_three_failures(tmp_path):
    storage, match = _setup_match(tmp_path, private_detail="Serial 9942")
    start_verification(storage, match.id, max_attempts=3, api_key="")

    for attempt_num in (1, 2, 3):
        res = evaluate_verification_answer(storage, match.id, f"wrong {attempt_num}", api_key="")
        assert res.passed is False
        assert res.attempts_used == attempt_num

    assert res.status == "locked"
    assert res.attempts_remaining == 0

    # 4th attempt (even with exact answer) must remain locked and not call Gemini
    called = False

    def _fail_if_called(_k):
        nonlocal called
        called = True
        return _FakeClient(_SequenceModels([]))

    blocked = evaluate_verification_answer(
        storage, match.id, "Serial 9942", api_key="test-key", client_factory=_fail_if_called
    )
    assert blocked.passed is False
    assert blocked.status == "locked"
    assert blocked.attempts_used == 3
    assert called is False
