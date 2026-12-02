"""Reconcile source-evidenced identities. Run python -m db.merge_products [--apply]."""
import argparse
from pathlib import Path
import sys
from collections import defaultdict

from sqlalchemy import inspect, text

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db.database import SessionLocal
from db.identity import identity, pack_key
from db.models import Product
from db.upsert import ensure_upsert_schema


def merge_duplicates(db, *, apply=False):
    postgres = db.get_bind().dialect.name == "postgresql"
    if apply and postgres:
        db.execute(text("SELECT pg_advisory_xact_lock(74638201)"))
        db.execute(text("LOCK TABLE canonical_products, store_listings, price_history IN SHARE ROW EXCLUSIVE MODE"))
    # Read only source fields. A corrupt canonical quantity is never evidence for a listing.
    has_key = any(col["name"] == "identity_key" for col in inspect(db.connection()).get_columns("store_listings"))
    key_column = "l.identity_key" if has_key else "NULL AS identity_key"
    rows = db.execute(text(f"""
        SELECT l.id, l.raw_title, l.source_brand, l.source_quantity, l.canonical_product_id,
               l.image_url, {key_column}, p.quantity, p.category
        FROM store_listings l LEFT JOIN canonical_products p ON p.id=l.canonical_product_id
        ORDER BY l.id
    """)).all()
    groups = defaultdict(list)
    owners = defaultdict(set)
    for row in rows:
        key, _ = identity(row)
        groups[key].append(row)
        owners[row.canonical_product_id].add(key)

    changes = []
    new_count = 0
    for key, listings in groups.items():
        target = None
        if key:
            # Shared or uncertain legacy products cannot represent two different keys.
            candidates = {r.canonical_product_id for r in listings if r.canonical_product_id and
                          owners[r.canonical_product_id] == {key} and
                          pack_key(r.quantity) == pack_key(r.source_quantity)}
            if candidates:
                target = min(candidates)
            else:
                new_count += 1
                target = -new_count
                if apply:
                    first = listings[0]
                    product = Product(name=first.raw_title[:255], brand=first.source_brand,
                                      quantity=first.source_quantity, category=first.category,
                                      image_url=first.image_url)
                    db.add(product)
                    db.flush()
                    target = product.id
        for row in listings:
            new_id = target if key else row.canonical_product_id
            if new_id != row.canonical_product_id or row.identity_key != (key or ''):
                changes.append((row.id, new_id, key or '', row.canonical_product_id))
    stats = dict(listings=len(rows), identity_updates=len(changes), new_products=new_count,
                 reassigned_listings=sum(new != old for _, new, _, old in changes))
    if apply and changes:
        on_commit = " ON COMMIT DROP" if postgres else ""
        db.execute(text("CREATE TEMP TABLE identity_moves "
                        "(id INTEGER PRIMARY KEY, dest INTEGER, key TEXT, old_id INTEGER)" + on_commit))
        conn = db.connection().connection.driver_connection
        if postgres:
            with conn.cursor() as cursor, cursor.copy("COPY identity_moves FROM STDIN") as copy:
                for change in changes:
                    copy.write_row(change)
        else:
            conn.executemany("INSERT INTO identity_moves VALUES (?,?,?,?)", changes)
        db.execute(text("""UPDATE store_listings AS l SET canonical_product_id=m.dest, identity_key=m.key
                           FROM identity_moves m WHERE l.id=m.id"""))
        db.execute(text("""UPDATE price_history AS h SET product_id=m.dest FROM identity_moves m
                           WHERE h.store_listing_id=m.id AND h.product_id IS NOT DISTINCT FROM m.old_id
                           AND m.old_id IS DISTINCT FROM m.dest"""))
        # Delete only vacated source products after checking both referencing tables.
        stats['removed_products'] = db.execute(text("""
            DELETE FROM canonical_products AS p WHERE p.id IN
              (SELECT old_id FROM identity_moves WHERE old_id IS DISTINCT FROM dest)
            AND NOT EXISTS (SELECT 1 FROM store_listings l WHERE l.canonical_product_id=p.id)
            AND NOT EXISTS (SELECT 1 FROM price_history h WHERE h.product_id=p.id)
        """)).rowcount
        if not postgres:
            db.execute(text("DROP TABLE identity_moves"))
    if apply:
        db.commit()
    return stats


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--cleanup', '--backfill', action='store_true', help='accepted for older callers')
    args = parser.parse_args()
    with SessionLocal() as db:
        if args.apply:
            ensure_upsert_schema(db)
        print(merge_duplicates(db, apply=args.apply))
