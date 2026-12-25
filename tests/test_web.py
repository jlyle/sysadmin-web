"""Browser test: drive the real page in headless Chrome.

The page talks to tools/serve_test.py (the same bridge.py, in normal Python) instead of
loading Pyodide from the CDN, so this runs offline. Needs: pip install playwright, and a
Chrome/Chromium (set CHROME=/path/to/chrome if playwright's own browser isn't installed).

    python3 tools/build.py && python3 -m unittest tests.test_web
"""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipIf(sync_playwright is None, "playwright not installed")
class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run([sys.executable, os.path.join(ROOT, "tools", "build.py")], check=True, stdout=subprocess.DEVNULL)
        cls.port = free_port()
        cls.tmp = tempfile.mkdtemp()
        env = dict(os.environ, SYSADMIN_SAVE=os.path.join(cls.tmp, "save.json"))
        cls.server = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "serve_test.py"), str(cls.port)], env=env)
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", cls.port), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        cls.pw = sync_playwright().start()
        exe = os.environ.get("CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
        cls.browser = cls.pw.chromium.launch(executable_path=exe) if exe else cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.terminate()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def open(self, context=None):
        context = context or self.browser.new_context(viewport={"width": 1100, "height": 800})
        context.add_init_script("window.SYSADMIN_TEST_API = '/api';")
        context.route("https://cdn.jsdelivr.net/**", lambda route: route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("http://127.0.0.1:%d/" % self.port)
        page.wait_for_selector('#panel-main button[data-go="new"]:not([disabled])')
        page.wait_for_function("document.getElementById('status').textContent === ''")
        return page, errors

    def out(self, page):
        return page.inner_text("#out")

    def type_cmd(self, page, text):
        page.fill("#cmd", text)
        page.press("#cmd", "Enter")
        page.wait_for_selector("#line:not([hidden])")

    def test_play_session(self):
        page, errors = self.open()
        page.click("#panel-main >> text=Settings")
        page.click('[data-setting="text"] button[data-value="instant"]')
        page.click('#panel-settings button[data-go="back"]')

        page.click('#panel-main button[data-go="replay"]')
        page.fill("#seed", "48217")
        page.press("#seed", "Enter")
        page.wait_for_selector("#line:not([hidden])")
        self.assertIn("HALVORSEN FALLS COUNTY IT", self.out(page))
        self.assertIn("root@vault:~#", page.inner_text("#prompt"))
        self.assertTrue(page.evaluate("document.activeElement.id === 'cmd'"))

        # '?' on an empty line opens the keyboard menu without Enter
        page.keyboard.press("?")
        page.wait_for_selector("#line:not([hidden])")
        self.assertIn("KEYBOARD", self.out(page))
        self.assertIn("QUICK COMMANDS", self.out(page))

        # Tab completion: unique match, then a double Tab listing
        page.fill("#cmd", "stat")
        page.press("#cmd", "Tab")
        page.wait_for_function("document.getElementById('cmd').value === 'status '")
        page.press("#cmd", "Enter")
        page.wait_for_selector("#line:not([hidden])")
        self.assertIn("Objective:", self.out(page))
        page.fill("#cmd", "systemctl st")
        page.press("#cmd", "Tab")
        page.press("#cmd", "Tab")
        page.wait_for_function("document.getElementById('out').innerText.includes('stop')")
        self.assertIn("start", self.out(page).splitlines()[-1])

        # history
        page.fill("#cmd", "")
        page.press("#cmd", "ArrowUp")
        self.assertEqual(page.input_value("#cmd"), "status")
        page.press("#cmd", "Escape")
        self.assertEqual(page.input_value("#cmd"), "")

        self.type_cmd(page, "mail 1")
        self.assertIn("From:", self.out(page))
        self.type_cmd(page, "theme amber")
        self.assertIn("theme-amber", page.get_attribute("body", "class"))

        page.screenshot(path=os.path.join(self.tmp, "game.png"))
        self.type_cmd(page, "clear")
        self.assertEqual(self.out(page).strip(), "")

        # the save survives a reload and shows on the title screen
        self.assertIsNotNone(page.evaluate("localStorage.getItem('sysadmin.save')"))
        page.reload()
        page.wait_for_selector('#panel-main button[data-go="continue"]:not([hidden]):not([disabled])')
        self.assertIn("Day 1 of 36, Halvorsen Falls, story #48217", page.inner_text("#save-info"))
        self.assertIn("theme-amber", page.get_attribute("body", "class"))
        page.keyboard.press("c")
        page.wait_for_selector("#line:not([hidden])")
        self.assertIn("Session restored", self.out(page))

        page.fill("#cmd", "exit")
        page.press("#cmd", "Enter")
        page.wait_for_selector("#title:not([hidden])")
        self.assertEqual(errors, [])

    def test_new_story_confirm_and_keys(self):
        page, errors = self.open()
        page.evaluate("localStorage.clear()")
        page.click('#panel-main button[data-go="keys"]')
        self.assertIn("Tab", page.inner_text("#keys-table"))
        self.assertIn("endday", page.inner_text("#quick-table"))
        page.keyboard.press("b")
        page.click('#panel-main button[data-go="new"]')
        page.wait_for_selector("#term:not([hidden])")
        page.wait_for_selector("#line:not([hidden])", timeout=60000)  # typewriter intro
        page.fill("#cmd", "exit")
        page.press("#cmd", "Enter")
        page.wait_for_selector('#panel-main button[data-go="continue"]:not([hidden])')
        page.click('#panel-main button[data-go="new"]')
        self.assertTrue(page.is_visible("#panel-confirm"))
        page.keyboard.press("b")
        self.assertTrue(page.is_visible("#panel-main"))
        self.assertEqual(errors, [])

    def test_phone_width(self):
        ctx = self.browser.new_context(viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True)
        page, errors = self.open(ctx)
        page.click("#panel-main >> text=Settings")
        page.click('[data-setting="text"] button[data-value="instant"]')
        page.click('#panel-settings button[data-go="back"]')
        page.click('#panel-main button[data-go="new"]')
        page.wait_for_selector("#line:not([hidden])")
        widest = page.evaluate("Math.max(...[...document.querySelectorAll('#out div')].map(d => d.scrollWidth))")
        self.assertLessEqual(widest, 390)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
