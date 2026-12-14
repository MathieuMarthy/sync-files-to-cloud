#!/bin/sh
# Builds dist/Sync_files_to_cloud-x86_64.AppImage on Ubuntu 24.04 (the CI runner), or locally:
#   docker run --rm -v "$PWD":/src -w /src ubuntu:24.04 packaging/linux/build-appimage.sh
# Ubuntu 24.04 gives libadwaita 1.5 (Adw.Dialog) and glibc 2.39: the AppImage runs on distros at least as recent.
set -eu
cd "$(dirname "$0")/../.."
SUDO=$([ "$(id -u)" = 0 ] || echo sudo)

$SUDO apt-get update
$SUDO apt-get install -y --no-install-recommends \
    python3-venv libpython3-dev python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 adwaita-icon-theme \
    librsvg2-common libglib2.0-bin binutils file desktop-file-utils curl ca-certificates

python3 -m venv --system-site-packages build/venv  # PyGObject comes from apt
build/venv/bin/pip install -r requirements.txt pyinstaller
build/venv/bin/pyinstaller --noconfirm --distpath build/dist --workpath build/work packaging/linux/sync-files-to-cloud.spec

APPDIR=build/AppDir
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib"
cp -r build/dist/sync-files-to-cloud "$APPDIR/usr/lib/"
cp packaging/linux/AppRun packaging/linux/sync-files-to-cloud.desktop "$APPDIR/"
cp assets/logo.png "$APPDIR/sync-files-to-cloud.png"
chmod +x "$APPDIR/AppRun"

curl -fsSL -o build/appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
chmod +x build/appimagetool
mkdir -p dist
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 build/appimagetool "$APPDIR" dist/Sync_files_to_cloud-x86_64.AppImage
