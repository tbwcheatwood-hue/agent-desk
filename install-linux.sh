#!/usr/bin/env bash
# Install per-user launchers for Agent Desk (no sudo, no system files).
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${HOME}/.local/share/applications"
mkdir -p "$BIN_DIR" "$APP_DIR"

if [[ ! -x "$HERE/.venv/bin/python" ]]; then
  echo "Create the app environment first:"
  echo "  python3 -m venv \"$HERE/.venv\" && \"$HERE/.venv/bin/pip\" install -e \"$HERE\""
  exit 1
fi

chmod +x "$HERE/bin/agent-desk"
ln -sfn "$HERE/bin/agent-desk" "$BIN_DIR/agent-desk"
sed -e "s|@EXEC@|$HERE/bin/agent-desk|g" -e "s|@ICON@|$HERE/assets/agent-desk.svg|g" \
  "$HERE/packaging/agent-desk.desktop.in" > "$APP_DIR/agent-desk.desktop"
chmod 644 "$APP_DIR/agent-desk.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi

# Desktop shortcut, when this user has a Desktop folder.
DESKTOP_DIR=""
if command -v xdg-user-dir >/dev/null 2>&1; then
  DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
fi
if [[ -z "$DESKTOP_DIR" || "$DESKTOP_DIR" == "$HOME" ]]; then
  DESKTOP_DIR="$HOME/Desktop"
fi
if [[ -d "$DESKTOP_DIR" ]]; then
  install -m 755 "$APP_DIR/agent-desk.desktop" "$DESKTOP_DIR/agent-desk.desktop"
  # GNOME/Nautilus asks for this before it runs a desktop file. Other desktops ignore it.
  if command -v gio >/dev/null 2>&1; then
    gio set "$DESKTOP_DIR/agent-desk.desktop" metadata::trusted true >/dev/null 2>&1 || true
  fi
fi

echo "Installed:"
echo "  launcher: $BIN_DIR/agent-desk"
echo "  desktop entry: $APP_DIR/agent-desk.desktop"
if [[ -f "$DESKTOP_DIR/agent-desk.desktop" ]]; then
  echo "  desktop shortcut: $DESKTOP_DIR/agent-desk.desktop"
fi
echo "Start it with: agent-desk   (ensure ~/.local/bin is on your PATH)"
