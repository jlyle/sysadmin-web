#!/usr/bin/env python3
"""Build the static site into dist/: the page files plus engine.zip (engine + bridge.py)."""
import os
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, sys.argv[1] if len(sys.argv) > 1 else "dist")


def main():
    shutil.rmtree(DIST, ignore_errors=True)
    os.makedirs(DIST)
    for name in ("index.html", "style.css", "app.js", "icon.svg"):
        shutil.copy(os.path.join(ROOT, "web", name), DIST)
    with zipfile.ZipFile(os.path.join(DIST, "engine.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        z.write(os.path.join(ROOT, "web", "bridge.py"), "web/bridge.py")
        for base, dirs, files in os.walk(os.path.join(ROOT, "engine")):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                path = os.path.join(base, f)
                z.write(path, os.path.relpath(path, ROOT))
    open(os.path.join(DIST, ".nojekyll"), "w").close()
    print("Built %s" % DIST)


if __name__ == "__main__":
    main()
