#!/bin/sh
# Copy the story engine from a checkout of jlyle/sysadmin (default: ../sysadmin).
# Only the engine is copied: state.py, shell.py and the story data. The terminal UI,
# title screen and window code stay in the desktop repo.
set -e
SRC="${1:-$(dirname "$0")/../../sysadmin}"
DEST="$(dirname "$0")/../engine/sysadmin_game"
[ -f "$SRC/sysadmin_game/state.py" ] || { echo "no sysadmin checkout at $SRC" >&2; exit 1; }
rm -rf "$DEST"
mkdir -p "$DEST"
cp "$SRC/sysadmin_game/__init__.py" "$SRC/sysadmin_game/state.py" "$SRC/sysadmin_game/shell.py" "$DEST/"
cp -r "$SRC/sysadmin_game/data" "$DEST/data"
( cd "$SRC" && git rev-parse --short HEAD 2>/dev/null ) > "$DEST/SOURCE" || echo unknown > "$DEST/SOURCE"
echo "Engine synced from $SRC ($(cat "$DEST/SOURCE"))"
