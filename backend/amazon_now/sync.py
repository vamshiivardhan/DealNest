"""Sync Amazon Now (Amazon Tez) grocery listings into DealNest."""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / ".env")
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from db.database import SessionLocal  # noqa: E402
from db.models import Product  # noqa: E402
from db.upsert import expire_stale_listings, upsert_platform_items  # noqa: E402

BASE_URL = "https://www.amazon.in"
TEZ_BASE = f"{BASE_URL}/tez"
CATEGORY_URL = f"{TEZ_BASE}/browse/category"
REFERENCE_ROOT = Path("/Users/vamshij/Desktop/smartloots/A_SmartLoots/AMAZON-NOW")
CATEGORIES_PATH = Path(__file__).resolve().parent / "categories.json"
COOKIE_POOL_PATH = Path(__file__).resolve().parent / "amazon_cookie_pool.txt"
LOCATION = "Hyderabad (500006)"
BRAND_ID = "qqfsWw9RkO"
GROUP_ID = "qvgFYiBKqm"


def _product_url(asin: str) -> str:
    """Build a working Amazon Now (Tez) product URL."""
    return f"{BASE_URL}/dp/{asin}?fpw=alm&almBrandId={BRAND_ID}"
REQUEST_TIMEOUT = 20
MAX_RETRIES = 2
REQUEST_DELAY = (0.6, 1.4)

_GENERIC_BRAND_WORDS = {
    "fresh", "pure", "organic", "royal", "popular", "classic", "premium", "super",
    "daily", "farm", "green", "red", "black", "white", "gold", "plus", "max", "pro",
    "mini", "home", "best", "value", "fine", "good", "whole", "raw", "tasty", "natural",
    "real", "new", "special", "extra", "light", "brown", "sweet", "hot", "cold",
}
_SEED_KNOWN_BRANDS = [
    "Amazon Fresh", "Vedaka", "Solimo", "Presto!", "Tata Sampann", "Tata Tea", "Tata Salt",
    "Tata Simply Better", "India Gate", "Organic Tattva", "24 Mantra Organic", "Milky Mist",
    "Sid's Farm", "Godrej Jersey", "The Health Factory", "The Baker's Dozen", "Parle Platina",
    "Paper Boat", "Raw Pressery", "Whole Farm", "Let's Try", "Dr. Oetker", "Head & Shoulders",
    "Surf Excel", "Good Knight", "Minute Maid", "Real Activ", "Mother Dairy", "Amul",
    "Aashirvaad", "Fortune", "Daawat", "Britannia", "Parle", "Heritage", "Haldiram's",
    "MTR", "Dabur", "Maggi", "Nestle", "Cadbury", "Lay's", "Kurkure", "Bingo!", "Sunfeast",
    "Kissan", "Saffola", "Yogabar", "Farmley", "Happilo", "True Elements", "Manna", "Eggoz",
    "Epigamia", "Kellogg's", "Quaker", "Nandini", "Veeba", "Wingreens", "Colgate", "Pepsodent",
    "Sensodyne", "Dettol", "Savlon", "Lizol", "Harpic", "Vim", "Pril", "Tide", "Ariel", "Rin",
    "Dove", "Lux", "Lifebuoy", "Pears", "Nivea", "Himalaya", "Garnier", "Nescafe", "Bru",
    "Red Label", "Taj Mahal", "Coca-Cola", "Pepsi", "Sprite", "Thums Up", "Maaza", "Tropicana",
    "Bisleri", "Red Bull", "Catch", "Everest", "MDH", "Ching's", "Knorr", "Del Monte",
    "Henfruit", "Suguna Delfrez", "Farm2Home", "Go Daily", "Nutri Organics", "Quvalt", "Soya Rich",
]
_KNOWN_BRANDS_CACHE: list[str] | None = None


def _get_known_brands() -> list[str]:
    global _KNOWN_BRANDS_CACHE
    if _KNOWN_BRANDS_CACHE is not None:
        return _KNOWN_BRANDS_CACHE
    brands: dict[str, str] = {}
    for b in _SEED_KNOWN_BRANDS:
        brands[b.casefold()] = b
    try:
        db = SessionLocal()
        try:
            for (raw_brand,) in db.query(Product.brand).filter(Product.brand.isnot(None)).distinct():
                val = " ".join(str(raw_brand or "").split()).strip()
                if len(val) < 3:
                    continue
                low = val.casefold()
                if low in {"generic", "unbranded", "amazon brand", "general"} or low in _GENERIC_BRAND_WORDS:
                    continue
                brands.setdefault(low, val)
        finally:
            db.close()
    except Exception:
        pass
    _KNOWN_BRANDS_CACHE = sorted(brands.values(), key=lambda s: (-len(s.split()), -len(s), s))
    return _KNOWN_BRANDS_CACHE


def _extra_detail(product: dict[str, Any], *ids: str) -> Any:
    details = product.get("extraProductDetails")
    if not isinstance(details, list):
        return None
    wanted = {i.casefold() for i in ids}
    for entry in details:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("id") or "").strip().casefold()
        if eid in wanted and entry.get("value") not in (None, "", []):
            return entry.get("value")
    return None


def _extract_brand(product: dict[str, Any], title: Any) -> str | None:
    raw = product.get("brand") or _extra_detail(product, "brand", "brand_name", "manufacturer")
    if isinstance(raw, dict):
        raw = raw.get("name") or raw.get("label") or raw.get("text")
    brand = " ".join(str(raw or "").split()).strip()
    if brand.casefold().startswith("amazon brand - "):
        brand = brand[len("Amazon Brand - "):].strip()
    elif brand.casefold().startswith("visit the ") and brand.casefold().endswith(" store"):
        brand = brand[len("Visit the "):-len(" Store")].strip()
    if brand and brand.casefold() not in {"amazon brand", "an amazon brand", "generic", "unbranded", "general"}:
        return brand
    title_str = " ".join(str(title or "").split()).strip()
    title_low = title_str.casefold()
    for candidate in _get_known_brands():
        cand_low = candidate.casefold()
        if title_low == cand_low or title_low.startswith(cand_low + " ") or title_low.startswith(cand_low + "-"):
            return candidate
    return None

QUANTITY_RE = re.compile(
    r"(?:\s*(?::|[-–—])\s*)?(?P<quantity>\d+(?:[.,]\d+)?\s*"
    r"(?:x\s*\d+(?:[.,]\d+)?\s*)?(?:kgs?|kilograms?|gms?|grams?|g|"
    r"ltr|litres?|liters?|l|ml|millilitres?|milliliters?|pcs?|pieces?|units?))\s*$",
    re.IGNORECASE,
)

HEADERS_BASE = {
    "accept": "*/*",
    "accept-encoding": "gzip, deflate, br",
    "accept-language": "en-GB,en-US;q=0.9,en;q=0.8",
    "device-memory": "8",
    "dpr": "0.8",
    "ect": "4g",
    "origin": BASE_URL,
    "priority": "u=1, i",
    "referer": f"{BASE_URL}/tez/browse/explore/category?qcbrand={BRAND_ID}&nodeId=204924538031",
    "rtt": "150",
    "sec-ch-device-memory": "8",
    "sec-ch-dpr": "0.8",
    "sec-ch-ua": '"Google Chrome";v="149", "Chromium";v="149", "Not)A;Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "tez-brand-id": BRAND_ID,
    "tez-group-id": GROUP_ID,
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
    "viewport-width": "971",
}


def load_categories() -> list[dict[str, str]]:
    values = json.loads(CATEGORIES_PATH.read_text(encoding="utf-8"))
    if not isinstance(values, list) or not values:
        raise ValueError(f"No Amazon Now categories found in {CATEGORIES_PATH}")
    return values


def _amount(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).replace("₹", "").replace(",", "").strip()
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _quantity_and_name(title: str, explicit_quantity: Any = None) -> tuple[str, str | None]:
    name = " ".join(str(title or "").replace("\u200b", "").split()).strip()
    name = re.sub(r"(?i)(?<=\s)[li](?=\s*(?:kg|g|ml|l)\b)", "1", name)
    quantity = " ".join(str(explicit_quantity or "").split()) or None
    match = QUANTITY_RE.search(name)
    if match:
        if quantity is None:
            quantity = match.group("quantity").strip()
        name = name[:match.start()].rstrip(" :,-–—")
    if quantity:
        quantity = re.sub(r"\b(kgs?|kilograms?)\b", "kg", quantity, flags=re.I)
        quantity = re.sub(r"\b(gms?|grams?)\b", "g", quantity, flags=re.I)
        quantity = re.sub(r"\b(ltr|litres?|liters?)\b", "L", quantity, flags=re.I)
        quantity = re.sub(r"\b(pcs?|pieces?|units?)\b", "units", quantity, flags=re.I)
        quantity = re.sub(r"\s+", " ", quantity).strip()
    return name, quantity


def _availability(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return value
    if isinstance(value, dict):
        value = value.get("type") or value.get("status") or value.get("text")
        if value is None:
            return True
    return str(value).strip().casefold() in {
        "in_stock", "instock", "available", "in stock", "true", "1", "yes",
    }


def _item(uid: Any, title: Any, mrp: Any, price: Any, stock: Any,
          url: Any, image: Any, brand: Any = None,
          category: Any = None, quantity: Any = None,
          previous_price: Any = None, store_id: Any = None,
          location_verified: bool = False) -> dict[str, Any] | None:
    external_id = str(uid or "").strip()
    name, quantity = _quantity_and_name(str(title or ""), quantity)
    selling = _amount(price)
    if not external_id or not name or selling is None or selling <= 0:
        return None
    retail = _amount(mrp)
    if retail is None or retail <= 0:
        retail = selling
    product_url = str(url or "").strip()
    # Rewrite /tez/product/ URLs (which 404 on desktop browsers) or missing URLs
    # to the working https://www.amazon.in/dp/<ASIN>?fpw=alm&almBrandId=... format.
    if not product_url or product_url == "N/A" or "/tez/product/" in product_url:
        product_url = _product_url(external_id)
    image_url = str(image or "").strip()
    if image_url == "N/A":
        image_url = ""
    item_dict = {
        "name": name,
        "quantity": quantity,
        "brand": str(brand or "").strip() or None,
        "category": str(category or "").strip() or None,
        "price": selling,
        "mrp": retail,
        "previous_price": _amount(previous_price),
        "in_stock": _availability(stock),
        "url": product_url,
        "image_url": image_url or None,
        "external_id": external_id,
    }
    if store_id is not None:
        item_dict["store_id"] = str(store_id).strip() or None
    if location_verified:
        item_dict["location_verified"] = True
    return item_dict


def parse_tez_payload(payload: dict[str, Any], category_name: str) -> list[dict[str, Any]]:
    result = []
    data_obj = payload.get("data") or {}
    meta_stores = ((data_obj.get("metadata") or {}).get("stores") or [])
    default_store_id = None
    if isinstance(meta_stores, list) and meta_stores and isinstance(meta_stores[0], dict):
        default_store_id = meta_stores[0].get("storeId")
    widgets = data_obj.get("widgets") or []
    for widget in widgets:
        if not isinstance(widget, dict) or widget.get("template") != "PRODUCT_GRID":
            continue
        data = widget.get("data") or {}
        products = data.get("products") or []
        for product in products:
            if not isinstance(product, dict):
                continue
            asin = product.get("asin") or product.get("id")
            buying = product.get("buyingPrice") or {}
            listing = product.get("listPrice") or {}
            hero = product.get("heroImage") or {}
            availability = product.get("availability")
            if availability is None and product.get("canAddToCart") is False:
                availability = False
            pack_qty = (
                product.get("packSize")
                or _extra_detail(product, "net_quantity", "item_weight")
                or product.get("quantity")
                or product.get("unit")
            )
            store_id = str(product.get("storeId") or default_store_id or "").strip() or BRAND_ID
            item = _item(
                asin,
                product.get("title"),
                listing.get("amount"),
                buying.get("amount"),
                availability,
                _product_url(asin) if asin else None,
                hero.get("highResImageUrl") or hero.get("lowResImageUrl"),
                brand=_extract_brand(product, product.get("title")),
                category=category_name,
                quantity=pack_qty,
                store_id=store_id,
                location_verified=bool(store_id),
            )
            if item:
                result.append(item)
    return result


def _reference_roots(value: str | Path | None) -> list[Path]:
    root = Path(value).expanduser() if value else REFERENCE_ROOT
    if root.is_file():
        return [root]
    if root.name != "daily_data":
        json_path = root / "amazon_deals.json"
        if json_path.is_file():
            return [json_path]
    daily_dir = root if root.name == "daily_data" else (root / "daily_data")
    snapshots = [path for path in daily_dir.glob("*/*.csv") if path.is_file()]
    if not snapshots:
        raise FileNotFoundError(f"No Amazon Now JSON or daily_data CSV snapshot found under {root}")
    latest_dir = max((path.parent for path in snapshots), key=lambda path: path.stat().st_mtime)
    return sorted(path for path in latest_dir.glob("*.csv") if path.is_file())


def load_reference_items(reference: str | Path | None = None) -> list[dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    paths = _reference_roots(reference)
    for path in paths:
        if path.suffix.casefold() == ".json":
            records = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(records, dict):
                records = records.get("products") or records.get("items") or []
            for record in records if isinstance(records, list) else []:
                if not isinstance(record, dict):
                    continue
                item = _item(
                    record.get("uid") or record.get("asin") or record.get("product_id"),
                    record.get("name") or record.get("title"),
                    record.get("old_price") or record.get("mrp"),
                    record.get("new_price") or record.get("price"),
                    record.get("stock") or record.get("availability"),
                    record.get("url"), record.get("image") or record.get("image_url"),
                    brand=record.get("brand"), category=record.get("category"),
                    quantity=record.get("quantity"),
                    previous_price=record.get("old_price"),
                )
                if item:
                    items[item["external_id"]] = item
        else:
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    item = _item(
                        row.get("Product_ID") or row.get("ASIN") or row.get("UID"),
                        row.get("Description") or row.get("Name"),
                        row.get("MRP"), row.get("Selling_Price") or row.get("Price"),
                        row.get("Availability") or row.get("Stock"),
                        row.get("URL"), row.get("Image_URL"),
                        brand=row.get("Brand"), category=row.get("Category"),
                        quantity=row.get("Quantity"),
                    )
                    if item:
                        items[item["external_id"]] = item
    if not items:
        raise ValueError(f"No valid Amazon Now products were found in: {', '.join(str(p) for p in paths)}")
    print(f"Loaded {len(items)} Amazon Now reference item(s) from {len(paths)} file(s).")
    return list(items.values())


def save_items(items: list[dict[str, Any]], **upsert_kwargs) -> dict[str, int]:
    db = SessionLocal()
    try:
        stats = upsert_platform_items(
            db, platform_slug="amazon_now", platform_name="Amazon Now",
            location=LOCATION, items=items, **upsert_kwargs,
        )
        return stats
    finally:
        db.close()


def fetch_category(session: requests.Session, category: dict[str, str], cookie: str) -> list[dict[str, Any]]:
    products: dict[str, dict[str, Any]] = {}
    offset = 1
    while True:
        params = {"nodeId": category["node_id"], "brandId": BRAND_ID, "offset": offset}
        headers = dict(HEADERS_BASE)
        headers["cookie"] = cookie
        success_items = []
        has_more = True
        success = False
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = session.get(CATEGORY_URL, params=params, headers=headers, timeout=REQUEST_TIMEOUT)
                observed_at = datetime.utcnow()
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        print(f"  {category['name']} offset {offset}: invalid JSON response")
                        return list(products.values())
                    has_more = bool(((payload.get("data") or {}).get("metadata") or {}).get("hasMoreWidgets", True))
                    success_items = parse_tez_payload(payload, category["name"])
                    for item in success_items:
                        item["observed_at"] = observed_at
                    success = True
                    break
                if response.status_code not in (403, 429) and response.status_code < 500:
                    print(f"  {category['name']} offset {offset}: HTTP {response.status_code}")
                    return list(products.values())
                if attempt < MAX_RETRIES:
                    time.sleep(min(2 ** attempt + random.uniform(1.0, 2.0), 12))
                else:
                    print(f"  {category['name']} offset {offset}: HTTP {response.status_code} after retries")
            except requests.RequestException as exc:
                if attempt == MAX_RETRIES:
                    print(f"  {category['name']} offset {offset}: {type(exc).__name__} after retries")
                else:
                    time.sleep(min(2 ** attempt + random.uniform(0.5, 1.5), 12))
        if not success or not success_items:
            break
        new_ids = {item["external_id"] for item in success_items} - products.keys()
        for item in success_items:
            products[item["external_id"]] = item
        if not has_more:
            break
        if not new_ids:
            print(f"  {category['name']} offset {offset}: no new product IDs; stopping pagination")
            break
        offset += 1
        time.sleep(random.uniform(*REQUEST_DELAY))
    return list(products.values())


def _load_cookies() -> list[str]:
    """Load Amazon Now session cookies from env var or pool file."""
    cookie = os.getenv("AMAZON_NOW_COOKIE", "").strip()
    if cookie:
        return [cookie]
    if COOKIE_POOL_PATH.is_file():
        lines = [line.strip() for line in COOKIE_POOL_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
        if lines:
            return lines
    return []


def _load_cookie() -> str:
    cookies = _load_cookies()
    return random.choice(cookies) if cookies else ""


def sync_live(categories: list[dict[str, str]], *, is_full_sync: bool = False) -> dict[str, int]:
    first_cookie = _load_cookie()
    if not first_cookie:
        raise RuntimeError(
            "Live Amazon Tez sync needs a cookie: either set AMAZON_NOW_COOKIE in "
            "backend/.env, or supply an authorized session in "
            "backend/amazon_now/amazon_cookie_pool.txt. No live request was made."
        )
    cookies = _load_cookies() or [first_cookie]

    totals = {"processed": 0, "created": 0, "updated": 0, "price_changes": 0, "skipped_stale": 0, "expired": 0}
    active_uids: set[str] = set()
    succeeded = 0
    failed = 0
    with requests.Session() as session:
        for index, category in enumerate(categories, 1):
            cookie = cookies[(index - 1) % len(cookies)]
            print(f"[{index}/{len(categories)}] Fetching Amazon Now category: {category['name']}")
            records = fetch_category(session, category, cookie)
            if not records:
                failed += 1
                print(f"  Warning: {category['name']} returned 0 items.")
            else:
                succeeded += 1
                deduped = {item["external_id"]: item for item in records}
                active_uids.update(deduped.keys())
                cat_stats = save_items(list(deduped.values()))
                for k in ("processed", "created", "updated", "price_changes", "skipped_stale"):
                    totals[k] += cat_stats.get(k, 0)
                print(f"  Parsed & committed {len(deduped)} items -> {cat_stats}")
            if index < len(categories):
                time.sleep(random.uniform(*REQUEST_DELAY))

    if active_uids:
        db = SessionLocal()
        try:
            expire_uids = active_uids if (is_full_sync and failed == 0) else None
            totals["expired"] = expire_stale_listings(
                db, "amazon-now", location=LOCATION, active_uids=expire_uids
            )
        finally:
            db.close()

    print(f"Amazon Now sync finished: {succeeded} succeeded, {failed} failed, {len(active_uids)} unique UIDs.")
    return totals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit-categories", type=int, default=None,
                        help="fetch only the first N categories during live sync")
    parser.add_argument("--categories", type=str, default=None,
                        help="comma-separated list of category names (or node_ids) to fetch")
    parser.add_argument("--from-reference", nargs="?", const=str(REFERENCE_ROOT), default=None,
                        help="load amazon_deals.json, or the latest daily_data CSVs; optionally supply a path")
    parser.add_argument("--from-daily-csv", nargs="?", const=str(REFERENCE_ROOT / "daily_data"), default=None,
                        help="import latest Amazon Now daily_data CSV snapshots")
    parser.add_argument("--capture-session", action="store_true",
                        help="launch Chrome to log in interactively and save session cookies")
    args = parser.parse_args()
    if args.capture_session:
        from amazon_now.cookies import capture_session
        capture_session(verify=True)
        return
    if args.from_daily_csv is not None:
        items = load_reference_items(args.from_daily_csv)
        stats = save_items(items, source_type="CSV_IMPORT", data_status="HISTORICAL")
    elif args.from_reference is not None:
        source_type = (
            "STATIC_SEED" if any(path.suffix.casefold() == ".json"
                                 for path in _reference_roots(args.from_reference))
            else "CSV_IMPORT"
        )
        items = load_reference_items(args.from_reference)
        stats = save_items(items, source_type=source_type, data_status="HISTORICAL")
    else:
        if not _load_cookies():
            print("amazon_cookie_pool.txt missing; capturing localized Hyderabad (500006) session...")
            from amazon_now.cookies import capture_cookie
            captured = capture_cookie()
            if captured:
                COOKIE_POOL_PATH.write_text(captured + "\n", encoding="utf-8")
        categories = load_categories()
        is_full = True
        if args.categories:
            wanted = {c.strip().casefold() for c in args.categories.split(",") if c.strip()}
            categories = [
                c for c in categories
                if c["name"].casefold() in wanted or str(c["node_id"]).casefold() in wanted
            ]
            if not categories:
                parser.error(f"No matching Amazon Now categories found for: {args.categories}")
            is_full = False
        if args.limit_categories is not None:
            if args.limit_categories < 1:
                parser.error("--limit-categories must be at least 1")
            categories = categories[:args.limit_categories]
            is_full = False
        stats = sync_live(categories, is_full_sync=is_full)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
