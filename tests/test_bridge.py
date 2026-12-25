"""Tests for web/bridge.py in plain Python (no browser)."""
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
os.environ["SYSADMIN_SAVE"] = os.path.join(TMP, "save.json")
sys.path[:0] = [os.path.join(ROOT, "web"), os.path.join(ROOT, "engine")]
import bridge  # noqa: E402


def api(name, **args):
    out = json.loads(bridge.api(name, json.dumps(args)))
    assert "error" not in out, out
    return out


class BridgeTest(unittest.TestCase):
    def setUp(self):
        api("import_save", save=None)

    def test_new_game_and_commands(self):
        self.assertIsNone(api("info")["save"])
        r = api("start", mode="new", seed=48217, width=80)
        self.assertIn("HALVORSEN FALLS", r["lines"][0][0])
        self.assertTrue(r["typewriter"])
        self.assertEqual(r["prompt"][-1], ["root@vault:~# ", "sys"])
        r = api("run", line="?", width=80)
        self.assertIn("Ctrl-L", json.dumps(r["lines"]))
        self.assertNotIn("Ctrl-R", json.dumps(r["lines"]))
        self.assertTrue(all(len(t) <= 80 for t, _ in r["lines"]))
        self.assertTrue(api("run", line="clear")["clear"])
        self.assertTrue(api("run", line="endday")["typewriter"])
        self.assertEqual(api("run", line="exit")["exit"], True)
        self.assertIn("story #48217", api("info")["save"])

    def test_completion(self):
        api("start", mode="new", seed=1)
        r = api("complete", line="systemctl sta")
        self.assertEqual(r["start"], 10)
        self.assertEqual(sorted(r["matches"]), ["start ", "status "])
        self.assertIn("README ", api("complete", line="cat RE")["matches"])

    def test_save_round_trip(self):
        api("start", mode="new", seed=77)
        api("run", line="systemctl start genset")
        save = api("export_save")["save"]
        api("import_save", save=None)
        self.assertIsNone(api("info")["save"])
        api("import_save", save=save)
        r = api("start", mode="continue")
        self.assertIn("Session restored", r["lines"][0][0])
        self.assertFalse(r["typewriter"])

    def test_theme_command(self):
        api("start", mode="new", seed=5, theme="green")
        self.assertEqual(api("run", line="theme amber")["theme"], "amber")

    def test_errors_are_reported(self):
        self.assertIn("error", json.loads(bridge.api("nope")))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
