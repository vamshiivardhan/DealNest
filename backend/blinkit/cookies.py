"""Generate a small, Hyderabad-localized Blinkit browser cookie pool."""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

POOL_PATH = Path(__file__).resolve().parent / "blinkit_cookie_pool.txt"
LATITUDE, LONGITUDE = "17.383259", "78.4385922"


def capture_cookie() -> str | None:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--incognito")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--window-size=1200,800")
    options.add_argument("--disable-gpu")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    driver = webdriver.Chrome(options=options)
    try:
        driver.execute_cdp_cmd("Emulation.setGeolocationOverride", {
            "latitude": float(LATITUDE), "longitude": float(LONGITUDE), "accuracy": 100,
        })
        driver.get("https://blinkit.com/robots.txt")
        time.sleep(1)
        for name, value in (("gr_1_lat", LATITUDE), ("gr_1_lon", LONGITUDE),
                            ("gr_1_locality", "Hyderabad")):
            driver.add_cookie({"name": name, "value": value, "domain": ".blinkit.com", "path": "/"})
        driver.get("https://blinkit.com/")
        time.sleep(4)
        chosen: dict[str, str] = {}
        for cookie in reversed(driver.get_cookies()):
            name, value = cookie.get("name"), cookie.get("value")
            if not name or value is None:
                continue
            if name == "gr_1_lat" and "28.413" in value:
                continue
            if name == "gr_1_lon" and "77.072" in value:
                continue
            chosen.setdefault(name, f"{name}={value}")
        value = "; ".join(reversed(list(chosen.values())))
        return value if "__cf_bm=" in value else None
    finally:
        driver.quit()


def build_cookie_pool(count: int = 5, delay: float = 1.5) -> int:
    sessions = []
    for index in range(count):
        print(f"Capturing Hyderabad session {index + 1}/{count}...")
        try:
            session = capture_cookie()
        except Exception as exc:
            print(f"  Capture failed ({type(exc).__name__}): {exc}")
            session = None
        if session:
            sessions.append(session)
            print("  Valid session captured.")
        if index + 1 < count:
            time.sleep(delay)
    if not sessions:
        raise RuntimeError("No valid sessions captured; existing cookie pool was preserved")
    POOL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=POOL_PATH.parent,
                                     delete=False) as temp_file:
        temp_file.write("\n".join(sessions) + "\n")
        temp_path = Path(temp_file.name)
    temp_path.replace(POOL_PATH)
    print(f"Saved {len(sessions)} session(s) to {POOL_PATH}.")
    return len(sessions)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=5, help="sessions to capture (default: 5)")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be at least 1")
    build_cookie_pool(args.count)


if __name__ == "__main__":
    main()
