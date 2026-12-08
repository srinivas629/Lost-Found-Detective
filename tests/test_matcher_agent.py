import pytest

from app.agents.matcher_agent import (
    WEIGHTS,
    evaluate_match,
    haversine_km,
    rank_matches_for_lost_report,
    score_colour,
    score_description,
    score_item_type,
    score_location,
    score_time,
)
from app.models import FoundReport, LostReport
from app.storage import SQLiteStorage


def test_weights_sum_to_one():
    assert sum(WEIGHTS.values()) == pytest.approx(1.0)


def test_item_type_and_colour_components_and_missing_values():
    assert score_item_type("Wallet", "wallet") == 1.0
    assert score_item_type("billfold", "Wallet") == 1.0
    assert score_item_type("leather wallet", "wallet") >= 0.7
    assert score_item_type("wallet", "umbrella") == 0.0
    assert score_item_type("", "wallet") == 0.0
    assert score_item_type("wallet", "") == 0.0

    assert score_colour("Cobalt Blue", "cobalt blue") == 1.0
    assert score_colour("Cobalt Blue", "Navy") >= 0.75
    assert score_colour("black", "yellow") == 0.0
    assert score_colour("", "black") == 0.0


def test_description_and_time_decay_boundaries():
    lost = LostReport(
        id=1,
        title="Black leather wallet",
        description="Lost near library gate with silver zipper",
        brand="Wildcraft",
        distinctive_features="Faded corner",
    )
    found_similar = FoundReport(
        id=2,
        title="Leather wallet",
        description="Found by library gate, silver zipper",
        brand="Wildcraft",
        distinctive_features="Faded corner",
    )
    found_different = FoundReport(
        id=3,
        title="Blue umbrella",
        description="Plastic handle near cafeteria",
    )

    assert score_description(lost, found_similar) > 0.7
    assert score_description(lost, found_different) < 0.25
    assert score_description(LostReport(id=4, title="", description=""), found_similar) == 0.0

    # Time decay boundaries (168h window)
    assert score_time("2026-12-08T10:00:00Z", "2026-12-08T10:00:00Z") == pytest.approx(1.0)
    assert score_time("2026-12-08T10:00:00Z", "2026-12-11T22:00:00Z") == pytest.approx(0.5)
    assert score_time("2026-12-01T10:00:00Z", "2026-12-08T10:00:00Z") == pytest.approx(0.0)
    assert score_time("2026-11-01T10:00:00Z", "2026-12-08T10:00:00Z") == 0.0
    assert score_time("", "2026-12-08T10:00:00Z") == 0.0
    assert score_time("not-a-timestamp", "2026-12-08T10:00:00Z") == 0.0


def test_location_haversine_and_text_fallback():
    # Exact same coordinates -> 1.0
    lost_geo = LostReport(id=1, title="Key", description="Key", latitude=12.9716, longitude=77.5946, location_text="Gate 2")
    found_same = FoundReport(id=2, title="Key", description="Key", latitude=12.9716, longitude=77.5946, location_text="Gate 2")
    assert score_location(lost_geo, found_same) == pytest.approx(1.0)

    # ~5 km away -> ~0.5
    found_5km = FoundReport(id=3, title="Key", description="Key", latitude=13.0165, longitude=77.5946, location_text="Far")
    dist_5 = haversine_km(12.9716, 77.5946, 13.0165, 77.5946)
    assert 4.8 <= dist_5 <= 5.2
    assert 0.45 <= score_location(lost_geo, found_5km) <= 0.55

    # > 10 km away -> 0.0
    found_far = FoundReport(id=4, title="Key", description="Key", latitude=13.2000, longitude=77.8000, location_text="Airport")
    assert score_location(lost_geo, found_far) == 0.0

    # Missing coordinates falls back to normalized location_text similarity
    lost_text = LostReport(id=5, title="Key", description="Key", location_text="Main Library Gate 2")
    found_text = FoundReport(id=6, title="Key", description="Key", location_text="Library Gate 2")
    assert score_location(lost_text, found_text) > 0.7
    assert score_location(LostReport(id=7, title="Key", description="Key", location_text=""), found_text) == 0.0


def test_evaluate_match_score_range_and_missing_fields_penalty():
    sparse_lost = LostReport(id=1, title="Item", description="Lost it")
    sparse_found = FoundReport(id=2, title="Item", description="Lost it")
    eval_sparse = evaluate_match(sparse_lost, sparse_found)

    # Missing item_type, colour, time, and location must all be 0.0 (not full points)
    assert eval_sparse.components["item_type"] == 0.0
    assert eval_sparse.components["colour"] == 0.0
    assert eval_sparse.components["time"] == 0.0
    assert eval_sparse.components["location"] == 0.0
    assert 0.0 <= eval_sparse.score <= 30.0
    assert "not proof of ownership" in eval_sparse.reason


def test_rank_matches_ordering_and_duplicate_prevention(tmp_path):
    storage = SQLiteStorage(str(tmp_path / "matcher.db"))
    storage.init_db()

    lost = storage.create_lost_report(
        LostReport(
            id=None,
            title="Black leather wallet",
            description="Lost near library gate",
            item_type="wallet",
            colour="black",
            location_text="Main Library Gate",
            lost_at="2026-12-08T10:00:00Z",
        )
    )
    low = storage.create_found_report(
        FoundReport(
            id=None,
            title="Yellow umbrella",
            description="Left at cafeteria",
            item_type="umbrella",
            colour="yellow",
            location_text="Cafeteria",
            found_at="2026-11-20T10:00:00Z",
        )
    )
    high = storage.create_found_report(
        FoundReport(
            id=None,
            title="Black wallet",
            description="Leather wallet found near library gate",
            item_type="wallet",
            colour="black",
            location_text="Main Library Gate",
            found_at="2026-12-08T11:00:00Z",
        )
    )

    ranked_1 = rank_matches_for_lost_report(storage, lost.id)
    assert len(ranked_1) == 2
    assert ranked_1[0].found_report_id == high.id
    assert ranked_1[1].found_report_id == low.id
    assert ranked_1[0].score > ranked_1[1].score

    # Re-running ranking updates existing records without creating duplicates
    ranked_2 = rank_matches_for_lost_report(storage, lost.id)
    assert len(ranked_2) == 2
    assert len(storage.list_matches_for_lost_report(lost.id)) == 2

