#!/usr/bin/env bash
# Build an AppImage from the PyInstaller one-dir bundle.
#
# Usage: packaging/linux/build_appimage.sh [bundle_dir] [version]
#   bundle_dir  default: dist-linux/ShiniAdminTask
#   version     default: 1.0.0
#
# Needs appimagetool (set APPIMAGETOOL or have it in PATH; it is downloaded
# from the official AppImage releases when missing).
# Output: dist/linux/ShiniAdminTask-<version>-x86_64.AppImage
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUNDLE_DIR="${1:-$REPO_ROOT/dist-linux/ShiniAdminTask}"
VERSION="${2:-1.0.0}"
OUT_DIR="$REPO_ROOT/dist/linux"
APPDIR="$(mktemp -d)/ShiniAppDir"
TOOL="${APPIMAGETOOL:-$(command -v appimagetool || true)}"

if [ ! -x "$BUNDLE_DIR/ShiniAdminTask" ]; then
    echo "bundle not found: $BUNDLE_DIR (build it with PyInstaller first)" >&2
    exit 1
fi

if [ -z "$TOOL" ]; then
    TOOL="${TMPDIR:-/tmp}/appimagetool-x86_64.AppImage"
    curl -sSL -o "$TOOL" \
        "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
    chmod +x "$TOOL"
fi

mkdir -p "$APPDIR/usr/lib/shiniadmintask" "$OUT_DIR"
cp -a "$BUNDLE_DIR/." "$APPDIR/usr/lib/shiniadmintask/"

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/shiniadmintask/ShiniAdminTask" "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/shiniadmintask.desktop" <<'EOF'
[Desktop Entry]
Name=ShiniAdminTask
Comment=Administrador de tareas: procesos, rendimiento e historial
Exec=ShiniAdminTask
Icon=shiniadmintask
Terminal=false
Type=Application
Categories=System;Monitor;
EOF

cp "$REPO_ROOT/assets/logo.png" "$APPDIR/shiniadmintask.png"
cp "$REPO_ROOT/LICENSE" "$REPO_ROOT/NOTICE" "$APPDIR/usr/lib/shiniadmintask/"

ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" "$APPDIR" \
    "$OUT_DIR/ShiniAdminTask-${VERSION}-x86_64.AppImage"
echo "Built: $OUT_DIR/ShiniAdminTask-${VERSION}-x86_64.AppImage"
