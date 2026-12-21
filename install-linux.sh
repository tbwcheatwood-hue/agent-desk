#!/usr/bin/env bash
# Install per-user launchers for Agent Desk (no sudo, no system files).
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor"
mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR/scalable/apps" "$ICON_DIR/256x256/apps"

if [[ ! -x "$HERE/.venv/bin/python" ]]; then
  echo "Create the app environment first:"
  echo "  python3 -m venv \"$HERE/.venv\" && \"$HERE/.venv/bin/pip\" install -e \"$HERE\""
  exit 1
fi

install -m 644 "$HERE/assets/agent-desk.svg" "$ICON_DIR/scalable/apps/agent-desk.svg"
if [[ -f "$HERE/assets/agent-desk.png" ]]; then
  install -m 644 "$HERE/assets/agent-desk.png" "$ICON_DIR/256x256/apps/agent-desk.png"
  QT_QPA_PLATFORM=offscreen "$HERE/.venv/bin/python" - "$HERE/assets/agent-desk.png" "$ICON_DIR" <<'PY' || true
import sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

src = QImage(sys.argv[1])
if not src.isNull():
    base = Path(sys.argv[2])
    for size in (128, 64, 48, 32):
        out_dir = base / f"{size}x{size}" / "apps"
        out_dir.mkdir(parents=True, exist_ok=True)
        scaled = src.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        scaled.save(str(out_dir / "agent-desk.png"), "PNG")
PY
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$ICON_DIR" >/dev/null 2>&1 || true
fi

chmod +x "$HERE/bin/agent-desk"
ln -sfn "$HERE/bin/agent-desk" "$BIN_DIR/agent-desk"
sed -e "s|@EXEC@|$HERE/bin/agent-desk|g" -e "s|@ICON@|agent-desk|g" \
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
