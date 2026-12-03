"""Concurrent BigBasket Matrix API scraper and DealNest database sync."""

import os
import argparse
import csv
import json
import random
import re
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from sqlalchemy import case, func

BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / ".env")
sys.path.insert(0, str(BACKEND_ROOT))

from db.database import SessionLocal  # noqa: E402
from db.models import Product, StoreListing  # noqa: E402
from db.upsert import expire_stale_listings, upsert_platform_items  # noqa: E402


BASE_URL = "https://www.bigbasket.com"
MATRIX_URL = f"{BASE_URL}/listing-svc/v2/products"
REFERENCE_ROOT = Path("/Users/vamshij/Desktop/smartloots/A_SmartLoots/Bb")
_URL_QTY_RE = re.compile(
    r"(?:^|[-/])(\d+(?:[.-]\d+)?-(?:kg|kgs|g|gm|gms|l|ltr|ml|pc|pcs|pack)|pack-of-\d+)(?:-|/|$)",
    re.IGNORECASE,
)
CORE_CATEGORIES = [
    "fruits-vegetables",
    "bakery-cakes-dairy",
    "beverages",
    "eggs-meat-fish",
    "foodgrains-oil-masala",
    "snacks-branded-foods",
]
OVERSIZED_PAGE_CAPS = {
    "cleaning-household": 25,
    "beauty-hygiene": 25,
    "gourmet-world-food": 25,
}
ALL_CATEGORIES = [
    *CORE_CATEGORIES,
    "cleaning-household",
    "beauty-hygiene",
    "gourmet-world-food",
    "baby-care",
    "kitchen-garden-pets",
    "paan-corner",
    "electronics",
    "fashion",
]
CATEGORIES = list(CORE_CATEGORIES)
MAX_WORKERS = 15
REQUEST_TIMEOUT = 30
SCRAPER_API_URL = "https://api.scraperapi.com/"
SCRAPER_API_KEY = os.getenv("SCRAPERAPI_KEY") or os.getenv("SCRAPER_API_KEY", "")
COOKIE_LOCK = threading.Lock()
DB_LOCK = threading.Lock()
_cookie_index = 0


def load_cookies() -> list[str]:
    pool_path = Path(__file__).resolve().parent / "bb_cookie_pool.txt"
    if not pool_path.is_file():
        raise FileNotFoundError(
            f"Cookie pool not found at {pool_path}. Run bigbasket/cookies.py first."
        )
    cookies = [line.strip() for line in pool_path.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    if not cookies:
        raise ValueError(f"No cookies found in {pool_path}")
    print(f"Loaded {len(cookies)} BigBasket session cookie(s) from {pool_path}.")
    return cookies


def next_cookie(cookies: list[str]) -> str:
    global _cookie_index
    with COOKIE_LOCK:
        cookie = cookies[_cookie_index % len(cookies)]
        _cookie_index += 1
        return cookie


def request_headers(cookie: str) -> dict[str, str]:
    is_bbnow = "xentrycontext=bbnow" in cookie.lower()
    if "_bb_pin_code=" not in cookie:
        cookie = f"{cookie}; _bb_pin_code=500028; xentrycontext=bbnow; xentrycontextid=10"
        is_bbnow = True
    return {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "accept": "application/json, text/plain, */*",
        "x-channel": "BB-WEB",
        "x-entry-context-id": "10" if is_bbnow else "100",
        "x-entry-context": "bbnow" if is_bbnow else "bb-b2c",
        "osmos-enabled": "true",
        "cookie": cookie,
    }


def fetch_page(category: str, page_number: int, cookies: list[str], retries: int = 3):
    params = {"type": "pc", "slug": category, "page": page_number}
    last_error = None
    for attempt in range(retries + 1):
        headers = request_headers(next_cookie(cookies))
        try:
            response = requests.get(
                MATRIX_URL, params=params,
                headers=headers, timeout=REQUEST_TIMEOUT,
            )
            if response.status_code in (401, 403):
                body_preview = (response.text or "")[:200]
                is_akamai = "edgesuite.net" in body_preview or "Access Denied" in body_preview or "akamai" in str(response.headers).lower()
                print(
                    f"   Block detected for {category} page {page_number}: HTTP {response.status_code}"
                    + (" (Akamai Access Denied)" if is_akamai else "")
                    + "; stopping without retries."
                )
                return None
            if response.status_code == 429:
                last_error = requests.HTTPError("HTTP 429")
                if attempt < retries:
                    time.sleep(4)
                    continue
                break
            content_type = (response.headers.get("content-type") or "").lower()
            if "html" in content_type or "Access Denied" in (response.text or "")[:200]:
                print(f"   Received HTML/block page instead of JSON for {category} page {page_number}; stopping.")
                return None
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(4 if getattr(getattr(exc, "response", None), "status_code", None) == 429
                           else min(2 ** attempt, 4))
    print(f"   Request failed for {category} page {page_number}: {last_error}")
    return None


def product_info(data):
    if not isinstance(data, dict):
        return {}
    tabs = data.get("tabs") or []
    if not tabs or not isinstance(tabs[0], dict):
        return {}
    info = tabs[0].get("product_info")
    return info if isinstance(info, dict) else {}


def _parse_single_product(item: dict, *, category: str | None = None, store_id: str | None = None,
                          observed_at: datetime | None = None, fallback_brand: str = "",
                          fallback_image: str = "") -> dict | None:
    if not isinstance(item, dict):
        return None
    product_id = str(item.get("id", "")).strip()
    description = item.get("desc", "") or ""
    brand_data = item.get("brand") or {}
    brand = brand_data.get("name", "") if isinstance(brand_data, dict) else ""
    brand = brand or fallback_brand
    relative_url = item.get("absolute_url", "") or ""
    full_url = f"{BASE_URL}{relative_url}" if relative_url.startswith("/") else relative_url
    pricing = item.get("pricing") or {}
    discount_data = pricing.get("discount") or {}
    prim_price = discount_data.get("prim_price") or {}
    try:
        mrp = float(discount_data.get("mrp") or 0.0)
        selling_price = float(prim_price.get("sp") or 0.0)
    except (TypeError, ValueError):
        return None
    images = item.get("images") or []
    image_url = ""
    if images and isinstance(images[0], dict):
        image_url = images[0].get("l") or images[0].get("m") or images[0].get("url", "")
    image_url = image_url or fallback_image
    quantity = item.get("quantity") or item.get("weight") or item.get("w") or item.get("pack_desc") or ""
    if isinstance(quantity, dict):
        amount = quantity.get("value") or quantity.get("amount") or ""
        unit = quantity.get("unit") or ""
        quantity = f"{amount} {unit}".strip()
    if not quantity:
        quantity = _quantity_from_url(full_url) or ""
    if mrp <= 0:
        mrp = selling_price
    availability = item.get("availability") or {}
    avail_status = availability.get("avail_status", "001") if isinstance(availability, dict) else "001"
    not_for_sale = bool(availability.get("not_for_sale", False)) if isinstance(availability, dict) else False
    if not product_id or not full_url or selling_price <= 0:
        return None
    return {
        "product_id": product_id,
        "description": description,
        "quantity": str(quantity),
        "brand": brand,
        "category": category,
        "url": full_url,
        "mrp": mrp,
        "selling_price": selling_price,
        "image_url": image_url,
        "in_stock": (avail_status == "001") and not not_for_sale,
        "store_id": store_id,
        "observed_at": observed_at,
    }


def extract_products(data, *, category: str | None = None, store_id: str | None = None,
                     observed_at: datetime | None = None) -> list[dict]:
    info = product_info(data)
    products = info.get("products") or []
    extracted = []
    for item in products:
        if not isinstance(item, dict):
            continue
        parsed = _parse_single_product(item, category=category, store_id=store_id, observed_at=observed_at)
        if parsed:
            extracted.append(parsed)
        parent_brand = (item.get("brand") or {}).get("name", "") if isinstance(item.get("brand"), dict) else ""
        parent_imgs = item.get("images") or []
        parent_img = (parent_imgs[0].get("l") or parent_imgs[0].get("m") or parent_imgs[0].get("url", "")) if parent_imgs and isinstance(parent_imgs[0], dict) else ""
        for child in item.get("children") or []:
            child_parsed = _parse_single_product(
                child,
                category=category,
                store_id=store_id,
                observed_at=observed_at,
                fallback_brand=parent_brand,
                fallback_image=parent_img,
            )
            if child_parsed:
                extracted.append(child_parsed)
    return extracted


def discover(cookies: list[str]) -> tuple[list[dict], list[tuple[str, int]]]:
    print(f"Phase 1 Discovery: fetching page 1 for {len(CATEGORIES)} categories...")
    all_products: list[dict] = []
    tasks: list[tuple[str, int]] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(fetch_page, cat, 1, cookies): cat for cat in CATEGORIES}
        for future in as_completed(futures):
            category = futures[future]
            data = future.result()
            if data is None:
                continue
            all_products.extend(extract_products(data))
            info = product_info(data)
            pages = info.get("number_of_pages", 1)
            try:
                pages = int(pages or 1)
            except (TypeError, ValueError):
                pages = 1
            tasks.extend((category, page) for page in range(2, max(1, pages) + 1))
            print(f"   {category}: {len(info.get('products') or [])} on page 1; {pages} page(s)")
    random.shuffle(tasks)
    print(f"Phase 1 complete: discovered {len(tasks)} additional page task(s).")
    return all_products, tasks


def scrape_pages(tasks: list[tuple[str, int]], cookies: list[str], products: list[dict]) -> list[dict]:
    print(f"Phase 2 Matrix Scraping: fetching {len(tasks)} page(s) with {MAX_WORKERS} workers...")
    if tasks:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {executor.submit(fetch_page, cat, page, cookies): (cat, page)
                       for cat, page in tasks}
            completed = 0
            for future in as_completed(futures):
                cat, page = futures[future]
                data = future.result()
                if data is not None:
                    products.extend(extract_products(data))
                completed += 1
                if completed % 50 == 0 or completed == len(tasks):
                    print(f"   Matrix pages completed: {completed}/{len(tasks)}")
    # Deduplicate by product ID, falling back to canonical URL when an ID is absent.
    deduped = {}
    for item in products:
        key = item["product_id"] or item["url"]
        deduped[key] = item
    products = list(deduped.values())
    print(f"Phase 2 complete: collected {len(products)} unique scraped product(s).")
    return products


def _quantity_from_url(url: str) -> str | None:
    match = _URL_QTY_RE.search(str(url or ""))
    if not match:
        return None
    raw = match.group(1).replace("-", " ")
    raw = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", raw)
    return raw


def _display_title(brand: str, description: str, product_id: str) -> str:
    desc = " ".join(str(description or "").split()).strip()
    brand_clean = " ".join(str(brand or "").split()).strip()
    if brand_clean and brand_clean.upper() != "N/A" and desc and brand_clean.casefold() not in desc.casefold():
        return f"{brand_clean} {desc}"
    return desc or product_id


def sync_database(products: list[dict], location: str = "Hyderabad (500006)", **upsert_kwargs) -> dict:
    """Translate BigBasket records into the shared retailer item format."""
    print("Phase 3 Database Commit: matching and applying scraped prices...")
    if "source_type" not in upsert_kwargs:
        upsert_kwargs["source_type"] = "LIVE"
    if "observed_at" not in upsert_kwargs and upsert_kwargs.get("source_type") == "LIVE":
        upsert_kwargs["observed_at"] = datetime.utcnow()
    items = [
        {
            "name": _display_title(item.get("brand") or "", item.get("description") or "", item["product_id"]),
            "quantity": item.get("quantity") or _quantity_from_url(item.get("url") or ""),
            "brand": item.get("brand"),
            "category": item.get("category"),
            "price": item["selling_price"],
            "mrp": item["mrp"],
            "in_stock": item["in_stock"],
            "url": item["url"],
            "image_url": item["image_url"],
            "external_id": item["product_id"],
            "store_id": item.get("store_id"),
            "observed_at": item.get("observed_at"),
            "location_verified": item.get("location_verified", upsert_kwargs.get("source_type", "LIVE") == "LIVE"),
        }
        for item in products
    ]
    db = SessionLocal()
    try:
        stats = upsert_platform_items(
            db,
            platform_slug="bigbasket",
            platform_name="BigBasket",
            location=location,
            items=items,
            **upsert_kwargs,
        )
        print(
            f"Phase 3 complete: {stats['updated']} listing(s) updated; "
            f"{stats['created']} listing(s) inserted; "
            f"{stats['price_changes']} price history record(s) written."
        )
        return stats
    finally:
        db.close()


def _find_daily_csvs(reference: str | Path | None) -> list[Path]:
    root = Path(reference).expanduser() if reference else REFERENCE_ROOT
    if root.is_file():
        return [root]
    daily_dir = root / "daily_data" if (root / "daily_data").is_dir() else root
    subdirs = sorted(
        (p for p in daily_dir.iterdir() if p.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for subdir in subdirs:
        csv_files = sorted(p for p in subdir.glob("*.csv") if p.is_file() and p.stat().st_size > 100)
        if csv_files:
            return csv_files
    raise FileNotFoundError(f"No BigBasket daily_data CSV snapshots found under {root}")


def load_daily_csvs(reference: str | Path | None = None) -> list[dict]:
    paths = _find_daily_csvs(reference)
    deduped: dict[str, dict] = {}
    for path in paths:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                product_id = str(row.get("Product_ID") or "").strip()
                desc = str(row.get("Description") or "").strip()
                url = str(row.get("URL") or "").strip()
                try:
                    sp = float(row.get("Selling_Price") or 0)
                    mrp = float(row.get("MRP") or sp)
                except (TypeError, ValueError):
                    continue
                if not product_id or not desc or sp <= 0:
                    continue
                avail = str(row.get("Availability") or "001").strip()
                deduped[product_id] = {
                    "product_id": product_id,
                    "description": desc,
                    "brand": str(row.get("Brand") or "").strip(),
                    "category": str(row.get("Category") or "").strip() or None,
                    "quantity": _quantity_from_url(url),
                    "url": url or f"{BASE_URL}/pd/{product_id}/",
                    "image_url": str(row.get("Image_URL") or "").strip(),
                    "mrp": mrp if mrp > 0 else sp,
                    "selling_price": sp,
                    "in_stock": avail == "001" or avail.casefold() in {"in stock", "available", "true"},
                }
    print(f"Loaded {len(deduped)} BigBasket item(s) from {len(paths)} CSV(s) ({paths[0].parent.name}).")
    return list(deduped.values())


_NEXT_DATA_HTML_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def _extract_ssr_from_html(html: str) -> dict | None:
    match = _NEXT_DATA_HTML_RE.search(html or "")
    if not match:
        return None
    try:
        payload = json.loads(match.group(1))
        page_props = (payload.get("props") or {}).get("pageProps") or {}
        return page_props.get("SSRData") or page_props
    except Exception:
        return None


def _extract_ssr_data(page) -> dict | None:
    """Extract Next.js __NEXT_DATA__.props.pageProps.SSRData from a BigBasket category page."""
    try:
        raw = page.evaluate("() => document.getElementById('__NEXT_DATA__')?.textContent || null")
        if not raw:
            return None
        payload = json.loads(raw)
        page_props = (payload.get("props") or {}).get("pageProps") or {}
        return page_props.get("SSRData") or page_props
    except Exception as exc:
        print(f"  SSR extraction failed: {type(exc).__name__}: {exc}", flush=True)
        return None


def _try_curl_cffi_sync(
    categories: list[str],
    *,
    location: str,
    max_pages: int | None = None,
    max_workers: int = 8,
) -> tuple[list[dict], dict] | None:
    """Probe curl_cffi against BigBasket SSR; if unblocked, scrape all categories in parallel."""
    try:
        from curl_cffi import requests as cf_requests
    except ImportError:
        return None
    try:
        cookies = load_cookies()
    except Exception:
        return None

    probe_headers = {
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "cookie": cookies[0],
    }
    try:
        probe = cf_requests.get(
            f"{BASE_URL}/cl/fruits-vegetables/?page=1",
            headers=probe_headers,
            impersonate="chrome",
            timeout=15,
        )
        if probe.status_code != 200 or not _extract_ssr_from_html(probe.text):
            print(f"[BigBasket curl_cffi] Probe returned HTTP {probe.status_code}; falling back to parallel Chrome Playwright.")
            return None
    except Exception as exc:
        print(f"[BigBasket curl_cffi] Probe failed ({exc}); falling back to parallel Chrome Playwright.")
        return None

    print(f"[BigBasket curl_cffi] Probe HTTP 200! Scraping {len(categories)} categories with {max_workers} workers...")
    all_products: list[dict] = []
    agg_stats = {"processed": 0, "created": 0, "updated": 0, "price_changes": 0}
    failed_categories: list[str] = []
    pages_scraped = 0

    def _fetch_html(cat: str, pg: int) -> tuple[int, dict | None]:
        for _ in range(3):
            ck = next_cookie(cookies)
            try:
                resp = cf_requests.get(
                    f"{BASE_URL}/cl/{cat}/?page={pg}",
                    headers={"accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "cookie": ck},
                    impersonate="chrome",
                    timeout=20,
                )
                if resp.status_code == 200:
                    return 200, _extract_ssr_from_html(resp.text)
            except Exception:
                pass
        return 403, None

    for cat in categories:
        st, ssr = _fetch_html(cat, 1)
        if st != 200 or not ssr:
            failed_categories.append(f"{cat}(HTTP {st})")
            continue
        cat_items = extract_products(ssr, category=cat, store_id="7427", observed_at=datetime.utcnow())
        info = product_info(ssr)
        total_pages = min(int(info.get("number_of_pages") or 1), max_pages) if max_pages else int(info.get("number_of_pages") or 1)
        pages_scraped += 1
        if total_pages > 1:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = {pool.submit(_fetch_html, cat, pno): pno for pno in range(2, total_pages + 1)}
                for fut in as_completed(futs):
                    pst, pssr = fut.result()
                    if pst == 200 and pssr:
                        pages_scraped += 1
                        cat_items.extend(extract_products(pssr, category=cat, store_id="7427", observed_at=datetime.utcnow()))
        dedup_cat = {item["product_id"] or item["url"]: item for item in cat_items}
        cat_list = list(dedup_cat.values())
        all_products.extend(cat_list)
        if cat_list:
            with DB_LOCK:
                st_db = sync_database(cat_list, location=location)
                for k in agg_stats:
                    agg_stats[k] += st_db.get(k, 0)
        print(f"  [BigBasket curl_cffi] {cat}: {len(cat_list)} items committed.")

    return all_products, {
        "mode": "curl_cffi",
        "categories_attempted": len(categories),
        "categories_succeeded": len(categories) - len(failed_categories),
        "pages_scraped": pages_scraped,
        "failed_categories": failed_categories,
        "db_stats": agg_stats,
    }


def scrape_playwright(
    categories: list[str] | None = None,
    *,
    headless: bool = False,
    max_pages: int | None = None,
    location: str = "Hyderabad (500006)",
    commit_per_category: bool = True,
    workers: int = 1,
    batch_size: int = 1,
) -> tuple[list[dict], dict]:
    """Capture live BigBasket catalog using parallel Chrome contexts, blocked assets, and batch fetch()."""
    target_categories = list(categories or CATEGORIES)
    from playwright.sync_api import sync_playwright

    profile_base = BACKEND_ROOT / ".chrome_profile"
    profile_base.mkdir(parents=True, exist_ok=True)
    blocked_types = {"image", "stylesheet", "font", "media"}

    category_queue: list[str] = list(target_categories)
    queue_lock = threading.Lock()
    all_products: list[dict] = []
    products_lock = threading.Lock()
    failed_categories: list[str] = []
    agg_stats = {"processed": 0, "created": 0, "updated": 0, "price_changes": 0}
    counters = {"pages_scraped": 0, "http_200": 0, "http_403": 0}
    stop_event = threading.Event()

    def _bb_store_id(ctx) -> str:
        for c in ctx.cookies([BASE_URL]):
            if c.get("name") == "_bb_dsid" and c.get("value"):
                return str(c["value"]).strip()
        return "7427"

    def _open_session(p):
        sess_dir = Path(tempfile.mkdtemp(prefix="bb_sess_", dir=profile_base))
        launch_args = ["--disable-blink-features=AutomationControlled"]
        if not headless:
            launch_args.extend(["--window-position=-32000,-32000", "--disable-backgrounding-occluded-windows"])
        else:
            launch_args.extend([
                "--headless=new",
                "--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            ])
        for attempt in range(2):
            try:
                return _finish_open_session(p, sess_dir, launch_args)
            except Exception as exc:
                print(f"  Session launch/setup attempt {attempt + 1} failed: {type(exc).__name__}: {exc}", flush=True)
                shutil.rmtree(sess_dir, ignore_errors=True)
                if attempt == 1:
                    raise
                time.sleep(2.5)
                sess_dir = Path(tempfile.mkdtemp(prefix="bb_sess_", dir=profile_base))

    def _finish_open_session(p, sess_dir, launch_args):
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(sess_dir),
            channel="chrome",
            headless=False,
            args=launch_args,
            viewport={"width": 1280, "height": 800},
        )
        try:
            ctx.route("**/*", lambda route: route.abort() if route.request.resource_type in blocked_types else route.continue_())
            pg = ctx.pages[0] if ctx.pages else ctx.new_page()
            if not headless:
                try:
                    cdp = ctx.new_cdp_session(pg)
                    win = cdp.send("Browser.getWindowForTarget")
                    cdp.send("Browser.setWindowBounds", {"windowId": win["windowId"], "bounds": {"windowState": "minimized"}})
                except Exception:
                    pass
            try:
                pg.goto(f"{BASE_URL}/", wait_until="load", timeout=25000)
            except Exception as exc:
                print(f"  Session homepage navigation failed: {type(exc).__name__}: {exc}", flush=True)
            ctx.add_cookies([
                {"name": "_bb_cid", "value": "3", "domain": ".bigbasket.com", "path": "/"},
                {"name": "_bb_pin_code", "value": "500006", "domain": ".bigbasket.com", "path": "/"},
                {"name": "is_global", "value": "0", "domain": ".bigbasket.com", "path": "/"},
                {"name": "xentrycontext", "value": "bbnow", "domain": ".bigbasket.com", "path": "/"},
                {"name": "xentrycontextid", "value": "10", "domain": ".bigbasket.com", "path": "/"},
                {"name": "_bb_lat_long", "value": '"MTcuMzgzMjU5fDc4LjQzODU5MjI="', "domain": ".bigbasket.com", "path": "/"},
                {"name": "_bb_sa_ids", "value": "14761,21951,23278,31099", "domain": ".bigbasket.com", "path": "/"},
                {"name": "_bb_cda_sa_info", "value": "djIuY2RhX3NhLjEwLjE0NzYxLDIxOTUxLDIzMjc4LDMxMDk5", "domain": ".bigbasket.com", "path": "/"},
                {
                    "name": "_bb_addressinfo",
                    "value": "MTcuMzgzMjU5fDc4LjQzODU5MjJ8U0JJIENvbG9ueSwgR3VkaW1hbGthcHVyfDUwMDAwNnxIeWRlcmFiYWR8MXxmYWxzZXx0cnVlfHRydWV8QmlnYmFza2V0ZWVy",
                    "domain": ".bigbasket.com",
                    "path": "/",
                },
            ])
            pg.wait_for_timeout(2000)
            return ctx, pg, sess_dir
        except Exception:
            try:
                ctx.close()
            except Exception:
                pass
            raise

    def _safe_goto_category(pg, slug: str):
        """Return status and diagnostic information, including navigation exceptions."""
        try:
            resp = pg.goto(f"{BASE_URL}/cl/{slug}/?page=1", wait_until="domcontentloaded", timeout=25000)
            status = resp.status if resp else None
            if status == 403:
                with products_lock:
                    counters["http_403"] += 1
            if status != 200:
                try:
                    snippet = (resp.text() if resp else "no navigation response")[:300]
                except Exception as exc:
                    snippet = f"response body unavailable: {type(exc).__name__}: {exc}"
                return status, f"HTTP {status}; body={snippet!r}"
            return status, "HTTP 200"
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"

    def _close_session(ctx, sess_dir: Path | None) -> None:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
        if sess_dir is not None:
            shutil.rmtree(sess_dir, ignore_errors=True)

    def _worker(worker_id: int) -> None:
        context = page = sess_dir = None
        batches_in_session = 0
        with sync_playwright() as p:
            try:
                context, page, sess_dir = _open_session(p)
                while True:
                    with queue_lock:
                        if stop_event.is_set() or not category_queue:
                            break
                        cat = category_queue.pop(0)

                    ssr_data = None
                    cat_status = None
                    prior_rate_block = False
                    for retry in range(2):
                        if batches_in_session >= 11:
                            _close_session(context, sess_dir)
                            time.sleep(2.5)
                            context, page, sess_dir = _open_session(p)
                            batches_in_session = 0
                        cat_status, cat_detail = _safe_goto_category(page, cat)
                        batches_in_session += 1
                        if cat_status == 200:
                            ssr_data = _extract_ssr_data(page)
                            if ssr_data and product_info(ssr_data).get("products"):
                                break
                            try:
                                cat_detail += f"; empty SSR/products; body={page.content()[:300]!r}"
                            except Exception as exc:
                                cat_detail += f"; empty SSR/products; body unavailable: {type(exc).__name__}: {exc}"
                        if retry == 0:
                            prior_rate_block = cat_status in (403, 429)
                            print(f"  [W{worker_id}] {cat} page 1: {cat_detail}; SSR/products present={bool(ssr_data and product_info(ssr_data).get('products'))}; rotating Chrome session...")
                            _close_session(context, sess_dir)
                            time.sleep(2.5)
                            context, page, sess_dir = _open_session(p)
                            batches_in_session = 0
                        elif prior_rate_block and cat_status in (403, 429):
                            stop_event.set()
                            print(f"  [W{worker_id}] {cat} page 1 after retry: {cat_detail}; stopping scrape.")
                            break

                    if cat_status != 200 or not ssr_data or not product_info(ssr_data).get("products"):
                        print(f"  [W{worker_id}] Category {cat} incomplete: {cat_detail}; SSR/products present={bool(ssr_data and product_info(ssr_data).get('products'))}")
                        with products_lock:
                            failed_categories.append(f"{cat}(HTTP {cat_status})")
                        continue

                    store_id = _bb_store_id(context)
                    info = product_info(ssr_data)
                    cat_items = extract_products(ssr_data, category=cat, store_id=store_id, observed_at=datetime.utcnow())
                    try:
                        total_pages = int(info.get("number_of_pages") or 1)
                    except (TypeError, ValueError):
                        total_pages = 1
                    cat_cap = max_pages if max_pages is not None else OVERSIZED_PAGE_CAPS.get(cat)
                    last_page = min(total_pages, cat_cap) if cat_cap else total_pages
                    with products_lock:
                        counters["pages_scraped"] += 1
                        counters["http_200"] += 1
                    print(f"  [W{worker_id}] {cat}: page 1/{last_page} HTTP 200 parsed {len(cat_items)} item(s) (store_id={store_id})")

                    page_no = 2
                    incomplete_reason = None
                    while page_no <= last_page and not stop_event.is_set():
                        chunk = list(range(page_no, min(page_no + batch_size, last_page + 1)))
                        batch_res = None
                        failure_detail = "no fetch attempted"
                        prior_rate_block = False
                        for retry in range(2):
                            if batches_in_session >= 11 or retry:
                                _close_session(context, sess_dir)
                                context = page = sess_dir = None
                                time.sleep(2.5)
                                context, page, sess_dir = _open_session(p)
                                goto_status, goto_detail = _safe_goto_category(page, cat)
                                batches_in_session = 1
                                if goto_status != 200:
                                    failure_detail = f"rotation navigation: {goto_detail}"
                                    print(f"  [W{worker_id}] {cat} page {page_no}: {failure_detail}")
                                    if retry == 0:
                                        prior_rate_block = goto_status in (403, 429)
                                        continue
                                    if prior_rate_block and goto_status in (403, 429):
                                        stop_event.set()
                                        print(f"  [W{worker_id}] Persistent access block: {failure_detail}; stopping scrape.")
                                    break
                            time.sleep(random.uniform(2.5, 4.0))
                            if stop_event.is_set():
                                failure_detail = "another worker stopped after an access block"
                                break
                            try:
                                batch_res = page.evaluate(
                                    """async ({slug, pages}) => {
                                        return await Promise.all(pages.map(async (pg) => {
                                            try {
                                                const res = await fetch(`/cl/${encodeURIComponent(slug)}/?page=${pg}`, { credentials: 'include' });
                                                const txt = await res.text();
                                                const m = txt.match(/<script id="__NEXT_DATA__"[^>]*>(.*?)<\/script>/s);
                                                let ssr = null;
                                                if (m) {
                                                    const nd = JSON.parse(m[1]);
                                                    const pp = nd?.props?.pageProps || {};
                                                    ssr = pp.SSRData || pp;
                                                }
                                                return { pg, status: res.status, ssr, snippet: ssr?.tabs?.[0]?.product_info?.products?.length && res.ok ? '' : txt.slice(0, 300) };
                                            } catch (err) {
                                                return { pg, status: 0, ssr: null, error: String(err) };
                                            }
                                        }));
                                    }""",
                                    {"slug": cat, "pages": chunk},
                                )
                                batches_in_session += len(chunk)
                                with products_lock:
                                    counters["http_403"] += sum(r.get("status") == 403 for r in batch_res)
                                failures = [r for r in batch_res if r.get("status") != 200 or not r.get("ssr") or not product_info(r["ssr"]).get("products")]
                                if not failures:
                                    break
                                failure_detail = "; ".join(f"page {r.get('pg')} HTTP {r.get('status')}, error={r.get('error')!r}, body={r.get('snippet')!r}, SSR/products present={bool(r.get('ssr') and product_info(r['ssr']).get('products'))}" for r in failures)
                            except Exception as exc:
                                batch_res = None
                                failures = []
                                failure_detail = f"fetch exception: {type(exc).__name__}: {exc}"
                            print(f"  [W{worker_id}] {cat} batch {chunk}: {failure_detail}")
                            if retry == 1:
                                if prior_rate_block and any(r.get("status") in (403, 429) for r in failures):
                                    stop_event.set()
                                    print(f"  [W{worker_id}] Persistent access block: {failure_detail}; stopping scrape.")
                                break
                            prior_rate_block = any(r.get("status") in (403, 429) for r in failures)
                            batch_res = None
                            print(f"  [W{worker_id}] Retrying {cat} batch {chunk} in a new session.")

                        if not batch_res:
                            incomplete_reason = f"incomplete at page {page_no} ({failure_detail})"
                            print(f"  [W{worker_id}] {cat}: {incomplete_reason}")
                            break

                        empty_found = False
                        batch_parsed_total = 0
                        for entry in sorted(batch_res, key=lambda x: x["pg"]):
                            st = entry.get("status")
                            ssr_chunk = entry.get("ssr")
                            if st == 200 and ssr_chunk:
                                items_chunk = extract_products(ssr_chunk, category=cat, store_id=store_id, observed_at=datetime.utcnow())
                                with products_lock:
                                    counters["pages_scraped"] += 1
                                    counters["http_200"] += 1
                                if not items_chunk:
                                    incomplete_reason = f"incomplete at page {entry.get('pg')} (HTTP {st}; no parseable products)"
                                    print(f"  [W{worker_id}] {cat}: {incomplete_reason}")
                                    empty_found = True
                                    break
                                cat_items.extend(items_chunk)
                                batch_parsed_total += len(items_chunk)
                            else:
                                incomplete_reason = f"incomplete at page {entry.get('pg')} ({failure_detail})"
                                print(f"  [W{worker_id}] {cat}: {incomplete_reason}")
                                empty_found = True
                                break
                        if batch_parsed_total or chunk[0] % 25 == 2 or empty_found:
                            print(f"  [W{worker_id}] {cat}: batch {chunk[0]}-{chunk[-1]}/{last_page} -> +{batch_parsed_total} item(s)")
                        if empty_found:
                            break
                        page_no = chunk[-1] + 1

                    if incomplete_reason or (stop_event.is_set() and page_no <= last_page):
                        if not incomplete_reason:
                            print(f"  [W{worker_id}] {cat} stopped at page {page_no}: another worker reported an access block.")
                        with products_lock:
                            failed_categories.append(f"{cat}({incomplete_reason or f'stopped at page {page_no}'})")
                    dedup_cat = {item["product_id"] or item["url"]: item for item in cat_items}
                    cat_list = list(dedup_cat.values())
                    with products_lock:
                        all_products.extend(cat_list)
                    if commit_per_category and cat_list:
                        with DB_LOCK:
                            st_db = sync_database(cat_list, location=location)
                            with products_lock:
                                for k in agg_stats:
                                    agg_stats[k] += st_db.get(k, 0)
                        print(f"  [W{worker_id}] {cat} committed {len(cat_list)} unique item(s) to PostgreSQL.")
            finally:
                _close_session(context, sess_dir)

    num_workers = min(max(1, workers), len(target_categories))
    with ThreadPoolExecutor(max_workers=num_workers) as executor:
        futs = [executor.submit(_worker, i + 1) for i in range(num_workers)]
        for fut in as_completed(futs):
            fut.result()

    if stop_event.is_set():
        failed_categories.extend(f"{cat}(not attempted: access blocked)" for cat in category_queue)
        if not failed_categories:
            failed_categories.append("access blocked")
    deduped = {item["product_id"] or item["url"]: item for item in all_products}
    meta = {
        "mode": "parallel_chrome",
        "workers": num_workers,
        "categories_attempted": len(target_categories),
        "categories_succeeded": len(target_categories) - len(failed_categories),
        "pages_scraped": counters["pages_scraped"],
        "failed_categories": failed_categories,
        "http_200_pages": counters["http_200"],
        "http_403_hits": counters["http_403"],
        "db_stats": agg_stats,
    }
    print(f"Parallel Chrome captured {len(deduped)} unique BigBasket product(s) | summary={meta}")
    return list(deduped.values()), meta


def _fresh_categories(categories: list[str], location: str, hours: float) -> set[str]:
    """Return categories that already have >=80% fresh LIVE listings within `hours`."""
    cutoff = datetime.utcnow() - timedelta(hours=hours)
    fresh: set[str] = set()
    db = SessionLocal()
    try:
        rows = (
            db.query(
                Product.category,
                func.count(StoreListing.id),
                func.sum(case((StoreListing.observed_at >= cutoff, 1), else_=0)),
            )
            .join(StoreListing, StoreListing.canonical_product_id == Product.id)
            .filter(
                Product.category.in_(categories),
                StoreListing.source_platform == "bigbasket",
                StoreListing.location == location,
                StoreListing.data_status == "LIVE",
            )
            .group_by(Product.category)
            .all()
        )
        for cat, total_cnt, fresh_cnt in rows:
            total_i = int(total_cnt or 0)
            fresh_i = int(fresh_cnt or 0)
            if total_i > 0 and fresh_i >= max(10, int(0.8 * total_i)):
                fresh.add(cat)
    finally:
        db.close()
    return fresh


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--location", default="Hyderabad (500006)", help="store location for this price snapshot")
    parser.add_argument("--limit-categories", type=int, default=None, help="fetch only the first N categories")
    parser.add_argument("--categories", type=str, default=None, help="comma-separated BigBasket category slugs to sync")
    parser.add_argument("--all-categories", action="store_true", help="include non-core extended categories (oversized capped at 25 pages)")
    parser.add_argument("--max-pages", type=int, default=None, help="cap pages per category during Chrome scrape")
    parser.add_argument("--skip-fresh-hours", type=float, default=None, help="skip categories already refreshed within N hours")
    parser.add_argument("--workers", type=int, default=1, help="number of parallel Chrome workers (default: 1)")
    parser.add_argument("--batch-size", type=int, default=1, help="pages per in-browser fetch batch (default: 1)")
    parser.add_argument(
        "--from-daily-csv",
        nargs="?",
        const=str(REFERENCE_ROOT / "daily_data"),
        default=None,
        help="import latest BigBasket daily_data CSV snapshots",
    )
    args = parser.parse_args()
    started = time.monotonic()
    if args.from_daily_csv is not None:
        products = load_daily_csvs(args.from_daily_csv)
        stats = sync_database(products, location=args.location,
                              source_type="CSV_IMPORT", data_status="HISTORICAL")
        print(json.dumps(stats, sort_keys=True))
        return
    if args.categories:
        cats = [c.strip() for c in args.categories.split(",") if c.strip()]
    else:
        base_cats = ALL_CATEGORIES if args.all_categories else CATEGORIES
        cats = base_cats[:args.limit_categories] if args.limit_categories else base_cats
    if args.skip_fresh_hours is not None and args.skip_fresh_hours > 0:
        fresh = _fresh_categories(cats, args.location, args.skip_fresh_hours)
        if fresh:
            print(f"Skipping fresh categories (within {args.skip_fresh_hours:g}h): {sorted(fresh)}")
            cats = [c for c in cats if c not in fresh]
        if not cats:
            print("All selected categories are already fresh; nothing to scrape.")
            return
    products, meta = scrape_playwright(
        cats,
        max_pages=args.max_pages,
        location=args.location,
        commit_per_category=True,
        workers=args.workers,
        batch_size=args.batch_size,
    )
    if not products:
        print("Playwright returned 0 BigBasket items; no fallback scrape will be attempted.")
        stats = {"processed": 0, "created": 0, "updated": 0, "price_changes": 0}
    else:
        stats = meta.get("db_stats") or sync_database(products, location=args.location)
    if (
        products
        and not meta.get("failed_categories")
        and args.limit_categories is None
        and args.categories is None
        and args.max_pages is None
        and args.skip_fresh_hours is None
    ):
        db = SessionLocal()
        try:
            active_uids = {str(item["product_id"]) for item in products} if not meta.get("failed_categories") else None
            expired = expire_stale_listings(
                db,
                "bigbasket",
                location=args.location,
                active_uids=active_uids,
            )
            print(f"Expired {expired} stale/unrefreshed BigBasket listing(s) to HISTORICAL.")
        finally:
            db.close()
    print(
        f"Sync complete: scraped {len(products)} item(s), {stats['created']} listing(s) inserted, "
        f"{stats['updated']} updated, {stats['price_changes']} history record(s) written; "
        f"total execution time {time.monotonic() - started:.1f}s."
    )
    if meta.get("failed_categories"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
