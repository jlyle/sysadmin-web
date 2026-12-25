# Sysadmin at the End of the World — web version

Keep a dying town online, one terminal command at a time — now in your browser.

**Play:** https://jlyle.github.io/sysadmin-web/

This is the browser edition of [Sysadmin at the End of the World](https://github.com/jlyle/sysadmin), the Linux terminal story game. It runs the same story engine (the same Python code and story data) inside the page with [Pyodide](https://pyodide.org), so there's no server: GitHub Pages hosts it for free, and every new game is still a different story.

## Playing

- Type Linux commands at the prompt, just like the desktop version: `help`, `mail`, `cat README`, `systemctl start genset`, `power`, `endday`.
- `?` on an empty line opens the keyboard menu. `hint` (or `tess`) asks for help when you're stuck.
- **Tab** completes commands, files and services (press it twice to list the options). **Up/Down** goes through earlier commands. **Ctrl-L** clears the screen, **Esc** or **Ctrl-C** cancels the line, and `exit` goes back to the title screen.
- Your game saves in the browser after every command (the browser's local storage), so you can close the tab and continue later. Each browser keeps its own save. Clearing site data deletes it.
- Settings on the title screen: green, amber or plain theme, and typewriter or instant text.

The first visit downloads Python for the browser (about 10 MB, from cdn.jsdelivr.net). After that, the browser caches it.

## How it works

| Path | What it is |
|---|---|
| `engine/sysadmin_game/` | The story engine, copied from the desktop repo: `state.py`, `shell.py` and the story data. Don't edit it here. |
| `web/bridge.py` | Connects the page to the engine: start a game, run a command, Tab completion, saves. |
| `web/index.html`, `style.css`, `app.js` | The title screen and the terminal. |
| `tools/build.py` | Builds the site into `dist/`, with the engine and bridge packed into `engine.zip`. |
| `tools/sync-engine.sh` | Copies the engine from a checkout of `jlyle/sysadmin`. |
| `tools/serve_test.py` | Local test server: serves `dist/` and runs the bridge in normal Python, so you can try the page without Pyodide. |
| `.github/workflows/pages.yml` | Tests the site, then publishes it to GitHub Pages on every push to `main`. |

### Updating the story after a change to the desktop game

```bash
cd ~/git/sysadmin-web          # next to your sysadmin checkout
tools/sync-engine.sh ../sysadmin
git commit -am "Sync engine from sysadmin $(cat engine/sysadmin_game/SOURCE)"
git push                       # the workflow publishes the new version
```

### Running it locally

```bash
python3 tools/build.py
python3 -m http.server -d dist 8000      # real Pyodide (needs internet)
# or, offline, using the bridge in normal Python:
python3 tools/serve_test.py 8765         # then open http://localhost:8765/?local
```

### Tests

```bash
python3 -m unittest tests.test_bridge                       # engine bridge, plain Python
python3 -m unittest tests.test_web                          # the page in headless Chrome (pip install playwright)
SYSADMIN_PYODIDE_TEST=1 python3 -m unittest tests.test_pyodide   # real Pyodide, needs internet
```

GitHub Actions runs all three before each publish and keeps a screenshot of the real-Pyodide run as an artifact.

## License

MIT, same as the desktop game.
