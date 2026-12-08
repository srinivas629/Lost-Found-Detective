import argparse

from app.agents.matcher_agent import rank_matches_for_lost_report
from app.models import FoundReport, LostReport
from app.storage.base import StorageBackend
from app.storage.sqlite_repo import SQLiteStorage


def reset_sqlite_tables(storage: SQLiteStorage) -> None:
    """Clear all demo tables in SQLite while preserving schema."""
    with storage._transaction() as conn:
        conn.execute("DELETE FROM notifications")
        conn.execute("DELETE FROM verifications")
        conn.execute("DELETE FROM matches")
        conn.execute("DELETE FROM found_reports")
        conn.execute("DELETE FROM lost_reports")


def seed_demo_data(storage: StorageBackend, *, reset: bool = False) -> dict[str, int]:
    """Seed six clearly labelled illustrative text-based reports (3 lost, 3 found)."""
    if reset and isinstance(storage, SQLiteStorage):
        reset_sqlite_tables(storage)

    lost_items = [
        LostReport(
            id=None,
            title="Black Leather Wallet [Illustrative Demo]",
            description="Folded black leather wallet with silver zipper lost near the main library entrance.",
            item_type="wallet",
            colour="black",
            brand="Wildcraft",
            distinctive_features="Faded corner stitching",
            location_text="Main Library Gate 2",
            lost_at="2026-12-08T09:30:00+00:00",
            reporter_name="Demo Claimant",
        ),
        LostReport(
            id=None,
            title="Cobalt Blue House Key [Illustrative Demo]",
            description="Single cobalt blue house key with a rounded bow and four teeth.",
            item_type="key",
            colour="cobalt blue",
            brand="Unknown",
            distinctive_features="Small brass ring attached",
            location_text="Science Block Courtyard",
            lost_at="2026-12-08T11:00:00+00:00",
            reporter_name="Demo User 2",
        ),
        LostReport(
            id=None,
            title="Silver Water Bottle [Illustrative Demo]",
            description="Insulated stainless steel water bottle left after morning seminar.",
            item_type="bottle",
            colour="silver",
            brand="Milton",
            distinctive_features="Dent near the base",
            location_text="Lecture Hall B",
            lost_at="2026-12-07T16:00:00+00:00",
            reporter_name="Demo User 3",
        ),
    ]

    found_items = [
        FoundReport(
            id=None,
            title="Found Black Leather Wallet [Illustrative Demo]",
            description="Black leather wallet with silver zipper picked up near library gate.",
            item_type="wallet",
            colour="black",
            brand="Wildcraft",
            distinctive_features="Faded corner stitching",
            location_text="Main Library Gate 2",
            found_at="2026-12-08T10:15:00+00:00",
            private_detail="SBI debit card",
            collection_location="Security Desk, Gate 2",
            collection_instructions="Bring a valid photo ID and ask for the duty officer.",
            finder_name="Demo Finder",
        ),
        FoundReport(
            id=None,
            title="Found Blue Key [Illustrative Demo]",
            description="Blue house key found on a bench outside the science building.",
            item_type="key",
            colour="blue",
            brand="Unknown",
            distinctive_features="Brass split ring",
            location_text="Science Block Courtyard",
            found_at="2026-12-08T11:45:00+00:00",
            private_detail="Tag number 14B",
            collection_location="Admin Reception",
            collection_instructions="Visit Admin Reception between 9 AM and 5 PM.",
            finder_name="Demo Finder 2",
        ),
        FoundReport(
            id=None,
            title="Found Yellow Umbrella [Illustrative Demo]",
            description="Compact yellow folding umbrella left near the cafeteria counter.",
            item_type="umbrella",
            colour="yellow",
            brand="Unknown",
            distinctive_features="Curved wooden handle",
            location_text="Student Cafeteria",
            found_at="2026-12-06T14:00:00+00:00",
            private_detail="Initials AK on handle",
            collection_location="Cafeteria Counter",
            collection_instructions="Ask the cafeteria supervisor.",
            finder_name="Demo Finder 3",
        ),
    ]

    created_lost = [storage.create_lost_report(item) for item in lost_items]
    created_found = [storage.create_found_report(item) for item in found_items]

    for lost in created_lost:
        if lost.id is not None:
            rank_matches_for_lost_report(storage, lost.id)

    return {"lost_created": len(created_lost), "found_created": len(created_found)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed illustrative demo reports into Lost & Found Detective.")
    parser.add_argument("--reset", action="store_true", help="Clear existing SQLite tables before seeding.")
    args = parser.parse_args()

    from app import create_app

    app = create_app()
    storage = app.extensions["storage"]
    result = seed_demo_data(storage, reset=args.reset)
    print(
        f"Seeded {result['lost_created']} lost and {result['found_created']} found "
        f"illustrative demo reports (backend={app.extensions['storage_backend_name']})."
    )


if __name__ == "__main__":
    main()

