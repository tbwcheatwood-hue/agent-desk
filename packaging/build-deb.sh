#!/usr/bin/env bash
# Build a small Debian package for Agent Desk using the system Python runtime.
# The package installs source under /opt/agent-desk and depends on distro Python
# packages for PySide6, httpx, and PyYAML. Run from anywhere; output goes to dist/.
#
# Support matrix:
#   Debian package support is verified ONLY on distributions that ship
#   python3-pyside6.qtwidgets and pass install + launch (verified in CI on
#   debian:trixie). Ubuntu 24.04 does NOT ship python3-pyside6.qtwidgets;
#   Ubuntu 24.04 users should use the bundled AppImage built by
#   packaging/build-appimage.sh instead.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
VERSION="$(sed -n 's/^version = "\([^"]*\)".*/\1/p' "$ROOT_DIR/pyproject.toml" | head -n 1)"
ARCH="${ARCH:-$(dpkg --print-architecture)}"
OUT_DIR="$ROOT_DIR/dist"
STAGE="$OUT_DIR/deb/agent-desk_${VERSION}_${ARCH}"
OUT="$OUT_DIR/agent-desk_${VERSION}_${ARCH}.deb"

for tool in dpkg-deb dpkg; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "build-deb: missing required tool: $tool" >&2
    exit 1
  fi
done

if [[ ! -f "$ROOT_DIR/packaging/agent-desk.desktop.in" || ! -f "$ROOT_DIR/assets/agent-desk.svg" ]]; then
  echo "build-deb: packaging/agent-desk.desktop.in and assets/agent-desk.svg are required" >&2
  exit 1
fi

rm -rf "$STAGE" "$OUT"
mkdir -p \
  "$STAGE/DEBIAN" \
  "$STAGE/opt/agent-desk" \
  "$STAGE/usr/bin" \
  "$STAGE/usr/share/applications" \
  "$STAGE/usr/share/icons/hicolor/scalable/apps" \
  "$STAGE/usr/share/icons/hicolor/256x256/apps" \
  "$STAGE/usr/share/doc/agent-desk"

cp -a "$ROOT_DIR/src" "$STAGE/opt/agent-desk/src"
cp -a "$ROOT_DIR/assets" "$STAGE/opt/agent-desk/assets"
cp -a "$ROOT_DIR/packaging" "$STAGE/opt/agent-desk/packaging"
find "$STAGE/opt/agent-desk/src" -type d \( -name __pycache__ -o -name '*.egg-info' \) -prune -exec rm -rf {} +
cp "$ROOT_DIR/README.md" "$ROOT_DIR/LICENSE" "$ROOT_DIR/pyproject.toml" "$STAGE/opt/agent-desk/"
cp "$ROOT_DIR/assets/agent-desk.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/agent-desk.svg"
cp "$ROOT_DIR/assets/agent-desk.png" "$STAGE/usr/share/icons/hicolor/256x256/apps/agent-desk.png"
cp "$ROOT_DIR/README.md" "$ROOT_DIR/LICENSE" "$STAGE/usr/share/doc/agent-desk/"
if [[ -f "$ROOT_DIR/CHANGELOG.md" ]]; then
  cp "$ROOT_DIR/CHANGELOG.md" "$STAGE/opt/agent-desk/"
  cp "$ROOT_DIR/CHANGELOG.md" "$STAGE/usr/share/doc/agent-desk/"
fi
if [[ -d "$ROOT_DIR/docs" ]]; then
  cp -a "$ROOT_DIR/docs" "$STAGE/usr/share/doc/agent-desk/docs"
  find "$STAGE/usr/share/doc/agent-desk/docs" -type f -name '*.png' -delete
fi

cat > "$STAGE/usr/bin/agent-desk" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="/opt/agent-desk/src${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m agent_desk.app "$@"
EOF
chmod 755 "$STAGE/usr/bin/agent-desk"

sed -e 's|@EXEC@|agent-desk|g' -e 's|@ICON@|agent-desk|g' \
  "$ROOT_DIR/packaging/agent-desk.desktop.in" > "$STAGE/usr/share/applications/agent-desk.desktop"
chmod 644 "$STAGE/usr/share/applications/agent-desk.desktop"
if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "$STAGE/usr/share/applications/agent-desk.desktop"
fi

cat > "$STAGE/usr/share/doc/agent-desk/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: agent-desk
Upstream-Contact: MothMan <349509879+tbwcheatwood-hue@users.noreply.github.com>
Source: https://github.com/tbwcheatwood-hue/agent-desk
Files: *
Copyright: 2026 MothMan
License: MIT
EOF

INSTALLED_SIZE="$(du -sk "$STAGE/opt" "$STAGE/usr" | awk '{sum += $1} END {print sum}')"
cat > "$STAGE/DEBIAN/control" <<EOF
Package: agent-desk
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Maintainer: MothMan <349509879+tbwcheatwood-hue@users.noreply.github.com>
Installed-Size: ${INSTALLED_SIZE}
Depends: python3 (>= 3.11), python3-pyside6.qtwidgets | python3-pyside6, python3-httpx, python3-yaml, libegl1, libgl1, libxkbcommon0
Homepage: https://github.com/tbwcheatwood-hue/agent-desk
Description: Personal and Coding agent workspace on the real Hermes runtime
 Agent Desk is a Linux-first PySide6 desktop app with separate Personal and
 Coding workspaces. Coding uses approval-gated Tim's MCP Bridge runs with
 enforced Ask, Plan, and Build modes and verified named checks.
EOF

dpkg-deb --build --root-owner-group "$STAGE" "$OUT"
echo "Built: $OUT"
echo "Note: .deb support is verified only on distributions shipping python3-pyside6.qtwidgets (e.g. debian:trixie), not Ubuntu 24.04. Ubuntu 24.04 uses the bundled AppImage."
