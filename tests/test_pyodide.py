"""End-to-end check with real Pyodide from the CDN (needs internet). CI runs it with
SYSADMIN_PYODIDE_TEST=1 against the built site before publishing it."""
import functools
import http.server
import os
import shutil
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(os.environ.get("SYSADMIN_PYODIDE_TEST") == "1", "set SYSADMIN_PYODIDE_TEST=1 (needs internet)")
class PyodideTest(unittest.TestCase):
    def test_real_engine_in_browser(self):
        from playwright.sync_api import sync_playwright
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=os.path.join(ROOT, "dist"))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        exe = os.environ.get("CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script("localStorage.setItem('sysadmin.settings', '{\"text\":\"instant\"}')")
            page.goto("http://127.0.0.1:%d/" % server.server_address[1])
            page.wait_for_selector('#panel-main button[data-go="new"]:not([disabled])', timeout=120000)
            self.assertEqual(page.inner_text("#status"), "", page.inner_text("#status"))
            page.click('#panel-main button[data-go="new"]')
            page.wait_for_selector("#line:not([hidden])", timeout=30000)
            page.fill("#cmd", "status")
            page.press("#cmd", "Enter")
            page.wait_for_selector("#line:not([hidden])")
            self.assertIn("Objective:", page.inner_text("#out"))
            self.assertIsNotNone(page.evaluate("localStorage.getItem('sysadmin.save')"))
            page.screenshot(path=os.path.join(ROOT, "dist-screenshot.png"))
            browser.close()
        server.shutdown()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
