from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from db.database import Base
from db.identity import source_identity
from db.merge_products import merge_duplicates
from db.models import PriceHistory, Product, StoreListing
from db.upsert import upsert_platform_items


def test_retailer_formatting_and_pack_conflicts():
    def key(title, size):
        return source_identity(title, "Chef's Choice", size)[0]

    assert key("Chef’s Choice Chefs Choice Sunflower Oil Poly Pack (1 l)", "1 l") == key(
        "Chefs Choice Oil - Sunflower Bottle", "1000ml")
    assert key("Oats", "500gm") == key("Oats", "0.5 kg")
    assert key("White Eggs", "6 N") == key("White Eggs", "6 pcs")
    assert key("Oats", "2 x 500gm") == key("Oats", "0.5kg × 2")
    assert key("Oats", "2 x 500gm") != key("Oats", "1kg")
    assert key("Oats", "500g") != key("Oats", "1kg")
    assert key("Oats 500 g Pouch", "1 kg") is None
    assert key("Garlic Powder", "100 g") != key("Onion Powder", "100 g")
    assert key("Fresh Cream", "250 ml") != key("Cream", "250 ml")


def test_merge_separates_mixed_packs_moves_history_and_converges():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        item = dict(name="Acme Sunflower Oil Bottle", quantity="1000 ml", brand="Acme", price=110,
                    external_id="a", store_id="store", location_verified=True)
        def put(platform, sku):
            upsert_platform_items(db, platform, platform, "Hyderabad (500006)", [sku])
        put("blinkit", item)
        put("bigbasket", dict(item, name="Acme Oil Sunflower Pouch", quantity="1 L", external_id="b"))
        put("dmart", dict(item, quantity="500 ml", external_id="c"))
        listings = db.query(StoreListing).order_by(StoreListing.id).all()
        assert listings[0].product_id == listings[1].product_id != listings[2].product_id
        # Simulate two legacy failures: a formatting split and a wrong-size link.
        extra = Product(name="Acme Sunflower Oil", quantity="1 L", brand="Acme")
        db.add(extra)
        db.flush()
        listings[1].product_id = extra.id
        listings[2].product_id = listings[0].product_id
        for listing in listings:
            listing.identity_key = None
            listing.price_history[0].product_id = listing.product_id
        db.commit()
        assert merge_duplicates(db)['reassigned_listings'] > 0
        assert all(row.identity_key is None for row in listings)
        merge_duplicates(db, apply=True)
        assert listings[0].product_id == listings[1].product_id != listings[2].product_id
        assert all(row.price_history[0].product_id == row.product_id for row in listings)
        assert db.query(StoreListing).count() == db.query(PriceHistory).count() == 3
        assert merge_duplicates(db)['identity_updates'] == 0
        put("blinkit", item)
        assert db.query(StoreListing).count() == 3
