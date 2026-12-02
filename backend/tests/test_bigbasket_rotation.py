"""Regression test for a transient block during Chrome session rotation."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from bigbasket import sync


class RotationTest(unittest.TestCase):
    def test_rotation_retries_and_counts_403(self):
        class Response:
            def __init__(self, status):
                self.status = status

            def text(self):
                return "blocked response"

        class Page:
            def __init__(self, context):
                self.context = context

            def goto(self, url, **kwargs):
                return Response(403 if '/cl/' in url and self.context.number == 2 else 200)

            def evaluate(self, script, arg):
                return [{"pg": n, "status": 200, "ssr": {"tabs": [{"product_info": {"products": [{}]}}]}} for n in arg["pages"]]

            def wait_for_timeout(self, ms):
                pass

        class Context:
            def __init__(self, number):
                self.number = number
                self.pages = [Page(self)]

            def route(self, *args): pass
            def add_cookies(self, *args): pass
            def close(self): pass
            def cookies(self, *args): return []

        class Playwright:
            def __init__(self):
                self.chromium = self
                self.count = 0

            def __enter__(self): return self
            def __exit__(self, *args): pass

            def launch_persistent_context(self, **kwargs):
                self.count += 1
                return Context(self.count)

        module = types.ModuleType("playwright.sync_api")
        module.sync_playwright = Playwright
        ssr = {"tabs": [{"product_info": {"products": [{}], "number_of_pages": 13}}]}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(sync, "BACKEND_ROOT", Path(directory)), \
             patch.dict(sys.modules, {"playwright.sync_api": module}), \
             patch.object(sync, "_extract_ssr_data", return_value=ssr), \
             patch.object(sync, "extract_products", side_effect=lambda *args, **kwargs: [{"product_id": "1", "url": "x"}]), \
             patch.object(sync.time, "sleep"):
            _, meta = sync.scrape_playwright(["test-category"], headless=True, commit_per_category=False)
        self.assertEqual(meta["http_403_hits"], 1)
        self.assertEqual(meta["pages_scraped"], 13)
        self.assertEqual(meta["failed_categories"], [])


if __name__ == "__main__":
    unittest.main()
