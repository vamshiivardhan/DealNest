import argparse
from pathlib import Path
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from selenium import webdriver
from selenium.webdriver.chrome.options import Options

file_lock = threading.Lock()
OUTPUT_FILE = Path(__file__).resolve().parent / "bb_cookie_pool.txt"


def capture_hyderabad_cookie_worker(worker_id, headless=False):
    chrome_options = Options()
    if headless:
        chrome_options.add_argument("--headless=new")
        chrome_options.add_argument(
            "--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    chrome_options.add_argument("--incognito")
    if not headless:
        chrome_options.add_argument("--window-position=-32000,-32000")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument("--window-size=1200,800")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--blink-settings=imagesEnabled=false")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option("useAutomationExtension", False)

    driver = webdriver.Chrome(options=chrome_options)
    if not headless:
        try:
            win = driver.execute_cdp_cmd("Browser.getWindowForTarget", {})
            driver.execute_cdp_cmd(
                "Browser.setWindowBounds",
                {"windowId": win["windowId"], "bounds": {"windowState": "minimized"}},
            )
        except Exception:
            try:
                driver.minimize_window()
            except Exception:
                pass
    cookie_string = None

    try:
        driver.get("https://www.bigbasket.com/")
        time.sleep(3.5)

        # Inject Hyderabad 500006 (SBI Colony, Gudimalkapur) Coordinates + BB NOW Context
        driver.add_cookie({"name": "_bb_cid", "value": "3", "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({"name": "_bb_pin_code", "value": "500006", "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({"name": "is_global", "value": "0", "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({"name": "xentrycontext", "value": "bbnow", "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({"name": "xentrycontextid", "value": "10", "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({"name": "_bb_lat_long", "value": '"MTcuMzgzMjU5fDc4LjQzODU5MjI="', "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({"name": "_bb_sa_ids", "value": "14761,21951,23278,31099", "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({"name": "_bb_cda_sa_info", "value": "djIuY2RhX3NhLjEwLjE0NzYxLDIxOTUxLDIzMjc4LDMxMDk5", "domain": ".bigbasket.com", "path": "/"})
        driver.add_cookie({
            "name": "_bb_addressinfo",
            "value": "MTcuMzgzMjU5fDc4LjQzODU5MjJ8U0JJIENvbG9ueSwgR3VkaW1hbGthcHVyfDUwMDAwNnxIeWRlcmFiYWR8MXxmYWxzZXx0cnVlfHRydWV8QmlnYmFza2V0ZWVy",
            "domain": ".bigbasket.com",
            "path": "/",
        })

        driver.refresh()
        time.sleep(3.0)

        selenium_cookies = driver.get_cookies()
        if selenium_cookies:
            # Keep the newest value per cookie name to avoid duplicate default cookies
            deduped = {c["name"]: c["value"] for c in selenium_cookies}
            if "csrftoken" in deduped or "_bb_vid" in deduped:
                cookie_string = "; ".join(f"{k}={v}" for k, v in deduped.items())

    except Exception:
        pass
    finally:
        driver.quit()

    return cookie_string


def build_hyderabad_pool(target_total=50, max_simultaneous_workers=1, headless=False):
    print("Starting BB NOW token initialization engine (Hyderabad 500006)...")
    success_count = 0
    sessions = []

    with ThreadPoolExecutor(max_workers=max_simultaneous_workers) as executor:
        futures = {
            executor.submit(capture_hyderabad_cookie_worker, i, headless): i
            for i in range(1, target_total + 1)
        }

        for future in as_completed(futures):
            try:
                cookie_res = future.result()
                if cookie_res and "bbnow" in cookie_res and ("csrftoken=" in cookie_res or "_bb_vid=" in cookie_res):
                    with file_lock:
                        success_count += 1
                        sessions.append(cookie_res)
                        print(f"[{success_count}/{target_total}] Compiled BB NOW session.")
            except Exception:
                pass
            time.sleep(1.75)

    if not sessions:
        raise RuntimeError("No valid BB NOW sessions with server cookies captured; existing cookie pool preserved.")
    OUTPUT_FILE.write_text("\n".join(sessions) + "\n", encoding="utf-8")
    print(f"Saved {len(sessions)} BB NOW session(s) to {OUTPUT_FILE}.")
    return len(sessions)


def main():
    parser = argparse.ArgumentParser(description="Generate Hyderabad (500006) BigBasket NOW cookie pool.")
    parser.add_argument("--count", type=int, default=50, help="number of sessions to capture (default: 50)")
    parser.add_argument("--workers", type=int, default=1, help="concurrent browser workers (default: 1)")
    parser.add_argument("--headless", action="store_true", help="run Chrome headless (not recommended: Akamai may skip server cookies)")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be at least 1")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    build_hyderabad_pool(
        target_total=args.count,
        max_simultaneous_workers=args.workers,
        headless=args.headless,
    )


if __name__ == "__main__":
    main()