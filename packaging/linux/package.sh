#!/usr/bin/env bash
# Turn the PyInstaller output (dist/AI Studio Bridge/) into a .deb and an .AppImage.
# Run from the repo root on Linux amd64, after:
#   pyinstaller --noconfirm packaging/ai_studio_bridge.spec
# Usage: packaging/linux/package.sh <version> <output-dir>
set -euo pipefail

VERSION="${1:-0.1.0}"
OUT="$(realpath -m "${2:-.}")"
APP="AI Studio Bridge"
ID="ai-studio-bridge"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DIST="$ROOT/dist/$APP"
ICON="$ROOT/studio_bridge/icon.png"
DESKTOP="$ROOT/packaging/linux/$ID.desktop"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

[ -x "$DIST/$APP" ] || { echo "Missing $DIST/$APP: run PyInstaller first." >&2; exit 1; }
mkdir -p "$OUT"

# ---- .deb: app in /opt, launcher in /usr/bin, menu entry and icon -------------
DEB="$WORK/deb"
mkdir -p "$DEB/DEBIAN" "$DEB/opt/$ID" "$DEB/usr/bin" \
  "$DEB/usr/share/applications" "$DEB/usr/share/icons/hicolor/512x512/apps"
cp -a "$DIST/." "$DEB/opt/$ID/"
ln -s "/opt/$ID/$APP" "$DEB/usr/bin/$ID"
cp "$DESKTOP" "$DEB/usr/share/applications/$ID.desktop"
cp "$ICON" "$DEB/usr/share/icons/hicolor/512x512/apps/$ID.png"
SIZE_KB="$(du -sk "$DEB" | cut -f1)"
# Runtime libraries for Qt and the Camoufox (Firefox) browser. The t64 names are
# Ubuntu 24.04+ / Debian 13; the plain names are older releases.
cat > "$DEB/DEBIAN/control" <<EOF
Package: $ID
Version: $VERSION
Section: net
Priority: optional
Architecture: amd64
Installed-Size: $SIZE_KB
Maintainer: AI Studio Bridge <noreply@localhost>
Depends: libgtk-3-0t64 | libgtk-3-0, libasound2t64 | libasound2, libxcb-cursor0, libegl1, libxkbcommon-x11-0, libx11-xcb1, libdbus-1-3, fonts-noto-core | fonts-noto
Description: Local OpenAI-compatible API for Google AI Studio
 Desktop app that runs a localhost OpenAI-compatible endpoint and answers
 requests through Google AI Studio in a Camoufox browser window.
EOF
dpkg-deb --root-owner-group --build "$DEB" "$OUT/AI-Studio-Bridge-Linux-amd64.deb"

# ---- AppImage -------------------------------------------------------------------
APPDIR="$WORK/AppDir"
mkdir -p "$APPDIR/usr/lib/$ID" "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/512x512/apps"
cp -a "$DIST/." "$APPDIR/usr/lib/$ID/"
cp "$DESKTOP" "$APPDIR/$ID.desktop"
cp "$DESKTOP" "$APPDIR/usr/share/applications/$ID.desktop"
cp "$ICON" "$APPDIR/$ID.png"
cp "$ICON" "$APPDIR/usr/share/icons/hicolor/512x512/apps/$ID.png"
ln -s "$ID.png" "$APPDIR/.DirIcon"
cat > "$APPDIR/AppRun" <<EOF
#!/bin/sh
HERE="\$(dirname "\$(readlink -f "\$0")")"
exec "\$HERE/usr/lib/$ID/$APP" "\$@"
EOF
chmod +x "$APPDIR/AppRun"

TOOL="$WORK/appimagetool"
curl -fsSL -o "$TOOL" \
  "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
chmod +x "$TOOL"
# CI runners have no FUSE: run appimagetool from its extracted copy.
APPIMAGE_EXTRACT_AND_RUN=1 ARCH=x86_64 VERSION="$VERSION" \
  "$TOOL" --no-appstream "$APPDIR" "$OUT/AI-Studio-Bridge-Linux-amd64.AppImage"

ls -lh "$OUT"/AI-Studio-Bridge-Linux-amd64.*
