"""Sync JioMart Hyderabad (500006) grocery listings into DealNest."""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
import time
import urllib.parse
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
from db.upsert import expire_stale_listings, upsert_platform_items  # noqa: E402

JCP_BASE_URL = "https://store1.jiomartjcp.com"
JCP_PRODUCTS_URL = f"{JCP_BASE_URL}/ext/vertex/application/api/v1.0/products"
TREX_SEARCH_URL = "https://www.jiomart.com/trex/search"
JIOMART_WEB_URL = "https://www.jiomart.com"

LOCAL_STORE_ID = "3767"  # Hyderabad 500006 TZUM dark store
LOCATION = "Hyderabad (500006)"
PRIORITY_STORES = [
    "TUM6",  # Primary Hub
    "TZUM",  # Backup 1
    "TS34",  # Backup 2
    "TNA7", "TNA9", "FR71", "TA5M", "U12M", "T5BA", "2095", "TK6Z",
]

CATEGORIES_PATH = Path(__file__).resolve().parent / "categories.json"
COOKIE_PATH = Path(__file__).resolve().parent / "jiomart_cookie.txt"
REFERENCE_ROOT = Path("/Users/vamshij/Desktop/smartloots/A_SmartLoots/JIOMART_WEBSCRAPER")

REQUEST_TIMEOUT = 15
REQUEST_DELAY = (0.8, 1.8)

HYD_LOCATION_HEADER = json.dumps(
    {
        "country": "INDIA",
        "country_iso_code": "IN",
        "city": "HYDERABAD",
        "pincode": "500006",
        "state": "TELANGANA",
    },
    separators=(",", ":"),
)
HYD_GEOLOCATION_HEADER = json.dumps(
    {
        "latitude": "17.37817337282065",
        "longitude": "78.43775730389602",
        "polygon_ids": ["TZUM_QC_5f5573a7"],
    },
    separators=(",", ":"),
)

QUANTITY_TRAILING_RE = re.compile(
    r"(?:\s*(?::|[-–—,])\s*)?"
    r"(?P<quantity>\d+(?:[.,]\d+)?\s*(?:x\s*\d+(?:[.,]\d+)?\s*)?"
    r"(?:kgs?|kilograms?|gms?|grams?|g|ltr|litres?|liters?|l|ml|millilitres?|milliliters?|pcs?|pieces?|units?))\s*$",
    re.IGNORECASE,
)
QUANTITY_PAREN_RE = re.compile(
    r"\(\s*(?P<quantity>\d+(?:[.,]\d+)?\s*(?:x\s*\d+(?:[.,]\d+)?\s*)?"
    r"(?:kgs?|kilograms?|gms?|grams?|g|ltr|litres?|liters?|l|ml|millilitres?|milliliters?|pcs?|pieces?|units?))\s*\)\s*$",
    re.IGNORECASE,
)
QUANTITY_ANYWHERE_RE = re.compile(
    r"(?P<quantity>\d+(?:[.,]\d+)?\s*(?:x\s*\d+(?:[.,]\d+)?\s*)?"
    r"(?:kgs?|kilograms?|gms?|grams?|g|ltr|litres?|liters?|l|ml|millilitres?|milliliters?|pcs?|pieces?|units?))\b",
    re.IGNORECASE,
)


def load_categories() -> dict[str, list[dict[str, str]]]:
    data = json.loads(CATEGORIES_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("jcp") or not data.get("trex"):
        raise ValueError(f"Invalid JioMart categories configuration in {CATEGORIES_PATH}")
    return data


def _load_cookie() -> str:
    env_cookie = os.getenv("JIOMART_COOKIE", "").strip()
    if env_cookie:
        return env_cookie
    if COOKIE_PATH.is_file():
        text = COOKIE_PATH.read_text(encoding="utf-8").strip()
        if text:
            return text.splitlines()[0].strip()
    return ""


def _amount(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).replace("₹", "").replace("Rs.", "").replace(",", "").strip()
    if not text or text.upper() == "N/A":
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _normalize_quantity(raw: str) -> str:
    qty = " ".join(raw.split()).strip()
    qty = re.sub(r"\b(kgs?|kilograms?)\b", "kg", qty, flags=re.I)
    qty = re.sub(r"\b(gms?|grams?)\b", "g", qty, flags=re.I)
    qty = re.sub(r"\b(ltr|litres?|liters?)\b", "L", qty, flags=re.I)
    qty = re.sub(r"\b(millilitres?|milliliters?)\b", "ml", qty, flags=re.I)
    qty = re.sub(r"\b(pcs?|pieces?|units?)\b", "pcs", qty, flags=re.I)
    qty = re.sub(r"(?i)(\d)\s*(kg|g|ml|l|pcs)\b", r"\1 \2", qty)
    qty = re.sub(r"\b(\d+(?:\.\d+)?)\s+l\b", r"\1 L", qty)
    return qty.strip()


def _quantity_and_name(title: str, explicit_quantity: Any = None) -> tuple[str, str | None]:
    name = " ".join(str(title or "").replace("\u200b", "").split()).strip()
    name = re.sub(r"(?i)(?<=\s)[li](?=\s*(?:kg|g|ml|l)\b)", "1", name)

    explicit = " ".join(str(explicit_quantity or "").split()).strip()
    if "/" in explicit:
        explicit = ""
    quantity = _normalize_quantity(explicit) if explicit and explicit.upper() != "N/A" else None

    paren_match = QUANTITY_PAREN_RE.search(name)
    if paren_match:
        if quantity is None:
            quantity = _normalize_quantity(paren_match.group("quantity"))
        name = name[:paren_match.start()].rstrip(" :,-–—")

    trailing_match = QUANTITY_TRAILING_RE.search(name)
    if trailing_match:
        if quantity is None:
            quantity = _normalize_quantity(trailing_match.group("quantity"))
        name = name[:trailing_match.start()].rstrip(" :,-–—")

    if quantity is None:
        any_match = QUANTITY_ANYWHERE_RE.search(name)
        if any_match:
            quantity = _normalize_quantity(any_match.group("quantity"))

    return name, quantity


def _normalize_url(raw_url: Any, external_id: str) -> str:
    url = str(raw_url or "").strip()
    if not url or url.upper() == "N/A":
        return f"{JIOMART_WEB_URL}/search/{external_id}"
    if url.startswith("/"):
        return f"{JIOMART_WEB_URL}{url}"
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return f"{JIOMART_WEB_URL}/{url.lstrip('/')}"


def _availability(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return True
    text = str(value).strip().casefold()
    if text in {"out of stock", "out_of_stock", "unavailable", "false", "0", "no"}:
        return False
    if "schedule" in text:
        return False
    return True


def _build_item(
    uid: Any,
    title: Any,
    price: Any,
    mrp: Any,
    stock: Any,
    url: Any,
    image_url: Any,
    *,
    brand: Any = None,
    category: Any = None,
    quantity: Any = None,
) -> dict[str, Any] | None:
    external_id = str(uid or "").strip()
    name, parsed_quantity = _quantity_and_name(str(title or ""), quantity)
    selling = _amount(price)
    if not external_id or external_id.upper() == "N/A" or not name or selling is None or selling <= 0:
        return None
    retail = _amount(mrp)
    if retail is None or retail <= 0:
        retail = selling
    img = str(image_url or "").strip()
    if not img or img.upper() == "N/A":
        img = None
    brand_str = str(brand or "").strip()
    if not brand_str or brand_str.upper() == "N/A":
        brand_str = None
    return {
        "name": name,
        "quantity": parsed_quantity,
        "brand": brand_str,
        "category": str(category or "").strip() or None,
        "price": selling,
        "mrp": retail,
        "in_stock": _availability(stock),
        "url": _normalize_url(url, external_id),
        "image_url": img,
        "external_id": external_id,
    }


def _jcp_headers(cookie: str) -> dict[str, str]:
    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-encoding": "gzip, deflate",
        "accept-language": "en-US,en;q=0.9",
        "origin": JCP_BASE_URL,
        "referer": f"{JCP_BASE_URL}/",
        "user-agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
        ),
        "x-currency-code": "INR",
        "x-fp-sdk-version": "1.10.3-60",
        "x-geolocation": HYD_GEOLOCATION_HEADER,
        "x-location-detail": HYD_LOCATION_HEADER,
    }
    if cookie:
        headers["cookie"] = cookie
    auth_token = os.getenv("JIOMART_AUTH_TOKEN", "").strip()
    if auth_token:
        headers["authorization"] = auth_token if auth_token.lower().startswith("bearer ") else f"Bearer {auth_token}"
    fp_sig = os.getenv("JIOMART_FP_SIGNATURE", "").strip()
    if fp_sig:
        headers["x-fp-signature"] = fp_sig
    fp_date = os.getenv("JIOMART_FP_DATE", "").strip()
    if fp_date:
        headers["x-fp-date"] = fp_date
    return headers


def _trex_headers(cookie: str) -> dict[str, str]:
    headers = {
        "accept": "*/*",
        "accept-encoding": "gzip, deflate, br",
        "accept-language": "en-GB,en-US;q=0.9,en;q=0.8",
        "content-type": "application/json",
        "origin": JIOMART_WEB_URL,
        "referer": f"{JIOMART_WEB_URL}/",
        "user-agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
        ),
    }
    if cookie:
        headers["cookie"] = cookie
    return headers


def fetch_jcp_category(
    session: requests.Session,
    category: dict[str, str],
    cookie: str,
) -> tuple[list[dict[str, Any]], int | None, bool]:
    """Fetch one category from JCP quick-commerce API.

    Returns ``(items, last_http_status, auth_rejected)``.
    """
    headers = _jcp_headers(cookie)
    items: dict[str, dict[str, Any]] = {}
    page_number = 1
    last_status: int | None = None

    while True:
        filter_string = (
            f"department:groceries:::l1_category:{category['l1']}:::"
            f"l2_category:{category['l2']}:::journey:quickcommerce:::store_ids:{LOCAL_STORE_ID}"
        )
        encoded_filter = urllib.parse.quote(filter_string)
        url = (
            f"{JCP_PRODUCTS_URL}?"
            f"f={encoded_filter}&"
            f"page_id=%2A&"
            f"page_no={page_number}&"
            f"page_size=40&"
            f"page_type=number&"
            f"sort_on=popular"
        )
        response = None
        for attempt in range(2):
            try:
                response = session.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
                observed_at = datetime.utcnow()
                last_status = response.status_code
            except requests.RequestException as exc:
                print(f"  [JCP:{category['name']}] page {page_number} request error: {exc}")
                return list(items.values()), last_status, False
            if response.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                time.sleep(1.0)
                continue
            break

        if response.status_code in (401, 403):
            print(f"  [JCP:{category['name']}] page {page_number} HTTP {response.status_code} (auth/signature rejected)")
            return list(items.values()), response.status_code, True
        if response.status_code != 200:
            print(f"  [JCP:{category['name']}] page {page_number} HTTP {response.status_code}")
            return list(items.values()), response.status_code, False

        try:
            payload = response.json()
        except ValueError:
            print(f"  [JCP:{category['name']}] page {page_number} invalid JSON")
            return list(items.values()), response.status_code, False

        raw_items = payload.get("items") or []
        if not raw_items:
            break

        new_this_page = 0
        for raw in raw_items:
            uid = raw.get("uid")
            # Prefer the exact requested store's standard (unconditional) price.
            entries = raw.get("price_list") or []
            scoped = [entry for entry in entries
                      if str(entry.get("store_id")) == str(LOCAL_STORE_ID)
                      and entry.get("journey") == "quickcommerce"
                      and (entry.get("discount_meta") or {}).get("discount_price_type") == "standard"]
            if entries and len(scoped) != 1:
                continue  # conditional, another store, or ambiguous seller
            price_info = (scoped[0].get("price") if scoped else raw.get("price")) or {}
            effective = price_info.get("effective") or {}
            selling = effective.get("min")
            # A range minimum is not an exact variant selling price.
            if effective.get("max") is not None and _amount(effective["max"]) != _amount(selling):
                continue
            mrp = (price_info.get("marked") or {}).get("min")
            brand = (raw.get("brand") or {}).get("name")
            slug = raw.get("slug") or ""
            product_url = f"{JCP_BASE_URL}/product/{slug}" if slug else None
            medias = raw.get("medias") or []
            image_url = medias[0].get("url") if medias and isinstance(medias[0], dict) else None
            if not image_url:
                images = raw.get("images") or []
                image_url = images[0] if images else None
            variant_qty = raw.get("net_quantity") or raw.get("quantity")
            item = _build_item(
                uid,
                raw.get("name"),
                selling,
                mrp,
                bool(scoped[0].get("is_sellable", False)) if scoped else bool(raw.get("sellable", True)),
                product_url,
                image_url,
                brand=brand,
                category=category["name"],
                quantity=variant_qty,
            )
            if item and item["external_id"] not in items:
                item["observed_at"] = observed_at
                item["store_id"] = str(scoped[0]["store_id"]) if scoped else None
                item["location_verified"] = bool(scoped)
                items[item["external_id"]] = item
                new_this_page += 1

        if new_this_page == 0 or not (payload.get("page") or {}).get("has_next"):
            break
        page_number += 1
        time.sleep(random.uniform(*REQUEST_DELAY))

    return list(items.values()), last_status, False


def fetch_trex_category(
    session: requests.Session,
    category: dict[str, str],
    cookie: str,
) -> tuple[list[dict[str, Any]], int | None]:
    """Fetch one category from JioMart Trex search API (TUM6/TZUM fallback)."""
    headers = _trex_headers(cookie)
    items: dict[str, dict[str, Any]] = {}
    page_token: str | None = None
    consecutive_empty = 0
    last_status: int | None = None

    for page_no in range(1, 21):
        payload: dict[str, Any] = {
            "branch": "projects/sr-project-jiomart-jfront-prod/locations/global/catalogs/default_catalog/branches/0",
            "facetSpecs": [{"facetKey": {"key": "brands"}, "limit": 500, "excludedFilterKeys": ["brands"]}],
            "filter": (
                f'attributes.status:ANY("active") AND attributes.category_ids:ANY("{category["id"]}") '
                'AND (attributes.available_regions:ANY("TUM6", "PANINDIAGROCERIES")) '
                'AND (attributes.inv_stores_1p:ANY("ALL", "TZUM") OR '
                'attributes.inv_stores_3p:ANY("ALL", "groceries_zone_non-essential_services", '
                '"general_zone", "groceries_zone_essential_services"))'
            ),
            "orderBy": "attributes.popularity desc",
            "pageCategories": [str(category["id"])],
            "pageSize": 50,
            "userInfo": {"userId": os.getenv("JIOMART_USER_ID", "anonymous")},
            "variantRollupKeys": ["variantId"],
            "visitorId": os.getenv("JIOMART_VISITOR_ID", "anonymous-dealnest"),
        }
        if page_token:
            payload["pageToken"] = page_token

        try:
            response = session.post(TREX_SEARCH_URL, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
            observed_at = datetime.utcnow()
            last_status = response.status_code
        except requests.RequestException as exc:
            print(f"  [Trex:{category['name']}] page {page_no} request error: {exc}")
            break

        if response.status_code != 200:
            print(f"  [Trex:{category['name']}] page {page_no} HTTP {response.status_code}")
            break

        try:
            data = response.json()
        except ValueError:
            print(f"  [Trex:{category['name']}] page {page_no} invalid JSON")
            break

        results = data.get("results") or []
        if not results:
            break

        added_this_page = 0
        for result in results:
            product = result.get("product") or {}
            title = product.get("title")
            variants = product.get("variants") or [{}]
            first_variant = variants[0] if isinstance(variants[0], dict) else {}
            attributes = first_variant.get("attributes") or {}
            product_id = first_variant.get("id")
            brands = first_variant.get("brands") or []
            brand = brands[0] if brands else None
            stock_texts = (attributes.get("availability") or {}).get("text") or []
            stock_status = stock_texts[0] if stock_texts else "In Stock"
            if "schedule" in str(stock_status).lower():
                continue

            stores_list = (attributes.get("inv_stores_1p") or {}).get("text") or []
            if not any(store in stores_list for store in PRIORITY_STORES):
                continue

            buybox_data = (attributes.get("buybox_mrp") or {}).get("text") or []
            available_prices: dict[str, tuple[float, float | None]] = {}
            for entry in buybox_data:
                pieces = str(entry).split("|")
                store_code = pieces[0]
                if store_code in PRIORITY_STORES and len(pieces) >= 6:
                    selling = _amount(pieces[5])
                    mrp = _amount(pieces[4]) if len(pieces) > 4 else None
                    if selling is not None:
                        available_prices[store_code] = (selling, mrp)

            final_price = None
            final_mrp = None
            selected_store = None
            for store in PRIORITY_STORES:
                if store in available_prices:
                    final_price, final_mrp = available_prices[store]
                    selected_store = store
                    break

            image_url = product.get("image_url")
            if not image_url and product.get("images"):
                image_url = product["images"][0]
            elif not image_url and first_variant.get("images"):
                image_url = first_variant["images"][0]
            if isinstance(image_url, dict):
                image_url = image_url.get("uri") or image_url.get("url")

            raw_uri = first_variant.get("uri") or product.get("uri") or ""
            item = _build_item(
                product_id,
                title,
                final_price,
                final_mrp,
                stock_status,
                raw_uri,
                image_url,
                brand=brand,
                category=category["name"],
            )
            if item and item["external_id"] not in items:
                item["observed_at"] = observed_at
                item["store_id"] = selected_store
                item["location_verified"] = False  # zone fallback is not a verified 500006 store
                items[item["external_id"]] = item
                added_this_page += 1

        if added_this_page == 0:
            consecutive_empty += 1
        else:
            consecutive_empty = 0

        page_token = data.get("nextPageToken")
        if not page_token or consecutive_empty >= 5:
            break
        time.sleep(random.uniform(*REQUEST_DELAY))

    return list(items.values()), last_status


def _find_reference_csvs(reference: str | Path | None) -> list[Path]:
    root = Path(reference).expanduser() if reference else REFERENCE_ROOT
    if root.is_file():
        return [root]

    daily_dir = root / "daily_data"
    if daily_dir.is_dir():
        subdirs = sorted(
            (p for p in daily_dir.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for subdir in subdirs:
            csv_files = sorted(
                (p for p in subdir.glob("*.csv") if p.is_file() and p.stat().st_size > 150),
            )
            if csv_files:
                return csv_files

    all_cats_dir = root / "all_cats"
    if all_cats_dir.is_dir():
        csv_files = sorted(
            (p for p in all_cats_dir.glob("*/*.csv") if p.is_file() and p.stat().st_size > 150),
        )
        if csv_files:
            return csv_files

    raise FileNotFoundError(f"No populated JioMart CSV snapshots found under {root}")


def load_reference_items(reference: str | Path | None = None) -> list[dict[str, Any]]:
    paths = _find_reference_csvs(reference)
    items: dict[str, dict[str, Any]] = {}
    for path in paths:
        category_hint = path.stem.replace("A_jiomart_quick_", "")
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                item = _build_item(
                    row.get("Product ID") or row.get("product_id"),
                    row.get("Product Name") or row.get("name"),
                    row.get("Price (Rs.)") or row.get("price"),
                    row.get("MRP") or row.get("mrp"),
                    row.get("Stock Status") or row.get("stock_status"),
                    row.get("Product URL") or row.get("url"),
                    row.get("Image URL") or row.get("image_url"),
                    brand=row.get("Brand") or row.get("brand"),
                    category=category_hint,
                    quantity=row.get("Quantity") or row.get("quantity"),
                )
                if item:
                    items[item["external_id"]] = item
    if not items:
        raise ValueError(f"No valid JioMart items found in {len(paths)} reference CSV(s)")
    print(f"Loaded {len(items)} JioMart reference item(s) from {len(paths)} file(s) ({paths[0].parent.name}).")
    return list(items.values())


def save_items(items: list[dict[str, Any]], **upsert_kwargs) -> dict[str, int]:
    db = SessionLocal()
    try:
        return upsert_platform_items(
            db,
            platform_slug="jiomart",
            platform_name="JioMart",
            location=LOCATION,
            items=items,
            **upsert_kwargs,
        )
    finally:
        db.close()


def sync_live(
    limit_categories: int | None = None,
    categories: dict[str, list[dict[str, str]]] | None = None,
) -> dict[str, int]:
    is_full_run = limit_categories is None and categories is None
    categories = categories or load_categories()
    jcp_categories = categories["jcp"][:limit_categories] if limit_categories else categories["jcp"]
    trex_by_name = {cat["name"]: cat for cat in categories["trex"]}
    trex_categories = categories["trex"][:limit_categories] if limit_categories else categories["trex"]

    cookie = _load_cookie()
    seen_uids: set[str] = set()
    agg_stats = {"processed": 0, "created": 0, "updated": 0, "price_changes": 0, "skipped_stale": 0}
    jcp_rejected = False
    had_failures = False

    def _commit_batch(batch_items: list[dict[str, Any]], label: str) -> None:
        if not batch_items:
            return
        unique_batch: dict[str, dict[str, Any]] = {
            item["external_id"]: item for item in batch_items
        }
        st = save_items(list(unique_batch.values()))
        seen_uids.update(unique_batch.keys())
        agg_stats["processed"] = len(seen_uids)
        for k in ("created", "updated", "price_changes", "skipped_stale"):
            agg_stats[k] += st.get(k, 0)
        print(
            f"  [Commit:{label}] {len(unique_batch)} unique item(s) -> "
            f"created={st.get('created', 0)}, updated={st.get('updated', 0)}, "
            f"price_changes={st.get('price_changes', 0)}"
        )

    with requests.Session() as session:
        for index, category in enumerate(jcp_categories, 1):
            print(f"[{index}/{len(jcp_categories)}] Fetching JioMart JCP category: {category['name']}")
            records, status, rejected = fetch_jcp_category(session, category, cookie)
            print(f"  JCP HTTP={status}, parsed={len(records)} item(s)")
            if status not in (None, 200) or rejected:
                had_failures = True
            _commit_batch(records, category["name"])
            if rejected:
                jcp_rejected = True
                break
            if index < len(jcp_categories):
                time.sleep(random.uniform(*REQUEST_DELAY))

        if jcp_rejected:
            print("JCP rejected auth/signature; falling back to Trex search API...")
            fallback_list = []
            for cat in jcp_categories:
                if cat["name"] in trex_by_name:
                    fallback_list.append(trex_by_name[cat["name"]])
            if not fallback_list:
                fallback_list = trex_categories

            for index, category in enumerate(fallback_list, 1):
                print(f"[{index}/{len(fallback_list)}] Fetching JioMart Trex category: {category['name']}")
                records, status = fetch_trex_category(session, category, cookie)
                print(f"  Trex HTTP={status}, parsed={len(records)} item(s)")
                _commit_batch(records, f"trex:{category['name']}")
                if index < len(fallback_list):
                    time.sleep(random.uniform(*REQUEST_DELAY))

    if is_full_run and seen_uids:
        db = SessionLocal()
        try:
            expired = expire_stale_listings(
                db,
                "jiomart",
                location=LOCATION,
                active_uids=seen_uids if not had_failures else None,
            )
            print(f"Expired {expired} stale/unrefreshed JioMart listing(s) to HISTORICAL.")
        finally:
            db.close()

    return agg_stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limit-categories",
        type=int,
        default=None,
        help="fetch only the first N categories during live sync",
    )
    parser.add_argument(
        "--from-reference",
        nargs="?",
        const=str(REFERENCE_ROOT),
        default=None,
        help="import latest CSV snapshots from daily_data or all_cats",
    )
    args = parser.parse_args()

    if args.from_reference is not None:
        items = load_reference_items(args.from_reference)
        stats = save_items(items, source_type="CSV_IMPORT", data_status="HISTORICAL")
    else:
        if args.limit_categories is not None and args.limit_categories < 1:
            parser.error("--limit-categories must be at least 1")
        stats = sync_live(limit_categories=args.limit_categories)

    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
