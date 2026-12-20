#!/usr/bin/env bash
# Stage a machine-local AppDir for Agent Desk and build an AppImage when appimagetool is available.
# Requirements: an existing .venv in this checkout (or AGENT_DESK_VENV), Linux x86_64, and
# appimagetool on PATH (or APPIMAGETOOL=/path/to/appimagetool) to finish the AppImage file.
# Note: the staged venv uses the local Python interpreter, so build on the oldest distro you target.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
VERSION="$(sed -n 's/^version = "\([^"]*\)".*/\1/p' "$ROOT_DIR/pyproject.toml" | head -n 1)"
ARCH="${ARCH:-x86_64}"
VENV="${AGENT_DESK_VENV:-$ROOT_DIR/.venv}"
OUT_DIR="$ROOT_DIR/dist"
APPDIR="$OUT_DIR/AgentDesk.AppDir"
OUT="$OUT_DIR/agent-desk-${VERSION}-${ARCH}.AppImage"

if [[ ! -x "$VENV/bin/python" ]]; then
  echo "build-appimage: virtual environment not found at $VENV" >&2
  echo "  python3 -m venv \"$ROOT_DIR/.venv\" && \"$ROOT_DIR/.venv/bin/pip\" install -e \"$ROOT_DIR\"" >&2
  exit 1
fi
if [[ ! -f "$ROOT_DIR/packaging/AppRun" || ! -f "$ROOT_DIR/packaging/agent-desk.desktop.in" ]]; then
  echo "build-appimage: packaging/AppRun and packaging/agent-desk.desktop.in are required" >&2
  exit 1
fi

rm -rf "$APPDIR" "$OUT"
mkdir -p \
  "$APPDIR/usr/bin" \
  "$APPDIR/usr/lib" \
  "$APPDIR/usr/src" \
  "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/scalable/apps"

cp -a "$VENV" "$APPDIR/usr/venv"
cp -a "$ROOT_DIR/src/." "$APPDIR/usr/src/"
cp "$ROOT_DIR/README.md" "$ROOT_DIR/LICENSE" "$ROOT_DIR/pyproject.toml" "$APPDIR/usr/src/"
cp "$ROOT_DIR/packaging/AppRun" "$APPDIR/AppRun"
chmod 755 "$APPDIR/AppRun"
cp "$ROOT_DIR/assets/agent-desk.svg" "$APPDIR/agent-desk.svg"
cp "$ROOT_DIR/assets/agent-desk.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/agent-desk.svg"
sed -e 's|@EXEC@|AppRun|g' -e 's|@ICON@|agent-desk|g' \
  "$ROOT_DIR/packaging/agent-desk.desktop.in" > "$APPDIR/agent-desk.desktop"
cp "$APPDIR/agent-desk.desktop" "$APPDIR/usr/share/applications/agent-desk.desktop"
chmod 644 "$APPDIR/agent-desk.desktop" "$APPDIR/usr/share/applications/agent-desk.desktop"

TOOL="${APPIMAGETOOL:-}"
if [[ -z "$TOOL" ]] && command -v appimagetool >/dev/null 2>&1; then
  TOOL="$(command -v appimagetool)"
fi
if [[ -z "$TOOL" || ! -x "$TOOL" ]]; then
  echo "AppDir staged at: $APPDIR" >&2
  echo "Install appimagetool (or set APPIMAGETOOL=/path/to/appimagetool), then run this script again." >&2
  exit 0
fi

ARCH="$ARCH" "$TOOL" "$APPDIR" "$OUT"
echo "Built: $OUT"
