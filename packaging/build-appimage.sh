#!/usr/bin/env bash
# Stage a self-contained AppDir for Agent Desk and build an AppImage.
#
# The AppDir bundles a standalone python-build-standalone runtime and all Python
# dependencies under usr/python and usr/lib/python-packages. It does not use the
# local .venv, the system Python, or user site-packages at runtime.
#
# Requirements:
#   - uv (https://docs.astral.sh/uv/) to download the standalone Python runtime
#     and install dependencies, or AGENT_DESK_STANDALONE_PYTHON pointing at an
#     unpacked standalone Python root (a directory with bin/python3.12).
#     uv is still needed to install the dependencies into the AppDir.
#   - appimagetool on PATH (or APPIMAGETOOL=/path/to/appimagetool) to finish the
#     AppImage file. Use --stage-only to stop after staging.
#   - Linux x86_64. Set ARCH if you build for another architecture with a
#     matching standalone Python and appimagetool.
#
# Usage: packaging/build-appimage.sh [--stage-only]
set -euo pipefail

STAGE_ONLY=0
case "${1:-}" in
  "") ;;
  --stage-only) STAGE_ONLY=1 ;;
  -h|--help)
    sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  *)
    echo "build-appimage: unknown argument: $1 (use --stage-only or --help)" >&2
    exit 2
    ;;
esac

ROOT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
VERSION="$(sed -n 's/^version = "\([^"]*\)".*/\1/p' "$ROOT_DIR/pyproject.toml" | head -n 1)"
ARCH="${ARCH:-x86_64}"
PYTHON_SERIES="${AGENT_DESK_PYTHON_SERIES:-${AGENT_DESK_PYTHON_VERSION:-3.12.16}}"
if [[ "$PYTHON_SERIES" =~ ^([0-9]+\.[0-9]+) ]]; then
  PYTHON_ABI="${BASH_REMATCH[1]}"
else
  PYTHON_ABI="$PYTHON_SERIES"
fi
UV="${AGENT_DESK_UV:-uv}"
REQ_FILE="$ROOT_DIR/packaging/requirements-appimage.txt"
OUT_DIR="$ROOT_DIR/dist"
APPDIR="$OUT_DIR/AgentDesk.AppDir"
OUT="$OUT_DIR/agent-desk-${VERSION}-${ARCH}.AppImage"
BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/agent-desk-appimage.XXXXXX")"
trap 'rm -rf "$BUILD_DIR"' EXIT

if [[ -z "$VERSION" ]]; then
  echo "build-appimage: could not read version from pyproject.toml" >&2
  exit 1
fi
if [[ ! -f "$ROOT_DIR/packaging/AppRun" || ! -f "$ROOT_DIR/packaging/agent-desk.desktop.in" || ! -f "$ROOT_DIR/assets/agent-desk.svg" || ! -f "$ROOT_DIR/assets/agent-desk.png" || ! -f "$REQ_FILE" ]]; then
  echo "build-appimage: packaging/AppRun, packaging/agent-desk.desktop.in, packaging/requirements-appimage.txt, and assets/agent-desk.svg/.png are required" >&2
  exit 1
fi

TOOL="${APPIMAGETOOL:-}"
if [[ -z "$TOOL" ]] && command -v appimagetool >/dev/null 2>&1; then
  TOOL="$(command -v appimagetool)"
fi
if [[ "$STAGE_ONLY" -eq 0 && ( -z "$TOOL" || ! -x "$TOOL" ) ]]; then
  echo "build-appimage: appimagetool is required to build the AppImage file." >&2
  echo "  Install appimagetool, set APPIMAGETOOL=/path/to/appimagetool, or use --stage-only." >&2
  exit 1
fi

if ! command -v "$UV" >/dev/null 2>&1; then
  echo "build-appimage: uv is required to install dependencies into the AppDir." >&2
  echo "  Install uv (https://docs.astral.sh/uv/) or set AGENT_DESK_UV=/path/to/uv." >&2
  exit 1
fi

export UV_CACHE_DIR="$BUILD_DIR/uv-cache"
export UV_LINK_MODE="copy"

if [[ -n "${AGENT_DESK_STANDALONE_PYTHON:-}" ]]; then
  PY_ROOT="$(cd "$AGENT_DESK_STANDALONE_PYTHON" && pwd)"
  PY_BIN="$(find "$PY_ROOT/bin" -maxdepth 1 \( -type f -o -type l \) -name "python${PYTHON_ABI}*" ! -name '*-config' 2>/dev/null | sort | head -n 1)"
  if [[ -z "$PY_BIN" || ! -x "$PY_BIN" ]]; then
    echo "build-appimage: AGENT_DESK_STANDALONE_PYTHON does not contain an executable bin/python${PYTHON_ABI}" >&2
    exit 1
  fi
else
  PY_INSTALL_DIR="$BUILD_DIR/python-runtime"
  echo "Downloading standalone Python ${PYTHON_SERIES}..."
  "$UV" python install "$PYTHON_SERIES" --install-dir "$PY_INSTALL_DIR" --no-bin >&2
  PY_ROOT="$(find "$PY_INSTALL_DIR" -mindepth 1 -maxdepth 1 -type d | sort | head -n 1)"
  if [[ -z "$PY_ROOT" ]]; then
    echo "build-appimage: uv did not install a standalone Python runtime" >&2
    exit 1
  fi
  PY_BIN="$(find "$PY_ROOT/bin" -maxdepth 1 \( -type f -o -type l \) -name 'python3.*' ! -name '*-config' 2>/dev/null | sort | head -n 1)"
  if [[ -z "$PY_BIN" || ! -x "$PY_BIN" ]]; then
    echo "build-appimage: standalone Python runtime has no executable in $PY_ROOT/bin" >&2
    exit 1
  fi
fi

rm -rf "$APPDIR" "$OUT"
mkdir -p \
  "$APPDIR/usr/lib/python-packages" \
  "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/scalable/apps" \
  "$APPDIR/usr/share/icons/hicolor/256x256/apps" \
  "$APPDIR/usr/share/doc/agent-desk"

cp -a "$PY_ROOT" "$APPDIR/usr/python"
SITE="$APPDIR/usr/lib/python-packages"
BUNDLED_PY="$(find "$APPDIR/usr/python/bin" -maxdepth 1 \( -type f -o -type l \) -name 'python3.*' ! -name '*-config' 2>/dev/null | sort | head -n 1)"

echo "Installing Agent Desk and pinned dependencies from $REQ_FILE into the AppDir..."
# Install pinned dependencies from packaging/requirements-appimage.txt instead of
# unpinned >= ranges so AppImage builds stay repeatable across runs.
"$UV" pip install --python "$BUNDLED_PY" --target "$SITE" --no-deps "$ROOT_DIR" >&2
"$UV" pip install --python "$BUNDLED_PY" --target "$SITE" -r "$REQ_FILE" >&2
# Remove bytecode caches so the AppDir stays read-only friendly and smaller.
find "$SITE" -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true

cp "$ROOT_DIR/packaging/AppRun" "$APPDIR/AppRun"
chmod 755 "$APPDIR/AppRun"
cp "$ROOT_DIR/assets/agent-desk.svg" "$APPDIR/agent-desk.svg"
cp "$ROOT_DIR/assets/agent-desk.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/agent-desk.svg"
# appimagetool needs a top-level PNG named after Icon= to create .DirIcon.
cp "$ROOT_DIR/assets/agent-desk.png" "$APPDIR/agent-desk.png"
cp "$ROOT_DIR/assets/agent-desk.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/agent-desk.png"
sed -e 's|@EXEC@|AppRun|g' -e 's|@ICON@|agent-desk|g' \
  "$ROOT_DIR/packaging/agent-desk.desktop.in" > "$APPDIR/agent-desk.desktop"
chmod 644 "$APPDIR/agent-desk.desktop"
cp "$APPDIR/agent-desk.desktop" "$APPDIR/usr/share/applications/agent-desk.desktop"
cp "$ROOT_DIR/README.md" "$ROOT_DIR/LICENSE" "$ROOT_DIR/CHANGELOG.md" "$APPDIR/usr/share/doc/agent-desk/"

if [[ "$STAGE_ONLY" -eq 1 ]]; then
  echo "Staged AppDir: $APPDIR"
  echo "Run it with: $APPDIR/AppRun --version"
  exit 0
fi

echo "Building AppImage with $TOOL..."
APPIMAGE_EXTRACT_AND_RUN=1 ARCH="$ARCH" "$TOOL" "$APPDIR" "$OUT" >&2
chmod 755 "$OUT"
echo "Built: $OUT"
