"""Generate a Hyderabad-localized Amazon Now (Tez) browser cookie pool.

Launches headless Chrome, navigates to the Amazon Tez storefront with a
Hyderabad pincode (500006), and captures session cookies suitable for the
``/tez/browse/category`` API.  Modelled on blinkit/cookies.py and
bigbasket/cookies.py.
"""
from __future__ import annotations

import argparse
import random
import sys
import tempfile
import time
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

POOL_PATH = Path(__file__).resolve().parent / "amazon_cookie_pool.txt"

# Amazon Now (Tez) storefront brand for Hyderabad quick-commerce
BRAND_ID = "qqfsWw9RkO"
PINCODE = "500006"
START_URL = f"https://www.amazon.in/tez/browse/explore/category?qcbrand={BRAND_ID}&nodeId=204869810031"

# A sample node to warm the session against
WARMUP_API = f"https://www.amazon.in/tez/browse/category?nodeId=204869810031&brandId={BRAND_ID}&offset=1"


def capture_cookie() -> str | None:
    """Open a headless Chrome instance, hit the Tez storefront, and return the
    full cookie header string, or ``None`` if the session looks invalid."""
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--incognito")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--window-size=1280,900")
    options.add_argument("--disable-gpu")
    options.add_argument("--blink-settings=imagesEnabled=false")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
    )
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    driver = webdriver.Chrome(options=options)
    try:
        # 1. Load amazon.in homepage so GLUX session/location context initializes
        driver.get("https://www.amazon.in/")
        time.sleep(2.0 + random.uniform(0.3, 0.8))

        # 2. Set Hyderabad pincode cleanly via Amazon GLUX endpoint
        glux_script = """
            const pincode = arguments[0];
            const cb = arguments[arguments.length - 1];
            fetch('/portal-migration/hz/glow/address-change?actionSource=glow', {
                method: 'POST',
                headers: {
                    'content-type': 'application/x-www-form-urlencoded;charset=UTF-8',
                    'x-requested-with': 'XMLHttpRequest'
                },
                body: `locationType=LOCATION_INPUT&zipCode=${encodeURIComponent(pincode)}&storeContext=generic&deviceType=web&pageType=Gateway&actionSource=glow`
            }).then(async r => cb({status: r.status, text: await r.text()}))
            .catch(e => cb({status: 0, error: String(e)}));
        """
        res = driver.execute_async_script(glux_script, PINCODE)
        if res.get("status") != 200 or PINCODE not in str(res.get("text", "")):
            raise RuntimeError(f"Failed to set Hyderabad {PINCODE} GLUX location: {res}")

        # 3. Navigate to the Amazon Now (Tez) storefront and verify 500006 store binding
        driver.get(START_URL)
        time.sleep(3.5 + random.uniform(0.5, 1.0))

        store_check = driver.execute_async_script("""
            const url = arguments[0];
            const cb = arguments[arguments.length - 1];
            fetch(url).then(async r => {
                const j = await r.json();
                const stores = ((j.data || {}).metadata || {}).stores || [];
                cb(stores.map(s => s.storeId));
            }).catch(() => cb([]));
        """, WARMUP_API)
        if not store_check or "15nCAr" in store_check and "15nCBy" not in store_check:
            raise RuntimeError(f"Tez session did not lock to Hyderabad {PINCODE} store: {store_check}")

        # 4. Collect all cookies
        chosen: dict[str, str] = {}
        for cookie in reversed(driver.get_cookies()):
            name, value = cookie.get("name"), cookie.get("value")
            if not name or value is None:
                continue
            chosen.setdefault(name, f"{name}={value}")

        cookie_string = "; ".join(reversed(list(chosen.values())))

        # Validate that at least the session-id is present
        if "session-id=" not in cookie_string:
            return None
        return cookie_string
    finally:
        driver.quit()


def _write_cookie_pool(sessions: list[str]) -> None:
    POOL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=POOL_PATH.parent, delete=False
    ) as temp_file:
        temp_file.write("\n".join(sessions) + "\n")
        temp_path = Path(temp_file.name)
    temp_path.replace(POOL_PATH)


def capture_session(*, verify: bool = True) -> str:
    """Launch real Chrome with persistent profile for interactive Amazon login & Hyderabad 500006 setup."""
    from playwright.sync_api import sync_playwright

    profile_dir = BACKEND_ROOT / ".chrome_profile" / "amazon_now"
    profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            channel="chrome",
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
            viewport={"width": 1280, "height": 800},
        )
        try:
            context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(START_URL, wait_until="domcontentloaded", timeout=30000)
            print("\n=== Amazon Now Interactive Session Capture ===")
            print("1. In the opened Chrome window, log in to your Amazon account (if needed).")
            print(f"2. Set your delivery location to Hyderabad ({PINCODE}).")
            print("3. Confirm Amazon Now (Tez) products are visible.")
            try:
                input("Press Enter here once ready to extract cookies... ")
            except EOFError:
                page.wait_for_timeout(5000)

            chosen: dict[str, str] = {}
            for cookie in context.cookies(["https://www.amazon.in"]):
                name, value = cookie.get("name"), cookie.get("value")
                if name and value is not None:
                    chosen[name] = f"{name}={value}"
            cookie_string = "; ".join(chosen.values())
        finally:
            context.close()

    if "session-id=" not in cookie_string:
        raise RuntimeError("No valid Amazon session-id cookie captured; please try again after logging in.")

    _write_cookie_pool([cookie_string])
    print(f"Saved interactive Amazon Now session cookie to {POOL_PATH}.")

    if verify:
        import requests
        from amazon_now.sync import CATEGORY_URL, HEADERS_BASE, load_categories, sync_live

        cats = load_categories()[:1]
        headers = dict(HEADERS_BASE)
        headers["cookie"] = cookie_string
        resp = requests.get(
            CATEGORY_URL,
            params={"nodeId": cats[0]["node_id"], "brandId": BRAND_ID, "offset": 1},
            headers=headers,
            timeout=20,
        )
        print(f"Verification request ({cats[0]['name']}): HTTP {resp.status_code}")
        if resp.status_code == 200:
            stats = sync_live(cats)
            print(f"1-category live sync verified: {stats}")
        else:
            raise RuntimeError(f"Amazon Now verification returned HTTP {resp.status_code}")

    return cookie_string


def build_cookie_pool(count: int = 3, delay: float = 2.0) -> int:
    """Capture ``count`` independent sessions and write them to the pool file."""
    sessions: list[str] = []
    for index in range(count):
        print(f"Capturing Amazon Now Hyderabad session {index + 1}/{count}...")
        try:
            session = capture_cookie()
        except Exception as exc:
            print(f"  Capture failed ({type(exc).__name__}): {exc}")
            session = None
        if session:
            sessions.append(session)
            print("  Valid session captured.")
        else:
            print("  Session invalid or missing session-id — skipped.")
        if index + 1 < count:
            time.sleep(delay)
    if not sessions:
        raise RuntimeError(
            "No valid Amazon Now sessions captured; existing cookie pool was preserved"
        )
    _write_cookie_pool(sessions)
    print(f"Saved {len(sessions)} session(s) to {POOL_PATH}.")
    return len(sessions)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--count",
        type=int,
        default=3,
        help="number of sessions to capture (default: 3)",
    )
    parser.add_argument(
        "--capture-session",
        action="store_true",
        help="launch real Chrome to log in interactively, save session cookies, and verify 1-category live sync",
    )
    args = parser.parse_args()
    if args.capture_session:
        capture_session(verify=True)
        return
    if args.count < 1:
        parser.error("--count must be at least 1")
    build_cookie_pool(args.count)


if __name__ == "__main__":
    main()
