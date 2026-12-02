"""Playwright helper to capture a Hyderabad (500006) JioMart session cookie.

Launches Chromium via Playwright, seeds Hyderabad (500006) location cookies on
``www.jiomart.com`` and ``store1.jiomartjcp.com``, and saves the resulting
cookie header string to ``backend/jiomart/jiomart_cookie.txt`` (gitignored).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import urllib.parse
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

COOKIE_PATH = Path(__file__).resolve().parent / "jiomart_cookie.txt"

PINCODE = "500006"
CITY = "Hyderabad"
STATE_CODE = "TS"
HYD_LOCATION_DETAIL = {
    "country": "INDIA",
    "country_iso_code": "IN",
    "city": "HYDERABAD",
    "pincode": PINCODE,
    "state": "TELANGANA",
}
HYD_GEOLOCATION = {
    "latitude": "17.37817337282065",
    "longitude": "78.43775730389602",
    "polygon_ids": ["TZUM_QC_5f5573a7"],
}


def capture_cookie(*, headless: bool = True, timeout_ms: int = 30000) -> str:
    """Open JioMart in Playwright Chromium, set Hyderabad 500006, and return cookies."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        launch_args = [] if headless else ["--window-position=-32000,-32000"]
        browser = p.chromium.launch(headless=headless, args=launch_args)
        try:
            context = browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent=(
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
                ),
            )
            encoded_location = urllib.parse.quote(json.dumps(HYD_LOCATION_DETAIL, separators=(",", ":")))
            encoded_geo = urllib.parse.quote(json.dumps(HYD_GEOLOCATION, separators=(",", ":")))

            seed_cookies = []
            for domain in (".jiomart.com", ".jiomartjcp.com"):
                seed_cookies.extend([
                    {"name": "nms_mgo_pincode", "value": PINCODE, "domain": domain, "path": "/"},
                    {"name": "nms_mgo_city", "value": CITY, "domain": domain, "path": "/"},
                    {"name": "nms_mgo_state_code", "value": STATE_CODE, "domain": domain, "path": "/"},
                    {"name": "fulfillment_stores", "value": "TZUM", "domain": domain, "path": "/"},
                    {"name": "journey", "value": "quick", "domain": domain, "path": "/"},
                    {"name": "app_location_details", "value": encoded_location, "domain": domain, "path": "/"},
                    {"name": "app_geolocation", "value": encoded_geo, "domain": domain, "path": "/"},
                ])
            context.add_cookies(seed_cookies)

            page = context.new_page()
            page.goto("https://www.jiomart.com/", wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(3000)
            try:
                page.goto("https://store1.jiomartjcp.com/", wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(3000)
            except Exception:
                pass

            chosen: dict[str, str] = {}
            for cookie in context.cookies():
                name = cookie.get("name")
                value = cookie.get("value")
                if name and value is not None:
                    chosen[name] = f"{name}={value}"
            return "; ".join(chosen.values())
        finally:
            browser.close()


def save_cookie(cookie_string: str, output_path: Path = COOKIE_PATH) -> Path:
    """Atomically write the captured cookie header string to disk."""
    if not cookie_string.strip():
        raise RuntimeError("Captured JioMart cookie string is empty")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=output_path.parent, delete=False
    ) as temp_file:
        temp_file.write(cookie_string.strip() + "\n")
        temp_path = Path(temp_file.name)
    temp_path.replace(output_path)
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headed", action="store_true", help="run Chromium with a visible window")
    parser.add_argument("--timeout", type=int, default=30000, help="navigation timeout in ms")
    args = parser.parse_args()

    cookie_string = capture_cookie(headless=not args.headed, timeout_ms=args.timeout)
    saved_path = save_cookie(cookie_string)
    print(f"Saved Hyderabad ({PINCODE}) JioMart cookie to {saved_path}")


if __name__ == "__main__":
    main()
