"""Load the bundled BigBasket snapshot through the shared retailer upsert."""

import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from db.database import SessionLocal  # noqa: E402
from db.upsert import upsert_platform_items  # noqa: E402


def seed_bigbasket_data() -> dict:
    data_path = Path(__file__).resolve().parent / "data-bb.json"
    with data_path.open("r", encoding="utf-8") as source:
        source_items = json.load(source)

    items = []
    for item in source_items:
        items.append({
            "name": item.get("name"),
            "quantity": item.get("quantity") or item.get("pack_size"),
            "price": item.get("new_price"),
            "mrp": item.get("old_price"),
            "previous_price": item.get("old_price"),
            "in_stock": item.get("stock") == "In Stock",
            "url": item.get("url"),
            "image_url": item.get("image"),
            "external_id": item.get("uid"),
            "brand": item.get("brand"),
            "category": item.get("category"),
        })

    db = SessionLocal()
    try:
        stats = upsert_platform_items(
            db,
            platform_slug="bigbasket",
            platform_name="BigBasket",
            location="GUDIMALKAPUR",
            items=items,
            source_type="STATIC_SEED",
            data_status="HISTORICAL",
        )
    finally:
        db.close()

    print(
        f"Loaded {stats['processed']} item(s): {stats['created']} listing(s) created, "
        f"{stats['updated']} updated, {stats['price_changes']} price history record(s) written."
    )
    return stats


if __name__ == "__main__":
    seed_bigbasket_data()
