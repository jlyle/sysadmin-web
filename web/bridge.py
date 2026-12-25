"""Glue between the web page and the game engine.

The page (app.js) calls api(name, json_args) and gets JSON back. The engine is the same
state.py / shell.py / story data as the Linux version; only the screen is different.
Runs in Pyodide in the browser, or in plain Python for the tests.
"""

import json
import os
import sys
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else "/"
for path in ("/engine", os.path.join(HERE, "..", "engine")):
    if os.path.isdir(path) and path not in sys.path:
        sys.path.insert(0, path)

from sysadmin_game import __version__  # noqa: E402
from sysadmin_game import shell as shell_mod  # noqa: E402
from sysadmin_game.shell import ExitGame, Shell  # noqa: E402
from sysadmin_game.state import TEMP_LIMIT, GameState, txt  # noqa: E402

SAVE_PATH = os.environ.get("SYSADMIN_SAVE", "/saves/save.json")

# Browser keys. Ctrl-W, Ctrl-R and Ctrl-D belong to the browser, so the web game doesn't use them.
WEB_KEYS = [
    ("Tab", "complete a command, file or service (twice lists the options)"),
    ("Up / Down", "scroll through earlier commands"),
    ("Ctrl-L", "clear the screen"),
    ("Ctrl-C / Esc", "cancel what you're typing"),
    ("Ctrl-U", "clear the line"),
    ("exit", "save and go back to the title screen"),
]
shell_mod.KEYS[:] = WEB_KEYS

_gs = None
_shell = None


def wrap(text, width):
    """Wrap a long line at word boundaries, keeping its indent (same as the terminal version)."""
    if width < 20 or len(text) <= width:
        return [text]
    indent = text[: len(text) - len(text.lstrip(" "))]
    return textwrap.wrap(text, width=width, subsequent_indent=indent + "  ", break_long_words=True,
                         break_on_hyphens=False) or [text]


def lines_out(lines, width):
    out = []
    for line in lines:
        style = line[1] if isinstance(line, tuple) else ""
        out += [[part, style] for part in wrap(txt(line), width)]
    return out


def summary(gs):
    where = "%s, story #%s" % (gs.story.get("town", "?"), gs.story.get("seed", "?"))
    if gs.game_over:
        return "Day %d, out of fuel (%s)" % (gs.day, where)
    if gs.act_complete:
        return "finished, %s ending (%s)" % (gs.ending.replace("_", " ").title() or "complete", where)
    return "Day %d of %d, %s" % (gs.day, gs.last_day(), where)


def prompt(gs):
    cur, cap = gs.power_load(), gs.capacity()
    load = ("%.1fkW UPS" % cur) if cap <= 0 else ("%.1f/%.0fkW" % (cur, cap))
    temp = gs.temperature()
    parts = [["[D%d " % gs.day, "dim"], [load, "err" if cap <= 0 or cur > cap else "dim"],
             [" %dC" % temp, "warn" if temp > TEMP_LIMIT else "dim"]]
    unread = gs.unread_count()
    if unread:
        parts.append([" mail:%d" % unread, "warn"])
    parts.append(["] ", "dim"])
    path = gs.cwd
    if path == "/root" or path.startswith("/root/"):
        path = "~" + path[5:]
    parts.append(["root@vault:%s# " % path, "sys"])
    return parts


def banner(gs):
    town = gs.story.get("town", "").upper()
    return [
        ("%s COUNTY IT  //  vault" % town, "sys"),
        ("Linux vault 6.1.0-county #1 SMP x86_64", "dim"),
        ("Last login: three years ago, give or take.", "dim"),
        ("Type your commands. '?' shows the keyboard menu, 'help' lists every command.", "dim"),
        ("Story #%s. Every new game is a different story." % gs.story.get("seed", "?"), "dim"),
    ]


def state(extra):
    extra.update(prompt=prompt(_gs), theme=_gs.theme, day=_gs.day)
    return extra


# ------------------------------------------------------------------ API

def info(args):
    gs = GameState(SAVE_PATH)
    return {"version": __version__, "save": summary(gs) if gs.load() else None}


def start(args):
    """args: {mode: "continue"|"new", seed: int|null, theme: str, width: int}"""
    global _gs, _shell
    width = int(args.get("width") or 99)
    _gs = GameState(SAVE_PATH)
    resumed = args.get("mode") == "continue" and _gs.load()
    if resumed:
        lines = [("Session restored. Story #%s, %s." % (_gs.story.get("seed"), _gs.story.get("town")), "dim")]
        intro = _gs.day_intro(False)
    else:
        _gs.delete_save()
        seed = args.get("seed")
        _gs.new_game(int(seed) if seed not in (None, "") else None)
        lines = banner(_gs)
        intro = _gs.day_intro(True)
    _gs.theme = args.get("theme") or _gs.theme
    _shell = Shell(_gs)
    _gs.save()
    return state({"lines": lines_out(lines, width), "story": lines_out(intro, width), "typewriter": not resumed})


def run(args):
    """args: {line: str, width: int}"""
    width = int(args.get("width") or 99)
    line = args.get("line", "")
    try:
        res = _shell.run(line)
    except ExitGame:
        _gs.save()
        return {"exit": True, "lines": [["Progress saved. The generator growls on without you. For now.", "dim"]]}
    _gs.save()
    narrative = line.strip().startswith(("endday", "reset"))
    return state({"lines": lines_out(res["lines"], width), "clear": res["clear"], "typewriter": narrative})


def complete(args):
    """args: {line: text before the cursor}. Returns the word being completed and its candidates."""
    line = args.get("line", "")
    cut = max(line.rfind(c) for c in " \t|") + 1
    text = line[cut:]
    try:
        matches = _shell.completions(line, text) if _shell else []
    except Exception:  # noqa: BLE001 - completion must never break typing
        matches = []
    return {"start": cut, "text": text, "matches": matches}


def export_save(args):
    try:
        with open(SAVE_PATH, encoding="utf-8") as f:
            return {"save": f.read()}
    except OSError:
        return {"save": None}


def import_save(args):
    data = args.get("save")
    os.makedirs(os.path.dirname(SAVE_PATH), exist_ok=True)
    if data:
        with open(SAVE_PATH, "w", encoding="utf-8") as f:
            f.write(data)
    elif os.path.exists(SAVE_PATH):
        os.remove(SAVE_PATH)
    return {"ok": True}


def keys(args):
    return {"keys": WEB_KEYS, "quick": shell_mod.QUICK + [("?", "keyboard menu, any time")]}


API = {f.__name__: f for f in (info, start, run, complete, export_save, import_save, keys)}


def api(name, args_json="{}"):
    """Single entry point for the page: api("run", '{"line": "ls"}') -> JSON string."""
    try:
        return json.dumps(API[name](json.loads(args_json or "{}")))
    except Exception as e:  # noqa: BLE001 - report to the page instead of dying silently
        import traceback
        return json.dumps({"error": "%s: %s" % (type(e).__name__, e), "trace": traceback.format_exc()})
