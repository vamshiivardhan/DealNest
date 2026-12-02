"""Fetch DMart category listings and store them through the shared upsert."""

from __future__ import annotations

from datetime import datetime
import argparse
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from db.database import SessionLocal  # noqa: E402
from db.upsert import expire_stale_listings, upsert_platform_items  # noqa: E402


API_BASE = "https://digital.dmart.in/api/v3/plp"
SITE_BASE = "https://www.dmart.in"
STORE_ID = "10742"  # Hyderabad store resolved by DMart pincode API for PIN 500006 (Karwan Sahu).
PINCODE = "500006"
PAGE_SIZE = 100
REQUEST_TIMEOUT = 20
MAX_RETRIES = 3
REQUEST_DELAY_SECONDS = 1.0
CATEGORIES_PATH = Path(__file__).resolve().parent / "categories.json"

HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,te;q=0.8",
    "Origin": SITE_BASE,
    "Referer": f"{SITE_BASE}/",
    "StoreId": STORE_ID,
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}

QUANTITY_PATTERN = re.compile(
    r"(?:\s*[:|,–—-]\s*)?"
    r"(?P<quantity>\d+(?:[.,]\d+)?\s*(?:x\s*\d+(?:[.,]\d+)?\s*)?"
    r"(?:kg|kgs|kilograms?|g|gm|gms|grams?|l|ltr|litres?|liters?|ml|milli?litres?|"
    r"pcs?|pieces?|units?|u|n|pack(?:s)?|tablets?|capsules?))\s*$",
    re.IGNORECASE,
)

UNIT_NORMALIZATION = {
    "kgs": "kg", "kilogram": "kg", "kilograms": "kg",
    "gm": "g", "gms": "g", "gram": "g", "grams": "g",
    "l": "L", "ltr": "L", "litre": "L", "litres": "L", "liter": "L", "liters": "L",
    "millilitre": "ml", "millilitres": "ml", "milliliter": "ml", "milliliters": "ml",
    "pc": "pc", "pcs": "pc", "piece": "pc", "pieces": "pc", "unit": "pc", "units": "pc", "u": "pc", "n": "pc",
}


def load_categories() -> list[str]:
    categories = json.loads(CATEGORIES_PATH.read_text(encoding="utf-8"))
    if not isinstance(categories, list) or not categories:
        raise ValueError(f"No DMart category slugs found in {CATEGORIES_PATH}")
    return list(dict.fromkeys(str(slug).strip() for slug in categories if str(slug).strip()))


def normalize_quantity(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).strip().split())
    if not text:
        return None
    text = re.sub(
        r"\b(\d+(?:[.,]\d+)?)\s*([a-z]+)\b",
        lambda m: f"{m.group(1)} {UNIT_NORMALIZATION.get(m.group(2).casefold(), m.group(2))}",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\b([a-z]+)\b", lambda match: UNIT_NORMALIZATION.get(match.group(1).casefold(), match.group(1)), text, flags=re.IGNORECASE)
    text = re.sub(r"\b(\d+(?:[.,]\d+)?)\s*(kg|g|L|ml|pc|pack|tablet|capsule)s?\b", lambda match: f"{match.group(1).replace(',', '.')} {match.group(2)}", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*x\s*", " x ", text, flags=re.IGNORECASE)
    return text


def _quantity_from_sku(sku: dict[str, Any], sku_name: str, product_name: str) -> tuple[str | None, str]:
    for key in ("quantity", "netQuantity", "netContent", "packSize", "weight", "unitSize"):
        candidate = sku.get(key)
        if isinstance(candidate, dict):
            amount = candidate.get("value") or candidate.get("amount") or ""
            unit = candidate.get("unit") or candidate.get("uom") or ""
            candidate = f"{amount} {unit}".strip()
        if candidate:
            quantity = normalize_quantity(candidate)
            if quantity:
                name = _strip_quantity(sku_name or product_name, quantity)
                return quantity, name

    for title in (sku_name, product_name):
        match = QUANTITY_PATTERN.search(title or "")
        if match:
            quantity = normalize_quantity(match.group("quantity"))
            cleaned = (title[:match.start()]).rstrip(" :|,–—-").strip()
            # DMart frequently appends ": 1 Unit" / ": 1 U" after a real weight like "- 26 kg".
            if quantity == "1 pc":
                inner = QUANTITY_PATTERN.search(cleaned)
                if inner:
                    inner_qty = normalize_quantity(inner.group("quantity"))
                    if inner_qty and inner_qty != "1 pc":
                        return inner_qty, (cleaned[:inner.start()]).rstrip(" :|,–—-").strip()
            return quantity, cleaned

    var_val = sku.get("variantTextValue")
    if var_val:
        qty = normalize_quantity(var_val)
        if qty:
            return qty, _strip_quantity(sku_name or product_name, qty)
    return None, (sku_name or product_name).strip()


def _strip_quantity(title: str, quantity: str) -> str:
    cleaned = title.strip()
    match = QUANTITY_PATTERN.search(cleaned)
    if match:
        return cleaned[:match.start()].rstrip(" :|,–—-").strip()
    # Some SKU titles repeat the pack size without punctuation or spacing.
    quantity_pattern = re.escape(quantity).replace(r"\ ", r"\s*")
    return re.sub(rf"\s*{quantity_pattern}\s*$", "", cleaned, flags=re.IGNORECASE).rstrip(" :|,–—-").strip()


def _product_url(product: dict[str, Any], external_id: str | None = None) -> str:
    token = product.get("seo_token_ntk") or ""
    if token:
        base = f"{SITE_BASE}/product/{quote(str(token), safe='-._~')}"
        return f"{base}?selectedProd={quote(str(external_id), safe='-._~')}" if external_id else base
    product_id = product.get("productId") or product.get("productID") or ""
    return f"{SITE_BASE}/pdp/{quote(str(product_id), safe='-._~')}" if product_id else SITE_BASE


def _image_url(sku: dict[str, Any]) -> str | None:
    direct = sku.get("imageUrl") or sku.get("imageURL") or sku.get("image")
    if direct:
        direct = str(direct)
        if direct.startswith("//"):
            return f"https:{direct}"
        if direct.startswith("http://") or direct.startswith("https://"):
            return direct

    image_key = sku.get("productImageKey") or sku.get("imageKey")
    if not image_key:
        return None
    image_key = str(image_key).split("/")[-1]
    image_code = sku.get("imgCode") or "5"
    return f"https://cdn.dmart.in/images/products/{image_key}_{image_code}_P.jpg"


def parse_products(response_data: dict[str, Any]) -> list[dict[str, Any]]:
    product_block = response_data.get("snbProducts") or {}
    in_stock_products = product_block.get("products") or response_data.get("products") or []
    oos_products = product_block.get("oosProducts") or response_data.get("oosProducts") or []
    parsed: list[dict[str, Any]] = []
    for from_oos, product in (
        [(False, p) for p in in_stock_products]
        + [(True, p) for p in oos_products]
    ):
        if not isinstance(product, dict):
            continue
        base_name = str(product.get("name") or "").strip()
        brand = str(product.get("manufacturer") or "").strip() or None
        skus = product.get("sKUs") or product.get("skus") or []
        for sku in skus:
            if not isinstance(sku, dict):
                continue
            external_id = sku.get("skuUniqueID") or sku.get("skuId") or sku.get("id")
            if external_id is None:
                continue
            sku_name = str(sku.get("name") or base_name).strip()
            quantity, name = _quantity_from_sku(sku, sku_name, base_name)
            if not name:
                continue
            try:
                mrp = float(sku.get("priceMRP") or 0)
                price = float(sku.get("priceSALE") or 0)
            except (TypeError, ValueError):
                continue
            if mrp <= 0 or price <= 0:
                continue

            inventory_status = sku.get("invStatus", sku.get("inventoryStatus", "1"))
            inv_type = str(sku.get("invType") or "").strip().upper()
            in_stock = (not from_oos) and str(inventory_status).strip() not in {"0", "false"} and inv_type != "OOS"
            parsed.append({
                "name": name,
                "quantity": quantity,
                "price": price,
                "mrp": mrp,
                "in_stock": in_stock,
                "url": _product_url(product, str(external_id)),
                "image_url": _image_url(sku),
                "external_id": str(external_id),
                "brand": brand,
                "category": product.get("categoryName"),
                "observed_at": response_data.get("_observed_at"),
                "store_id": STORE_ID,
                # Request scope is known; website session scope is independent.
                "location_verified": True,
            })
    return parsed


def request_page(session: requests.Session, slug: str, page: int) -> dict[str, Any] | None:
    url = f"{API_BASE}/{quote(slug, safe='-._~')}"
    params = {
        "page": str(page),
        "buryOOS": "true",
        "size": str(PAGE_SIZE),
        "channel": "web",
        "storeId": STORE_ID,
    }
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = session.get(url, headers=HEADERS, params=params, timeout=REQUEST_TIMEOUT)
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError:
                    print(f"[{slug} page {page}] Invalid JSON response; skipping page.")
                    return None
                if isinstance(data, dict):
                    data["_observed_at"] = datetime.utcnow()
                    return data
                return None

            if response.status_code not in (403, 408, 429) and response.status_code < 500:
                print(f"[{slug} page {page}] HTTP {response.status_code}; stopping this category.")
                return None
            if attempt == MAX_RETRIES:
                print(f"[{slug} page {page}] HTTP {response.status_code} after retries.")
                return None
            retry_after = response.headers.get("Retry-After")
            try:
                wait = min(float(retry_after), 30.0) if retry_after else 2 ** attempt
            except ValueError:
                wait = 2 ** attempt
            time.sleep(wait + random.uniform(0.1, 0.6))
        except requests.RequestException as exc:
            if attempt == MAX_RETRIES:
                print(f"[{slug} page {page}] Request failed after retries: {exc}")
                return None
            time.sleep((2 ** attempt) + random.uniform(0.1, 0.6))
    return None


def _fetch_category_with_status(session: requests.Session, slug: str) -> tuple[list[dict[str, Any]], bool]:
    items: list[dict[str, Any]] = []
    seen_skus: set[str] = set()
    page = 1
    had_error = False
    while True:
        data = request_page(session, slug, page)
        if data is None:
            if page == 1:
                had_error = True
            break
        raw_products = (data.get("snbProducts") or {}).get("products") or data.get("products") or []
        oos_products = (data.get("snbProducts") or {}).get("oosProducts") or data.get("oosProducts") or []
        if not raw_products and not oos_products:
            break

        for item in parse_products(data):
            if item["external_id"] not in seen_skus:
                seen_skus.add(item["external_id"])
                items.append(item)

        if len(raw_products) + len(oos_products) < PAGE_SIZE:
            break
        page += 1
        time.sleep(REQUEST_DELAY_SECONDS + random.uniform(0, 0.4))
    return items, had_error


def fetch_category(session: requests.Session, slug: str) -> list[dict[str, Any]]:
    items, _ = _fetch_category_with_status(session, slug)
    return items


def sync_categories(categories: list[str], *, expire_stale: bool = False) -> dict[str, int]:
    seen_uids: set[str] = set()
    agg_stats = {"processed": 0, "created": 0, "updated": 0, "price_changes": 0, "skipped_stale": 0}
    had_failures = False
    location_label = f"Hyderabad ({PINCODE})"

    with requests.Session() as session:
        for index, slug in enumerate(categories, start=1):
            print(f"[{index}/{len(categories)}] Fetching DMart category: {slug}")
            category_items, cat_err = _fetch_category_with_status(session, slug)
            if cat_err:
                had_failures = True
            unique_cat = {item["external_id"]: item for item in category_items}
            if unique_cat:
                db = SessionLocal()
                try:
                    st = upsert_platform_items(
                        db,
                        platform_slug="dmart",
                        platform_name="DMart",
                        location=location_label,
                        items=list(unique_cat.values()),
                    )
                finally:
                    db.close()
                seen_uids.update(unique_cat.keys())
                agg_stats["processed"] = len(seen_uids)
                for k in ("created", "updated", "price_changes", "skipped_stale"):
                    agg_stats[k] += st.get(k, 0)
                print(
                    f"  Parsed {len(unique_cat)} unique item(s) -> "
                    f"created={st.get('created', 0)}, updated={st.get('updated', 0)}, "
                    f"price_changes={st.get('price_changes', 0)}"
                )
            else:
                print("  Parsed 0 item(s).")
            if index < len(categories):
                time.sleep(REQUEST_DELAY_SECONDS + random.uniform(0, 0.4))

    if not seen_uids:
        print("No DMart items were returned; the database was not changed.")
        return {"processed": 0, "created": 0, "updated": 0, "price_changes": 0}

    if expire_stale:
        db = SessionLocal()
        try:
            expired = expire_stale_listings(
                db,
                "dmart",
                location=location_label,
                active_uids=seen_uids if not had_failures else None,
            )
            print(f"Expired {expired} stale/unrefreshed DMart listing(s) to HISTORICAL.")
        finally:
            db.close()

    return agg_stats


def items_from_json(path: str | Path) -> list[dict[str, Any]]:
    """Convert the reference catalog schema into shared upsert records."""
    source = Path(path).expanduser().resolve()
    rows = json.loads(source.read_text(encoding="utf-8"))
    if isinstance(rows, dict):
        rows = rows.get("products") or rows.get("items") or []
    if not isinstance(rows, list):
        raise ValueError(f"Expected a JSON list of products in {source}")
    items = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("uid") or not row.get("name"):
            continue
        title = " ".join(str(row["name"]).split()).strip()
        name, quantity = title, None
        if " : " in title:
            name, quantity = title.rsplit(" : ", 1)
            name, quantity = name.strip(), normalize_quantity(quantity)
        try:
            price = float(row.get("new_price"))
            mrp = float(row.get("old_price")) if row.get("old_price") is not None else price
        except (TypeError, ValueError):
            continue
        if not name or price <= 0:
            continue
        items.append({
            "name": name, "quantity": quantity, "brand": row.get("brand"),
            "category": row.get("category"), "price": price, "mrp": mrp,
            "previous_price": row.get("old_price"),
            "in_stock": row.get("stock") == "In Stock", "url": row.get("url") or "",
            "image_url": row.get("image"), "external_id": str(row["uid"]),
        })
    return items


def sync_json(path: str | Path) -> dict[str, int]:
    items = items_from_json(path)
    db = SessionLocal()
    try:
        stats = upsert_platform_items(db, platform_slug="dmart", platform_name="DMart",
                                      location=f"Hyderabad ({PINCODE})", items=items)
        return stats
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limit-categories",
        type=int,
        default=None,
        help="Fetch only the first N categories for a quick sync (default: all categories).",
    )
    parser.add_argument("--categories", type=str, default=None, help="Comma-separated DMart category slugs to sync")
    parser.add_argument("--from-json", type=Path, help="Import a catalog JSON instead of fetching live categories")
    args = parser.parse_args()
    if args.from_json:
        stats = sync_json(args.from_json)
        print(
            f"DMart JSON import complete: {stats['processed']} processed, {stats['created']} listings created, "
            f"{stats['updated']} updated, {stats['price_changes']} history record(s) written."
        )
        return
    if args.categories:
        categories = [c.strip() for c in args.categories.split(",") if c.strip()]
    else:
        categories = load_categories()
        if args.limit_categories is not None:
            if args.limit_categories < 1:
                parser.error("--limit-categories must be at least 1")
            categories = categories[:args.limit_categories]

    is_full = args.limit_categories is None and args.categories is None
    started = time.monotonic()
    stats = sync_categories(categories, expire_stale=is_full)
    elapsed = time.monotonic() - started
    print(
        f"DMart sync complete for {len(categories)} category/categories in {elapsed:.1f}s: "
        f"{stats['processed']} processed, {stats['created']} listings created, "
        f"{stats['updated']} updated, {stats['price_changes']} history record(s) written."
    )


if __name__ == "__main__":
    main()
