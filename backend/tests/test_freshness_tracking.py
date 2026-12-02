"""Tests for DealNest data freshness, source tracking, and API exposure."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import sys

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from db.database import Base  # noqa: E402
from db.models import PriceHistory, StoreListing  # noqa: E402
from db.upsert import ensure_upsert_schema, upsert_platform_items  # noqa: E402
from api.main import compare_products, product_price_history  # noqa: E402
import sync_all  # noqa: E402


def _make_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    ensure_upsert_schema(db)
    return db


def test_1_live_price_insertion_and_api():
    db = _make_session()
    try:
        obs_time = datetime.utcnow() - timedelta(minutes=5)
        stats = upsert_platform_items(
            db,
            platform_slug="blinkit",
            platform_name="Blinkit",
            location="Hyderabad (500006)",
            items=[{
                "name": "Tata Salt",
                "quantity": "1 kg",
                "price": 27.0,
                "mrp": 30.0,
                "external_id": "blinkit-salt-1kg",
                "url": "https://blinkit.com/prn/x/prid/1",
            }],
            source_type="LIVE",
            observed_at=obs_time,
            data_status="LIVE",
        )
        assert stats["created"] == 1
        assert stats["price_changes"] == 1

        listing = db.query(StoreListing).one()
        assert listing.source_platform == "blinkit"
        assert listing.source_type == "LIVE"
        assert listing.data_status == "LIVE"
        assert listing.observed_at == obs_time
        assert listing.imported_at is not None

        rows = compare_products(
            q="Tata Salt", search=None, location=None, platform=None, platform_id=None,
            multi_store_only=False, min_stores=1, sort="lowest_price", limit=10, skip=0, db=db,
        )
        assert len(rows) == 1
        offer = rows[0]["offers"][0]
        assert offer["current_price"] == 27.0
        assert offer["source_type"] == "LIVE"
        assert offer["data_status"] == "LIVE"
        assert offer["observed_at"] == obs_time
        assert offer["imported_at"] is not None
        assert offer["data_age_seconds"] is not None and offer["data_age_seconds"] >= 295
        assert offer["data_age"].endswith("m ago")
    finally:
        db.close()


def test_2_old_csv_import_preserves_date_or_null():
    db = _make_session()
    try:
        csv_date = datetime(2026, 6, 2, 9, 0, 0)
        stats1 = upsert_platform_items(
            db,
            platform_slug="bigbasket",
            platform_name="BigBasket",
            location="HYDERABAD",
            items=[{
                "name": "Amul Butter",
                "quantity": "500 g",
                "price": 285.0,
                "mrp": 295.0,
                "external_id": "bb-amul-500",
                "url": "https://www.bigbasket.com/pd/1/",
            }],
            source_type="CSV_IMPORT",
            observed_at=csv_date,
            data_status="HISTORICAL",
        )
        assert stats1["created"] == 1
        l1 = db.query(StoreListing).filter(StoreListing.platform_uid == "bb-amul-500").one()
        assert l1.source_type == "CSV_IMPORT"
        assert l1.data_status == "HISTORICAL"
        assert l1.observed_at == csv_date
        assert l1.last_updated == csv_date
        assert l1.imported_at > csv_date

        # Unknown-date CSV import must NOT invent observed_at
        stats2 = upsert_platform_items(
            db,
            platform_slug="bigbasket",
            platform_name="BigBasket",
            location="HYDERABAD",
            items=[{
                "name": "Unknown Date Item",
                "quantity": "1 kg",
                "price": 99.0,
                "external_id": "bb-unknown-1",
                "url": "https://www.bigbasket.com/pd/2/",
            }],
            source_type="CSV_IMPORT",
            observed_at=None,
            data_status="HISTORICAL",
        )
        assert stats2["created"] == 1
        l2 = db.query(StoreListing).filter(StoreListing.platform_uid == "bb-unknown-1").one()
        assert l2.observed_at is None
        assert l2.last_updated is None
        assert l2.data_status == "HISTORICAL"
    finally:
        db.close()


def test_3_unchanged_price_no_duplicate_history():
    db = _make_session()
    try:
        t1 = datetime.utcnow() - timedelta(hours=1)
        t2 = datetime.utcnow()
        item = {
            "name": "Aashirvaad Atta",
            "quantity": "5 kg",
            "price": 305.0,
            "mrp": 325.0,
            "external_id": "dm-atta-5kg",
            "url": "https://www.dmart.in/product/1",
        }
        s1 = upsert_platform_items(db, "dmart", "DMart", "Hyderabad (500006)", [item], source_type="LIVE", observed_at=t1)
        s2 = upsert_platform_items(db, "dmart", "DMart", "Hyderabad (500006)", [item], source_type="LIVE", observed_at=t2)
        assert s1["price_changes"] == 1
        assert s2["updated"] == 1
        assert s2["price_changes"] == 0
        assert db.query(PriceHistory).count() == 1
        listing = db.query(StoreListing).one()
        assert listing.observed_at == t2
    finally:
        db.close()


def test_4_changed_price_and_synthetic_isolation():
    db = _make_session()
    try:
        t1 = datetime.utcnow() - timedelta(hours=2)
        t2 = datetime.utcnow()
        # First insert with previous_price -> creates 1 synthetic + 1 observed history row
        s1 = upsert_platform_items(
            db, "blinkit", "Blinkit", "Hyderabad (500006)",
            [{
                "name": "Fortune Oil",
                "quantity": "1 L",
                "price": 150.0,
                "previous_price": 165.0,
                "external_id": "bl-oil-1l",
                "url": "https://blinkit.com/prn/x/prid/10",
            }],
            source_type="LIVE", observed_at=t1,
        )
        assert s1["price_changes"] == 2

        # Second insert with changed price 142.0
        s2 = upsert_platform_items(
            db, "blinkit", "Blinkit", "Hyderabad (500006)",
            [{
                "name": "Fortune Oil",
                "quantity": "1 L",
                "price": 142.0,
                "external_id": "bl-oil-1l",
                "url": "https://blinkit.com/prn/x/prid/10",
            }],
            source_type="LIVE", observed_at=t2,
        )
        assert s2["price_changes"] == 1

        listing = db.query(StoreListing).one()
        assert listing.current_selling_price == 142.0

        # Default history API must exclude synthetic points
        hist_default = product_price_history(listing.canonical_product_id, include_synthetic=False, db=db)
        pts_default = hist_default["platforms"][0]["history"]
        assert [p["price"] for p in pts_default] == [150.0, 142.0]
        assert all(p["is_synthetic"] is False for p in pts_default)

        # With include_synthetic=True, synthetic point is present & flagged
        hist_all = product_price_history(listing.canonical_product_id, include_synthetic=True, db=db)
        # Live and historical/synthetic points now occupy separate series.
        pts_all = sorted(
            [point for series in hist_all["platforms"] for point in series["history"]],
            key=lambda point: point["recorded_at"],
        )
        assert [p["price"] for p in pts_all] == [165.0, 150.0, 142.0]
        assert pts_all[0]["is_synthetic"] is True
        assert pts_all[0]["observed_at"] is None
    finally:
        db.close()


def test_5_failed_live_fetch_preserves_existing_data():
    db = _make_session()
    try:
        t_live = datetime.utcnow() - timedelta(minutes=15)
        upsert_platform_items(
            db, "bigbasket", "BigBasket", "HYDERABAD",
            [{
                "name": "Maggi Noodles",
                "quantity": "280 g",
                "price": 56.0,
                "external_id": "bb-maggi",
                "url": "https://www.bigbasket.com/pd/3/",
            }],
            source_type="LIVE", observed_at=t_live, data_status="LIVE",
        )
        # Simulate failed live fetch classification in sync_all (no items returned -> BLOCKED)
        status, _ = sync_all._classify_empty("bigbasket", "Akamai HTTP 403")
        assert status == "BLOCKED"

        # Existing listing must remain completely untouched
        listing = db.query(StoreListing).one()
        assert listing.current_selling_price == 56.0
        assert listing.observed_at == t_live
        assert listing.data_status == "LIVE"
        assert listing.source_type == "LIVE"
    finally:
        db.close()


def test_6_older_csv_cannot_overwrite_newer_live_price():
    db = _make_session()
    try:
        t_live = datetime.utcnow() - timedelta(minutes=10)
        t_old_csv = datetime(2026, 6, 2, 9, 0, 0)

        upsert_platform_items(
            db, "bigbasket", "BigBasket", "HYDERABAD",
            [{
                "name": "Tata Tea Gold",
                "quantity": "500 g",
                "price": 265.0,
                "external_id": "bb-tea-500",
                "url": "https://www.bigbasket.com/pd/4/",
            }],
            source_type="LIVE", observed_at=t_live, data_status="LIVE",
        )

        # Older CSV tries to overwrite with stale price 240.0
        stats = upsert_platform_items(
            db, "bigbasket", "BigBasket", "HYDERABAD",
            [{
                "name": "Tata Tea Gold",
                "quantity": "500 g",
                "price": 240.0,
                "external_id": "bb-tea-500",
                "url": "https://www.bigbasket.com/pd/4/",
            }],
            source_type="CSV_IMPORT", observed_at=t_old_csv, data_status="HISTORICAL",
        )
        assert stats["skipped_stale"] == 1
        assert stats["updated"] == 0

        listing = db.query(StoreListing).one()
        assert listing.current_selling_price == 265.0
        assert listing.source_type == "LIVE"
        assert listing.data_status == "LIVE"
        assert listing.observed_at == t_live
    finally:
        db.close()


if __name__ == "__main__":
    tests = [
        test_1_live_price_insertion_and_api,
        test_2_old_csv_import_preserves_date_or_null,
        test_3_unchanged_price_no_duplicate_history,
        test_4_changed_price_and_synthetic_isolation,
        test_5_failed_live_fetch_preserves_existing_data,
        test_6_older_csv_cannot_overwrite_newer_live_price,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"\nAll {len(tests)} freshness & source-tracking tests passed!")
