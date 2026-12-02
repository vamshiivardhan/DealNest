"""Unified live sync runner for all 5 DealNest grocery platforms."""
from __future__ import annotations

import argparse
import io
import os
import sys
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parent
load_dotenv(BACKEND_ROOT / ".env")
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from db.database import SessionLocal  # noqa: E402
from db.merge_products import merge_duplicates  # noqa: E402

ALL_STORES = ("bigbasket", "dmart", "blinkit", "amazon_now", "jiomart")

CORE_GROCERY_KEYWORDS = (
    "dairy", "milk", "bread", "egg", "atta", "flour", "rice", "dal", "pulse",
    "oil", "ghee", "spice", "masala", "salt", "sugar", "foodgrain",
    "biscuit", "cookie", "snack", "chips", "namkeen", "noodle", "pasta",
    "tea", "coffee", "beverage", "drink", "juice",
    "detergent", "cleaner", "dishwash", "cleaning", "household",
    "personal", "soap", "bath", "hair", "oral", "skin", "hygiene",
)


@dataclass
class StoreResult:
    store: str
    status: str
    items_processed: int
    price_changes: int
    notes: str


def _is_core_category(label: str) -> bool:
    text = label.casefold()
    return any(kw in text for kw in CORE_GROCERY_KEYWORDS)


def _select_categories(items: list[Any], *, grocery_core: bool, limit: int | None, key_fn) -> list[Any]:
    if grocery_core:
        core = [item for item in items if _is_core_category(key_fn(item))]
        if core:
            items = core
    if limit is not None:
        items = items[:limit]
    return items


def _classify_failure(exc: Exception, log_text: str) -> tuple[str, str]:
    msg = f"{exc} {log_text}".casefold()
    if "cookie" in msg and ("not found" in msg or "run " in msg or "no valid" in msg or "need" in msg):
        return "AUTH_REQUIRED", str(exc).splitlines()[0][:80]
    if "401" in msg or "403" in msg or "blocked" in msg or "cloudflare" in msg:
        return "BLOCKED", str(exc).splitlines()[0][:80]
    if "expired" in msg or "unauthorized" in msg:
        return "COOKIE_EXPIRED", str(exc).splitlines()[0][:80]
    return "ERROR", f"{type(exc).__name__}: {str(exc).splitlines()[0][:65]}"


def _classify_empty(store: str, log_text: str) -> tuple[str, str]:
    lower = log_text.casefold()
    if "401" in lower or "403" in lower or "cloudflare" in lower or "blocked" in lower:
        return "BLOCKED", "HTTP 401/403 or bot block on live API"
    if "expired" in lower or "auth/signature rejected" in lower:
        return "COOKIE_EXPIRED", "Session cookie or signature expired"
    return "EMPTY", f"No live items returned for {store}"


def _run_bigbasket(grocery_core: bool, limit: int | None) -> StoreResult:
    import bigbasket.sync as bb

    orig_cats = list(bb.CATEGORIES)
    buf = io.StringIO()
    try:
        selected = _select_categories(orig_cats, grocery_core=grocery_core, limit=limit, key_fn=str)
        with redirect_stdout(buf):
            products, meta = bb.scrape_playwright(selected, commit_per_category=True)
            stats = meta.get("db_stats") or (bb.sync_database(products) if products else {"processed": 0, "price_changes": 0})
        processed = int(stats.get("processed", 0))
        changes = int(stats.get("price_changes", 0))
        if processed > 0:
            return StoreResult("bigbasket", "OK", processed, changes, f"{len(selected)} cat(s) (Playwright)")
        status, notes = _classify_empty("bigbasket", buf.getvalue())
        return StoreResult("bigbasket", status, 0, 0, notes)
    except Exception as exc:
        status, notes = _classify_failure(exc, buf.getvalue())
        return StoreResult("bigbasket", status, 0, 0, notes)
    finally:
        bb.CATEGORIES = orig_cats


def _run_dmart(grocery_core: bool, limit: int | None) -> StoreResult:
    import dmart.sync as dmart

    buf = io.StringIO()
    try:
        cats = _select_categories(dmart.load_categories(), grocery_core=grocery_core, limit=limit, key_fn=str)
        with redirect_stdout(buf):
            stats = dmart.sync_categories(cats)
        processed = int(stats.get("processed", 0))
        changes = int(stats.get("price_changes", 0))
        if processed > 0:
            return StoreResult("dmart", "OK", processed, changes, f"{len(cats)} cat(s)")
        status, notes = _classify_empty("dmart", buf.getvalue())
        return StoreResult("dmart", status, 0, 0, notes)
    except Exception as exc:
        status, notes = _classify_failure(exc, buf.getvalue())
        return StoreResult("dmart", status, 0, 0, notes)


def _run_blinkit(grocery_core: bool, limit: int | None) -> StoreResult:
    import blinkit.sync as blinkit

    buf = io.StringIO()
    try:
        cats = _select_categories(
            blinkit.load_categories(),
            grocery_core=grocery_core,
            limit=None,
            key_fn=lambda c: c.get("name", ""),
        )
        with redirect_stdout(buf):
            stats = blinkit.sync_live(cats, target_categories=limit)
        processed = int(stats.get("processed", 0))
        changes = int(stats.get("price_changes", 0))
        populated = int(stats.get("populated_categories", 0))
        mode = stats.get("mode", "curl_cffi")
        if processed > 0:
            return StoreResult("blinkit", "OK", processed, changes, f"{populated} cat(s) ({mode})")
        status, notes = _classify_empty("blinkit", buf.getvalue())
        return StoreResult("blinkit", status, 0, 0, notes)
    except Exception as exc:
        status, notes = _classify_failure(exc, buf.getvalue())
        return StoreResult("blinkit", status, 0, 0, notes)


def _run_amazon_now(grocery_core: bool, limit: int | None) -> StoreResult:
    import amazon_now.sync as amz

    buf = io.StringIO()
    try:
        cats = _select_categories(
            amz.load_categories(),
            grocery_core=grocery_core,
            limit=limit,
            key_fn=lambda c: c.get("name", ""),
        )
        with redirect_stdout(buf):
            stats = amz.sync_live(cats)
        processed = int(stats.get("processed", 0))
        changes = int(stats.get("price_changes", 0))
        if processed > 0:
            return StoreResult("amazon_now", "OK", processed, changes, f"{len(cats)} cat(s)")
        status, notes = _classify_empty("amazon_now", buf.getvalue())
        return StoreResult("amazon_now", status, 0, 0, notes)
    except Exception as exc:
        status, notes = _classify_failure(exc, buf.getvalue())
        return StoreResult("amazon_now", status, 0, 0, notes)


def _run_jiomart(grocery_core: bool, limit: int | None) -> StoreResult:
    import jiomart.sync as jm

    buf = io.StringIO()
    try:
        all_cats = jm.load_categories()
        filtered = {
            "jcp": _select_categories(
                all_cats["jcp"],
                grocery_core=grocery_core,
                limit=limit,
                key_fn=lambda c: f"{c.get('l1', '')} {c.get('name', '')}",
            ),
            "trex": _select_categories(
                all_cats["trex"],
                grocery_core=grocery_core,
                limit=limit,
                key_fn=lambda c: c.get("name", ""),
            ),
        }
        with redirect_stdout(buf):
            stats = jm.sync_live(limit_categories=limit, categories=filtered)
        processed = int(stats.get("processed", 0))
        changes = int(stats.get("price_changes", 0))
        if processed > 0:
            mode = "Trex fallback" if "falling back to trex" in buf.getvalue().casefold() else "JCP live"
            return StoreResult("jiomart", "OK", processed, changes, f"{len(filtered['jcp'])} cat(s) ({mode})")
        status, notes = _classify_empty("jiomart", buf.getvalue())
        return StoreResult("jiomart", status, 0, 0, notes)
    except Exception as exc:
        status, notes = _classify_failure(exc, buf.getvalue())
        return StoreResult("jiomart", status, 0, 0, notes)


RUNNERS = {
    "bigbasket": _run_bigbasket,
    "dmart": _run_dmart,
    "blinkit": _run_blinkit,
    "amazon_now": _run_amazon_now,
    "jiomart": _run_jiomart,
}

SMARTLOOTS_STORE_SUBDIRS = {
    "bigbasket": "Bb",
    "amazon_now": "AMAZON-NOW",
    "blinkit": "BL",
    "jiomart": "JIOMART_WEBSCRAPER",
    "dmart": "Dmart",
}


def _resolve_smartloots_store_dir(smartloots_dir: str | None, store: str) -> Path | None:
    if not smartloots_dir:
        return None
    base = Path(smartloots_dir).expanduser()
    if not base.exists():
        return None
    subdir = SMARTLOOTS_STORE_SUBDIRS.get(store)
    if subdir:
        candidate = base / subdir
        if candidate.is_dir():
            if store == "jiomart":
                return candidate
            daily = candidate / "daily_data"
            return daily if daily.is_dir() else candidate
    return base


def _latest_csv_snapshot_label(store_dir: Path) -> str:
    daily = store_dir / "daily_data" if (store_dir / "daily_data").is_dir() else store_dir
    if daily.is_dir():
        subdirs = sorted(
            (p for p in daily.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for subdir in subdirs:
            csv_files = [p for p in subdir.glob("*.csv") if p.is_file() and p.stat().st_size > 100]
            if csv_files:
                return subdir.name
        csv_files = sorted(
            (p for p in daily.glob("*.csv") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if csv_files:
            return datetime.fromtimestamp(csv_files[0].stat().st_mtime).strftime("%Y-%m-%d")
    return datetime.fromtimestamp(store_dir.stat().st_mtime).strftime("%Y-%m-%d")


def _parse_snapshot_date(label: str) -> datetime | None:
    """Parse DD-MM-YYYY[-AM|-PM] or YYYY-MM-DD snapshot folder labels; return None if unknown."""
    import re
    m = re.match(r"^(\d{2})-(\d{2})-(\d{4})(?:-(AM|PM))?$", label.strip(), re.IGNORECASE)
    if m:
        day, month, year, meridiem = int(m.group(1)), int(m.group(2)), int(m.group(3)), (m.group(4) or "").upper()
        hour = 18 if meridiem == "PM" else 9
        try:
            return datetime(year, month, day, hour, 0, 0)
        except ValueError:
            return None
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", label.strip())
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)), 9, 0, 0)
        except ValueError:
            return None
    return None


def _run_csv_fallback(store: str, smartloots_dir: str | None) -> StoreResult | None:
    store_dir = _resolve_smartloots_store_dir(smartloots_dir, store)
    if store_dir is None:
        return None

    buf = io.StringIO()
    try:
        snapshot_label = _latest_csv_snapshot_label(store_dir)
        observed_at = _parse_snapshot_date(snapshot_label)
        csv_kwargs = {"source_type": "CSV_IMPORT", "observed_at": observed_at, "data_status": "HISTORICAL"}
        with redirect_stdout(buf):
            if store == "bigbasket":
                import bigbasket.sync as bb
                items = bb.load_daily_csvs(store_dir)
                stats = bb.sync_database(items, **csv_kwargs) if items else {"processed": 0, "price_changes": 0}
            elif store == "amazon_now":
                import amazon_now.sync as amz
                items = amz.load_reference_items(store_dir)
                stats = amz.save_items(items, **csv_kwargs) if items else {"processed": 0, "price_changes": 0}
            elif store == "blinkit":
                import blinkit.sync as blinkit
                stats = blinkit.sync_daily_csvs(store_dir, **csv_kwargs)
            elif store == "jiomart":
                import jiomart.sync as jm
                items = jm.load_reference_items(store_dir)
                stats = jm.save_items(items, **csv_kwargs) if items else {"processed": 0, "price_changes": 0}
            else:
                return None
        processed = int(stats.get("processed", 0))
        changes = int(stats.get("price_changes", 0))
        if processed > 0:
            return StoreResult(store, "CSV_FALLBACK", processed, changes, f"daily_data ({snapshot_label})")
        return None
    except FileNotFoundError:
        return None
    except Exception as exc:
        print(f"  CSV fallback failed for {store} ({type(exc).__name__}): {exc}")
        return None


def print_summary(results: list[StoreResult]) -> None:
    print("\n=== DealNest Live Sync Summary ===")
    header = f"{'store':<12} | {'status':<14} | {'items_processed':>15} | {'price_changes':>13} | notes"
    print(header)
    print("-" * len(header))
    for row in results:
        print(
            f"{row.store:<12} | {row.status:<14} | {row.items_processed:>15} | "
            f"{row.price_changes:>13} | {row.notes}"
        )


def run_deduplication() -> None:
    db = SessionLocal()
    try:
        merge_stats = merge_duplicates(db, apply=True)
        print(f"Deduplication merge:   {merge_stats}")
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stores",
        default=",".join(ALL_STORES),
        help="comma-separated subset of bigbasket,dmart,blinkit,amazon_now,jiomart",
    )
    parser.add_argument(
        "--grocery-core",
        action="store_true",
        help="prioritize everyday grocery categories",
    )
    parser.add_argument(
        "--limit-categories",
        type=int,
        default=None,
        help="limit each store to N categories",
    )
    parser.add_argument(
        "--smartloots-dir",
        default=os.getenv("SMARTLOOTS_DAILY_DATA_DIR", "").strip() or None,
        help="path to SmartLoots daily_data root (defaults to SMARTLOOTS_DAILY_DATA_DIR in .env)",
    )
    args = parser.parse_args()

    if args.limit_categories is not None and args.limit_categories < 1:
        parser.error("--limit-categories must be at least 1")

    stores = [s.strip().lower() for s in args.stores.split(",") if s.strip()]
    invalid = [s for s in stores if s not in RUNNERS]
    if invalid:
        parser.error(f"Unknown store(s): {', '.join(invalid)}. Valid: {', '.join(ALL_STORES)}")

    results: list[StoreResult] = []
    for store in stores:
        print(f"Running live sync for {store}...")
        res = RUNNERS[store](args.grocery_core, args.limit_categories)
        if res.status in {"BLOCKED", "AUTH_REQUIRED", "COOKIE_EXPIRED"} and args.smartloots_dir:
            print(f"  Live sync {res.status} ({res.notes}); attempting SmartLoots CSV fallback...")
            fallback = _run_csv_fallback(store, args.smartloots_dir)
            if fallback is not None:
                res = fallback
        results.append(res)
        print(f"  -> {res.status} (processed={res.items_processed}, price_changes={res.price_changes}) {res.notes}")

    run_deduplication()
    print_summary(results)


if __name__ == "__main__":
    main()
