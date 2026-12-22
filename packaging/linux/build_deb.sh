#!/usr/bin/env bash
# Build a Debian package from the PyInstaller one-dir bundle.
#
# Usage: packaging/linux/build_deb.sh [bundle_dir] [version]
#   bundle_dir  default: dist-linux/ShiniAdminTask
#   version     default: 1.0.0
#
# Output: dist/linux/shiniadmintask_<version>_amd64.deb
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUNDLE_DIR="${1:-$REPO_ROOT/dist-linux/ShiniAdminTask}"
VERSION="${2:-1.0.0}"
OUT_DIR="$REPO_ROOT/dist/linux"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

if [ ! -x "$BUNDLE_DIR/ShiniAdminTask" ]; then
    echo "bundle not found: $BUNDLE_DIR (build it with PyInstaller first)" >&2
    exit 1
fi

mkdir -p "$STAGE/DEBIAN" "$STAGE/opt/shiniadmintask" "$STAGE/usr/bin" \
         "$STAGE/usr/share/applications" "$STAGE/usr/share/icons/hicolor/256x256/apps"

cp -a "$BUNDLE_DIR/." "$STAGE/opt/shiniadmintask/"
cp "$REPO_ROOT/LICENSE" "$REPO_ROOT/NOTICE" "$STAGE/opt/shiniadmintask/"
ln -s /opt/shiniadmintask/ShiniAdminTask "$STAGE/usr/bin/shiniadmintask"
cp "$REPO_ROOT/assets/logo.png" "$STAGE/usr/share/icons/hicolor/256x256/apps/shiniadmintask.png"

cat > "$STAGE/usr/share/applications/shiniadmintask.desktop" <<'EOF'
[Desktop Entry]
Name=ShiniAdminTask
Comment=Administrador de tareas: procesos, rendimiento e historial
Exec=/opt/shiniadmintask/ShiniAdminTask
Icon=shiniadmintask
Terminal=false
Type=Application
Categories=System;Monitor;
EOF

SIZE_KB=$(du -sk "$STAGE/opt" | cut -f1)

cat > "$STAGE/DEBIAN/control" <<EOF
Package: shiniadmintask
Version: $VERSION
Section: utils
Priority: optional
Architecture: amd64
Installed-Size: $SIZE_KB
Maintainer: ShiniAdminTask Team
Homepage: https://github.com/ShiniAdminTask/ShiniAdminTask
Description: Administrador de tareas multiplataforma con UI Qt
 Escaneo rapido de procesos (nucleo Rust), graficos en vivo,
 historial SQLite y monitoreo de hardware.
EOF

mkdir -p "$OUT_DIR"
dpkg-deb --root-owner-group --build "$STAGE" "$OUT_DIR/shiniadmintask_${VERSION}_amd64.deb"
echo "Built: $OUT_DIR/shiniadmintask_${VERSION}_amd64.deb"
