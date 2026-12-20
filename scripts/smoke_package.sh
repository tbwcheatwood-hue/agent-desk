#!/usr/bin/env bash
# Smoke-test packaged Linux artifacts under dist/ without touching the user's home.
# Usage: scripts/smoke_package.sh [dist-dir]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
DIST="$(cd "${1:-$ROOT_DIR/dist}" && pwd)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/agent-desk-package-smoke.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

shopt -s nullglob
DEBS=("$DIST"/agent-desk_*.deb)
APPIMAGES=("$DIST"/agent-desk-*.AppImage)
if [[ ${#DEBS[@]} -eq 0 ]]; then
  echo "smoke_package: no .deb found under $DIST" >&2
  exit 1
fi
if [[ ${#APPIMAGES[@]} -eq 0 ]]; then
  echo "smoke_package: no AppImage found under $DIST" >&2
  exit 1
fi

DEB="${DEBS[0]}"
APPIMAGE="${APPIMAGES[0]}"

echo "Checking Debian package: $DEB"
dpkg-deb --info "$DEB" >/dev/null
CONTENTS="$(dpkg-deb --contents "$DEB")"
grep -q '/opt/agent-desk/src/agent_desk/app.py' <<<"$CONTENTS"
grep -q '/usr/bin/agent-desk' <<<"$CONTENTS"
dpkg-deb -x "$DEB" "$TMP/deb"
test -x "$TMP/deb/usr/bin/agent-desk"
test -f "$TMP/deb/usr/share/applications/agent-desk.desktop"
if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$TMP/deb/usr/share/applications/agent-desk.desktop"
fi
if command -v python3 >/dev/null 2>&1 && python3 -c 'import httpx, yaml' >/dev/null 2>&1; then
  PYTHONPATH="$TMP/deb/opt/agent-desk/src" python3 -m agent_desk.app --version
else
  echo "Skipping extracted .deb runtime check (system Python lacks httpx/PyYAML)."
fi

echo "Checking AppImage: $APPIMAGE"
chmod +x "$APPIMAGE"
(
  cd "$TMP"
  "$APPIMAGE" --appimage-extract >/dev/null
)
test -x "$TMP/squashfs-root/AppRun"
"$TMP/squashfs-root/AppRun" --version
SMOKE_HOME="$TMP/home"
mkdir -p "$SMOKE_HOME"
set +e
PYTHONPATH= AGENT_DESK_HOME="$SMOKE_HOME" AGENT_DESK_AUTOSTART=0 QT_QPA_PLATFORM=offscreen timeout 5 \
  "$TMP/squashfs-root/AppRun" --home "$SMOKE_HOME" --no-autostart >"$TMP/appimage-startup.log" 2>&1
CODE=$?
set -e
if [[ "$CODE" -ne 124 ]]; then
  echo "smoke_package: AppRun offscreen startup exited with $CODE (expected timeout 124)" >&2
  tail -20 "$TMP/appimage-startup.log" >&2 || true
  exit 1
fi
echo "smoke_package: OK"
