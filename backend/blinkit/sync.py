"""Fetch Blinkit Hyderabad category listings and sync them to DealNest."""
from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import random
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

try:
    from curl_cffi import requests
except ImportError:  # Keep local imports usable until project requirements are installed.
    import requests
from dotenv import load_dotenv

REQUEST_ERRORS = tuple(
    err for err in (
        getattr(requests, "RequestException", None),
        getattr(requests, "RequestsError", None),
    )
    if err is not None
) or (Exception,)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / ".env")
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from db.database import SessionLocal  # noqa: E402
from db.upsert import _extract_name_quantity, expire_stale_listings, format_display_quantity, upsert_platform_items  # noqa: E402

BASE_URL = "https://blinkit.com"
LISTING_URL = f"{BASE_URL}/v1/layout/listing_widgets"
LATITUDE, LONGITUDE, PINCODE = "17.383259", "78.4385922", "500006"
LOCATION_POOL = [
    {"lat": "17.383259", "lon": "78.4385922"},
    {"lat": "17.360589", "lon": "78.474004"},
    {"lat": "17.412059", "lon": "78.411087"},
]
PAGE_SIZE, REQUEST_TIMEOUT, MAX_RETRIES = 70, 25, 3
COOKIE_POOL_PATH = Path(__file__).resolve().parent / "blinkit_cookie_pool.txt"
CATEGORIES_PATH = Path(__file__).resolve().parent / "categories.json"
REFERENCE_ROOT = Path("/Users/vamshij/Desktop/smartloots/A_SmartLoots/BL")
# Blinkit's web consumer client identifier, matching the reference scraper.
AUTH_KEY = "c761ec3633c22afad934fb17a66385c1c06c5472b4898b866b7306186d0bb477"
SCRAPERAPI_URL = "https://api.scraperapi.com"
SCRAPERAPI_KEY = os.getenv("SCRAPERAPI_KEY", "").strip()
QUANTITY_RE = re.compile(r"(?:\s*[-,:|–—]\s*)?(\d+(?:\.\d+)?\s*(?:x\s*\d+(?:\.\d+)?\s*)?(?:kg|kgs|g|gm|gms|grams?|l|ltr|litres?|liters?|ml|millilitres?|milliliters?|pcs?|pieces?|units?|pack))\s*$", re.I)


def load_categories() -> list[dict[str, str]]:
    values = json.loads(CATEGORIES_PATH.read_text(encoding="utf-8"))
    if not isinstance(values, list) or not values:
        raise ValueError(f"No Blinkit categories found in {CATEGORIES_PATH}")
    return values


def load_cookie_pool() -> list[str]:
    if not COOKIE_POOL_PATH.is_file():
        raise FileNotFoundError(f"Cookie pool missing: {COOKIE_POOL_PATH}; run python3 blinkit/cookies.py")
    cookies = [line.strip() for line in COOKIE_POOL_PATH.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    if not cookies:
        raise ValueError(f"Cookie pool is empty: {COOKIE_POOL_PATH}")
    return cookies


def build_headers(cookie: str, location: dict[str, str] | None = None) -> dict[str, str]:
    loc = location or {"lat": LATITUDE, "lon": LONGITUDE}
    return {
        "accept": "*/*",
        "accept-encoding": "gzip, deflate, br, zstd",
        "accept-language": "en-GB,en-US;q=0.9,en;q=0.8",
        "app_client": "consumer_web",
        "app_version": "1010101010",
        "auth_key": AUTH_KEY,
        "content-type": "application/json",
        "device_id": uuid.uuid4().hex[:16],
        "session_uuid": str(uuid.uuid4()),
        "lat": loc["lat"],
        "lon": loc["lon"],
        "origin": BASE_URL,
        "platform": "mobile_web",
        "referer": f"{BASE_URL}/",
        "rn_bundle_version": "1009003012",
        "sec-ch-ua": '"Google Chrome";v="149", "Chromium";v="149", "Not)A;Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36",
        "web_app_version": "1008010016",
        "x-age-consent-granted": "true",
        "cookie": cookie,
    }


def _text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("text") or value.get("value") or "").strip()
    return str(value or "").strip()


def _number(value: Any) -> float | None:
    try:
        number = float(_text(value).replace("₹", "").replace(",", "").strip())
        return number if number >= 0 else None
    except (TypeError, ValueError):
        return None


def _clean_name_quantity(title: str, raw_quantity: Any = None) -> tuple[str, str | None]:
    clean_name, normalized_qty = _extract_name_quantity(title, _text(raw_quantity))
    if not normalized_qty:
        fallback_qty = format_display_quantity(_text(raw_quantity))
        normalized_qty = fallback_qty
    return clean_name or " ".join(str(title or "").split()).strip(" -,:|–—"), normalized_qty or None


def _merchant_id(node: dict[str, Any], cart_item: dict[str, Any]) -> str | None:
    mid = node.get("merchant_id") or cart_item.get("merchant_id")
    if mid:
        return str(mid).strip()
    deeplink = ((node.get("click_action") or {}).get("blinkit_deeplink") or {}).get("url") or ""
    m = re.search(r"[?&]merchant_id=(\d+)", str(deeplink))
    return m.group(1) if m else None


def _parse_product_node(
    node: dict[str, Any],
    *,
    category: str | None = None,
    fallback_brand: str | None = None,
    fallback_title: str = "",
    fallback_image: str | None = None,
    fallback_store_id: str | None = None,
) -> dict[str, Any] | None:
    common = ((node.get("tracking") or {}).get("common_attributes") or {})
    cart_item = (
        ((node.get("atc_action") or {}).get("add_to_cart") or {}).get("cart_item")
        or ((node.get("rfc_action") or {}).get("remove_from_cart") or {}).get("cart_item")
        or {}
    )
    external_id = common.get("product_id") or node.get("product_id") or (node.get("identity") or {}).get("id") or cart_item.get("product_id")
    if not external_id or str(external_id) == "N/A":
        return None
    title = (
        _text(common.get("name"))
        or _text(node.get("name"))
        or _text(node.get("display_name"))
        or _text(cart_item.get("display_name") or cart_item.get("product_name"))
        or fallback_title
    )
    if not title:
        return None
    structured_qty = (
        node.get("quantity")
        or node.get("unit")
        or node.get("pack_size")
        or _text(node.get("variant"))
        or _text(cart_item.get("unit"))
    )
    name, quantity = _clean_name_quantity(title, structured_qty)
    price = _number(common.get("price"))
    if price is None:
        price = _number(node.get("normal_price"))
    if price is None:
        price = _number(cart_item.get("price"))
    mrp = _number(common.get("mrp"))
    if mrp is None:
        mrp = _number(node.get("mrp"))
    if mrp is None:
        mrp = _number(cart_item.get("mrp"))
    if price is None or price <= 0:
        return None
    if mrp is None or mrp <= 0:
        mrp = price
    image = _text(node.get("image_url") or node.get("image") or cart_item.get("image_url"))
    if image.startswith("//"):
        image = "https:" + image
    if not image.startswith(("http://", "https://")):
        image = fallback_image
    relative_url = _text(node.get("url") or node.get("absolute_url"))
    url = BASE_URL + relative_url if relative_url.startswith("/") else relative_url
    if not url or not re.search(r"/prid/" + re.escape(str(external_id)) + r"/?$", url.split("?")[0]):
        url = f"{BASE_URL}/prn/x/prid/{external_id}"
    availability = " ".join(str(x) for x in (node.get("availability"), common.get("availability")) if x is not None).casefold()
    inv_raw = node.get("inventory")
    if inv_raw is None:
        inv_raw = cart_item.get("inventory")
    try:
        inv_ok = inv_raw is None or float(inv_raw) > 0
    except (TypeError, ValueError):
        inv_ok = True
    product_state = str(node.get("product_state") or "").strip().casefold()
    in_stock = (
        node.get("is_sold_out") is not True
        and product_state not in {"out_of_stock", "unavailable", "sold_out"}
        and inv_ok
        and not any(flag in availability for flag in ("out of stock", "unavailable", '"false"', '"0"'))
    )
    brand = _text(common.get("brand")) or _text(node.get("brand_name")) or _text(cart_item.get("brand")) or fallback_brand
    store_id = _merchant_id(node, cart_item) or fallback_store_id
    return {
        "name": name, "quantity": quantity,
        "brand": brand,
        "category": category,
        "price": price, "mrp": mrp,
        "in_stock": in_stock,
        "url": url, "image_url": image, "external_id": str(external_id),
        "store_id": store_id,
        "location_verified": bool(store_id),
    }


def parse_snippets(snippets: list[dict[str, Any]], category: str | None = None) -> list[dict[str, Any]]:
    parsed = []
    seen_ids: set[str] = set()
    for snippet in snippets:
        if not isinstance(snippet, dict) or snippet.get("widget_type") != "product_card_snippet_type_2":
            continue
        node = snippet.get("data") or {}
        if not isinstance(node, dict):
            continue
        node = node.get("product") or node
        if not isinstance(node, dict):
            continue
        primary = _parse_product_node(node, category=category)
        if primary and primary["external_id"] not in seen_ids:
            seen_ids.add(primary["external_id"])
            parsed.append(primary)
        for v_entry in node.get("variant_list") or []:
            v_node = v_entry.get("data") if isinstance(v_entry, dict) and isinstance(v_entry.get("data"), dict) else v_entry
            if not isinstance(v_node, dict):
                continue
            v_item = _parse_product_node(
                v_node,
                category=category,
                fallback_brand=(primary or {}).get("brand"),
                fallback_title=(primary or {}).get("name") or "",
                fallback_image=(primary or {}).get("image_url"),
                fallback_store_id=(primary or {}).get("store_id"),
            )
            if v_item and v_item["external_id"] not in seen_ids:
                seen_ids.add(v_item["external_id"])
                parsed.append(v_item)
    return parsed


def _request_page_with_cursor(
    session: requests.Session, category: dict[str, str], page: int,
    cookies: list[str], *, next_url: str | None = None,
) -> tuple[list[dict[str, Any]], int, str | None, int]:
    offset = (page - 1) * PAGE_SIZE
    params = None if next_url else {
        "offset": offset, "limit": PAGE_SIZE, "exclude_combos": "false",
        "l0_cat": category["l0_cat"], "l1_cat": category["l1_cat"],
        "last_snippet_type": "product_card_snippet_type_2", "last_widget_type": "product_container",
        "oos_visibility": "true", "page_index": page - 1,
        "total_entities_processed": offset, "total_pagination_items": 217,
    }
    target_endpoint = f"{BASE_URL}{next_url}" if (next_url and next_url.startswith("/")) else (next_url or LISTING_URL)
    payload = {"layout_views": ["list", "grid"], "page_context": {
        "page_name": "product_listing", "category_id": str(category["l1_cat"]),
    }}
    last_status = 0
    for attempt in range(MAX_RETRIES + 1):
        try:
            time.sleep(random.uniform(0.35, 0.75))
            cookie = random.choice(cookies)
            request_options: dict[str, Any] = {
                "headers": build_headers(cookie),
                "json": payload,
                "timeout": REQUEST_TIMEOUT,
            }
            if params is not None:
                request_options["params"] = params
            if requests.__name__.startswith("curl_cffi"):
                request_options["impersonate"] = "chrome"
            response = session.post(target_endpoint, **request_options)
            last_status = response.status_code
            if last_status == 200:
                try:
                    data = response.json()
                except ValueError:
                    return [], 0, None, last_status
                resp_obj = data.get("response") or {}
                snippets = resp_obj.get("snippets") or []
                cursor = (resp_obj.get("pagination") or {}).get("next_url")
                observed = datetime.utcnow()
                parsed_items = [
                    dict(item, observed_at=observed)
                    for item in parse_snippets(snippets, category=category["name"])
                ]
                return parsed_items, len(snippets), cursor, last_status
            if last_status in (403, 429) and attempt < MAX_RETRIES:
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = min(float(retry_after), 30) if retry_after else min(2 ** attempt + random.random(), 12)
                except ValueError:
                    delay = min(2 ** attempt + random.random(), 12)
                print(f"  HTTP {last_status}; rotating cookie and retrying in {delay:.1f}s")
                time.sleep(delay)
                continue
            if last_status == 403 and SCRAPERAPI_KEY:
                target_url = target_endpoint if params is None else f"{LISTING_URL}?{urlencode(params)}"
                fallback_options = {
                    "params": {"api_key": SCRAPERAPI_KEY, "url": target_url, "keep_headers": "true"},
                    "headers": request_options["headers"], "json": payload,
                    "timeout": REQUEST_TIMEOUT,
                }
                if requests.__name__.startswith("curl_cffi"):
                    fallback_options["impersonate"] = "chrome"
                print(f"  Direct HTTP 403; retrying through ScraperAPI for {category['name']} page {page}.")
                response = session.post(SCRAPERAPI_URL, **fallback_options)
                last_status = response.status_code
                if last_status == 200:
                    try:
                        data = response.json()
                    except ValueError:
                        return [], 0, None, last_status
                    resp_obj = data.get("response") or {}
                    snippets = resp_obj.get("snippets") or []
                    cursor = (resp_obj.get("pagination") or {}).get("next_url")
                    observed = datetime.utcnow()
                    parsed_items = [
                        dict(item, observed_at=observed)
                        for item in parse_snippets(snippets, category=category["name"])
                    ]
                    return parsed_items, len(snippets), cursor, last_status
            if last_status not in (401, 403, 429) and last_status < 500:
                return [], 0, None, last_status
        except REQUEST_ERRORS as exc:
            if attempt == MAX_RETRIES:
                print(f"  Request failed after retries: {exc}")
                return [], 0, None, last_status
            time.sleep(min(2 ** attempt + random.random(), 12))
    return [], 0, None, last_status


def request_page(session: requests.Session, category: dict[str, str], page: int,
                 cookies: list[str]) -> tuple[list[dict[str, Any]], int, int]:
    items, snippet_count, _, status = _request_page_with_cursor(session, category, page, cookies)
    return items, snippet_count, status


def fetch_category_with_status(
    session: requests.Session, category: dict[str, str], cookies: list[str]
) -> tuple[list[dict[str, Any]], int]:
    unique: dict[str, dict[str, Any]] = {}
    page = 1
    next_url: str | None = None
    last_status = 0
    seen_cursors: set[str] = set()
    while page <= 25:
        items, snippet_count, cursor, status = _request_page_with_cursor(
            session, category, page, cookies, next_url=next_url
        )
        last_status = status
        if status != 200:
            print(f"  {category['name']} page {page}: HTTP {status or 'request error'}; category stopped")
            break
        if snippet_count == 0 or not items:
            break
        added = 0
        for item in items:
            if item["external_id"] not in unique:
                added += 1
            unique[item["external_id"]] = item
        if added == 0 or not cursor or cursor in seen_cursors:
            break
        seen_cursors.add(cursor)
        next_url = cursor
        page += 1
    return list(unique.values()), last_status


def fetch_category(session: requests.Session, category: dict[str, str], cookies: list[str]) -> list[dict[str, Any]]:
    items, _ = fetch_category_with_status(session, category, cookies)
    return items


def sync_categories_playwright(
    categories: list[dict[str, str]],
    *,
    headless: bool = False,
    target_categories: int | None = None,
) -> dict[str, Any]:
    """Capture live Blinkit v1/layout/listing_widgets JSON via real Chrome persistent context."""
    from playwright.sync_api import sync_playwright

    records: dict[str, dict[str, Any]] = {}
    statuses: list[int] = []
    populated_categories = 0
    max_attempts = (
        min(len(categories), max(target_categories * 3, target_categories + 5))
        if target_categories is not None
        else len(categories)
    )
    profile_dir = BACKEND_ROOT / ".chrome_profile" / "blinkit"
    profile_dir.mkdir(parents=True, exist_ok=True)

    def _on_response(response) -> None:
        if "listing_widgets" not in response.url:
            return
        statuses.append(response.status)
        print(f"  [Blinkit Chrome] API {response.status}: {response.url[:100]}")
        if response.status != 200:
            return
        try:
            data = response.json()
            snippets = (data.get("response") or {}).get("snippets") or []
            for item in parse_snippets(snippets):
                item["observed_at"] = datetime.utcnow()
                records[item["external_id"]] = item
        except Exception:
            pass

    with sync_playwright() as p:
        launch_args = ["--disable-blink-features=AutomationControlled"]
        if not headless:
            launch_args.append("--window-position=-32000,-32000")
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            channel="chrome",
            headless=headless,
            args=launch_args,
            viewport={"width": 1280, "height": 800},
            geolocation={"latitude": float(LATITUDE), "longitude": float(LONGITUDE), "accuracy": 100},
            permissions=["geolocation"],
        )
        try:
            context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            context.grant_permissions(["geolocation"], origin=BASE_URL)
            context.add_cookies([
                {"name": "gr_1_lat", "value": LATITUDE, "domain": ".blinkit.com", "path": "/"},
                {"name": "gr_1_lon", "value": LONGITUDE, "domain": ".blinkit.com", "path": "/"},
                {"name": "gr_1_locality", "value": "Hyderabad", "domain": ".blinkit.com", "path": "/"},
            ])
            page = context.pages[0] if context.pages else context.new_page()
            if not headless:
                try:
                    cdp = context.new_cdp_session(page)
                    win = cdp.send("Browser.getWindowForTarget")
                    cdp.send("Browser.setWindowBounds", {"windowId": win["windowId"], "bounds": {"windowState": "minimized"}})
                except Exception:
                    pass
            page.on("response", _on_response)

            page.goto(f"{BASE_URL}/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)

            for index, category in enumerate(categories[:max_attempts], 1):
                slug = category["name"].replace("_", "-")
                cat_url = f"{BASE_URL}/cn/{slug}/cid/{category['l0_cat']}/{category['l1_cat']}"
                print(f"[{index}/{max_attempts}] Chrome Blinkit category: {category['name']}")
                before = len(records)
                try:
                    page.goto(cat_url, wait_until="domcontentloaded", timeout=25000)
                    page.wait_for_timeout(3000)
                    page.mouse.wheel(0, 1200)
                    page.wait_for_timeout(2000)
                except Exception as exc:
                    print(f"  [Blinkit Chrome] {category['name']}: {exc}")
                captured = len(records) - before
                print(f"  Captured {captured} new item(s) (statuses={statuses})")
                if captured > 0:
                    populated_categories += 1
                    if target_categories is not None and populated_categories >= target_categories:
                        break
                else:
                    print(f"  Warning: {category['name']} returned 0 items; continuing to next category.")
        finally:
            context.close()

    items = list(records.values())
    if not items:
        if 403 in statuses or 401 in statuses:
            raise RuntimeError(f"Blinkit Chrome received HTTP {statuses[-1]}")
        return {
            "processed": 0, "created": 0, "updated": 0, "price_changes": 0,
            "populated_categories": 0, "mode": "Chrome fallback",
        }
    db = SessionLocal()
    try:
        stats = upsert_platform_items(
            db,
            platform_slug="blinkit",
            platform_name="Blinkit",
            location=f"Hyderabad ({PINCODE})",
            items=items,
        )
        stats["populated_categories"] = populated_categories
        stats["mode"] = "Chrome fallback"
        print(
            f"Saved {stats['processed']} item(s): {stats['created']} created, "
            f"{stats['updated']} updated, {stats['price_changes']} price history record(s)."
        )
        return stats
    finally:
        db.close()


def sync_categories(
    categories: list[dict[str, str]],
    cookies: list[str],
    *,
    target_categories: int | None = None,
    expire_stale: bool = False,
) -> dict[str, Any]:
    seen_uids: set[str] = set()
    agg_stats: dict[str, Any] = {
        "processed": 0, "created": 0, "updated": 0, "price_changes": 0, "skipped_stale": 0,
    }
    populated_categories = 0
    statuses: list[int] = []
    had_failures = False
    max_attempts = (
        min(len(categories), max(target_categories * 3, target_categories + 5))
        if target_categories is not None
        else len(categories)
    )
    session_kwargs = {"impersonate": "chrome"} if requests.__name__.startswith("curl_cffi") else {}
    with requests.Session(**session_kwargs) as session:
        for index, category in enumerate(categories[:max_attempts], 1):
            print(f"[{index}/{max_attempts}] Fetching Blinkit category: {category['name']}")
            items, status = fetch_category_with_status(session, category, cookies)
            statuses.append(status)
            if status not in (0, 200):
                had_failures = True
            unique_cat = {item["external_id"]: item for item in items}
            if unique_cat:
                populated_categories += 1
                db = SessionLocal()
                try:
                    st = upsert_platform_items(
                        db,
                        platform_slug="blinkit",
                        platform_name="Blinkit",
                        location=f"Hyderabad ({PINCODE})",
                        items=list(unique_cat.values()),
                    )
                finally:
                    db.close()
                seen_uids.update(unique_cat.keys())
                agg_stats["processed"] = len(seen_uids)
                for k in ("created", "updated", "price_changes", "skipped_stale"):
                    agg_stats[k] += st.get(k, 0)
                print(
                    f"  Parsed & committed {len(unique_cat)} unique item(s) -> "
                    f"created={st.get('created', 0)}, updated={st.get('updated', 0)}, "
                    f"price_changes={st.get('price_changes', 0)}"
                )
                if target_categories is not None and populated_categories >= target_categories:
                    break
            else:
                print(f"  Warning: {category['name']} returned 0 items; continuing to next category.")
            if index < max_attempts:
                time.sleep(0.5 + random.uniform(0.15, 0.4))

    if not seen_uids:
        return {
            "processed": 0, "created": 0, "updated": 0, "price_changes": 0,
            "populated_categories": 0,
            "blocked": any(st in (401, 403) for st in statuses),
            "mode": "curl_cffi",
        }

    if expire_stale:
        db = SessionLocal()
        try:
            expired = expire_stale_listings(
                db,
                "blinkit",
                location=f"Hyderabad ({PINCODE})",
                active_uids=seen_uids if not had_failures else None,
            )
            print(f"Expired {expired} stale/unrefreshed Blinkit listing(s) to HISTORICAL.")
        finally:
            db.close()

    agg_stats["populated_categories"] = populated_categories
    agg_stats["blocked"] = False
    agg_stats["mode"] = "curl_cffi"
    print(
        f"Saved {agg_stats['processed']} item(s): {agg_stats['created']} created, "
        f"{agg_stats['updated']} updated, {agg_stats['price_changes']} price history record(s)."
    )
    return agg_stats


def sync_live(
    categories: list[dict[str, str]],
    *,
    target_categories: int | None = None,
    expire_stale: bool = False,
) -> dict[str, Any]:
    """Fetch Blinkit live via curl_cffi (impersonate='chrome'), falling back to real Chrome on 403."""
    try:
        cookies = load_cookie_pool()
        print(f"Loaded {len(cookies)} cookie session(s); fetching Blinkit via curl_cffi...")
        stats = sync_categories(
            categories, cookies, target_categories=target_categories, expire_stale=expire_stale
        )
        if stats.get("processed", 0) > 0:
            return stats
        if not stats.get("blocked"):
            return stats
        print("Blinkit curl_cffi received HTTP 403/401; falling back to Chrome persistent context...")
    except (FileNotFoundError, ValueError) as exc:
        print(f"Blinkit cookie pool unavailable ({exc}); falling back to Chrome persistent context...")
    return sync_categories_playwright(categories, headless=False, target_categories=target_categories)


def items_from_json(path: str | Path) -> list[dict[str, Any]]:
    """Convert the shared reference JSON catalog format to upsert records."""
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
            name, quantity = name.strip(), " ".join(quantity.split())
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
        stats = upsert_platform_items(db, platform_slug="blinkit", platform_name="Blinkit",
                                      location=f"Hyderabad ({PINCODE})", items=items)
        return stats
    finally:
        db.close()


def _parse_image_field(raw: Any) -> str | None:
    text = str(raw or "").strip()
    if not text or text == "N/A":
        return None
    if text.startswith("{") and "url" in text:
        try:
            parsed = ast.literal_eval(text)
            if isinstance(parsed, dict):
                text = str(parsed.get("url") or "").strip()
        except (ValueError, SyntaxError):
            pass
    if text.startswith("//"):
        text = "https:" + text
    return text if text.startswith(("http://", "https://")) else None


def sync_daily_csvs(reference: str | Path | None = None, **upsert_kwargs) -> dict[str, int]:
    root = Path(reference).expanduser() if reference else REFERENCE_ROOT
    daily_dir = root / "daily_data" if (root / "daily_data").is_dir() else root
    subdirs = sorted(
        (p for p in daily_dir.iterdir() if p.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    csv_files: list[Path] = []
    for subdir in subdirs:
        found = sorted(p for p in subdir.glob("*.csv") if p.is_file() and p.stat().st_size > 100)
        if found:
            csv_files = found
            break
    if not csv_files:
        raise FileNotFoundError(f"No Blinkit daily_data CSV snapshots found under {root}")

    items: dict[str, dict[str, Any]] = {}
    for path in csv_files:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                external_id = str(row.get("Product_ID") or "").strip()
                title = str(row.get("Description") or "").strip()
                price = _number(row.get("Selling_Price"))
                mrp = _number(row.get("MRP"))
                if not external_id or external_id == "N/A" or not title or price is None or price <= 0:
                    continue
                name, quantity = _clean_name_quantity(title, row.get("Quantity") or row.get("Weight"))
                items[external_id] = {
                    "name": name or title,
                    "quantity": quantity,
                    "brand": str(row.get("Brand") or "").strip() or None,
                    "category": str(row.get("Category") or "").strip() or None,
                    "price": price,
                    "mrp": mrp if mrp and mrp > 0 else price,
                    "in_stock": True,
                    "url": f"{BASE_URL}/prn/x/prid/{external_id}",
                    "image_url": _parse_image_field(row.get("Image_URL")),
                    "external_id": external_id,
                }
    print(f"Loaded {len(items)} Blinkit item(s) from {len(csv_files)} CSV(s) ({csv_files[0].parent.name}).")
    db = SessionLocal()
    try:
        upsert_kwargs.setdefault("source_type", "CSV_IMPORT")
        upsert_kwargs.setdefault("data_status", "HISTORICAL")
        return upsert_platform_items(
            db,
            platform_slug="blinkit",
            platform_name="Blinkit",
            location=f"Hyderabad ({PINCODE})",
            items=list(items.values()),
            **upsert_kwargs,
        )
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit-categories", type=int, default=None,
                        help="sync only the first N categories (default: all)")
    parser.add_argument("--categories", type=str, default=None,
                        help="comma-separated Blinkit category names to sync")
    parser.add_argument("--from-json", type=Path, help="Import a catalog JSON instead of fetching live categories")
    parser.add_argument(
        "--from-daily-csv",
        nargs="?",
        const=str(REFERENCE_ROOT / "daily_data"),
        default=None,
        help="import latest Blinkit daily_data CSV snapshots",
    )
    args = parser.parse_args()
    if args.from_daily_csv is not None:
        stats = sync_daily_csvs(args.from_daily_csv)
        print(json.dumps(stats, sort_keys=True))
        return
    if args.from_json:
        stats = sync_json(args.from_json)
        print(f"Blinkit JSON import complete: {stats['processed']} processed, {stats['created']} listings created, "
              f"{stats['updated']} updated, {stats['price_changes']} history record(s) written.")
        return
    categories = load_categories()
    if args.categories:
        wanted = {c.strip().lower() for c in args.categories.split(",") if c.strip()}
        categories = [c for c in categories if c["name"].lower() in wanted]
    if args.limit_categories is not None and args.limit_categories < 1:
        parser.error("--limit-categories must be at least 1")
    is_full = args.limit_categories is None and args.categories is None
    stats = sync_live(categories, target_categories=args.limit_categories, expire_stale=is_full)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
