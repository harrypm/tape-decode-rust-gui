#!/bin/sh
# Build a .deb around the onefile launcher binary.
# Usage: build-deb.sh <version> <deb-arch: amd64|arm64> <path-to-decode-rust-gui> <out-dir>
set -eu
VERSION="$1"; ARCH="$2"; BIN="$3"; OUT="$4"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
# Debian versions must start with a digit; dev builds get a 0~ prefix.
case "$VERSION" in [0-9]*) DEBVER="$(printf '%s' "$VERSION" | tr '-' '+')" ;; *) DEBVER="0~$(printf '%s' "$VERSION" | tr '-' '.')" ;; esac

PKG="$(mktemp -d)/decode-rust-gui_${DEBVER}_${ARCH}"
install -Dm755 "$BIN" "$PKG/usr/lib/decode-rust-gui/decode-rust-gui"
install -dm755 "$PKG/usr/bin"
ln -s ../lib/decode-rust-gui/decode-rust-gui "$PKG/usr/bin/decode-rust-gui"
install -Dm644 "$ROOT/resources/appimage/decode-rust-gui.desktop" "$PKG/usr/share/applications/decode-rust-gui.desktop"
sed -i 's#^Exec=.*#Exec=/usr/bin/decode-rust-gui#' "$PKG/usr/share/applications/decode-rust-gui.desktop"
install -Dm644 "$ROOT/resources/icon/tape-decode-rust-256.png" "$PKG/usr/share/icons/hicolor/256x256/apps/decode-rust-gui.png"
install -Dm644 "$ROOT/COPYING" "$PKG/usr/share/doc/decode-rust-gui/copyright"

SIZE="$(du -sk "$PKG/usr" | cut -f1)"
install -dm755 "$PKG/DEBIAN"
cat > "$PKG/DEBIAN/control" <<EOF
Package: decode-rust-gui
Version: $DEBVER
Section: video
Priority: optional
Architecture: $ARCH
Installed-Size: $SIZE
Maintainer: harrypm <noreply@users.noreply.github.com>
Homepage: https://github.com/harrypm/tape-decode-rust-gui
Description: Decode Launcher GUI for tape-decode (RF tape decoding)
 Self-contained launcher bundling the tape-decode binary, Qt and profiles.
 Checks GitHub releases for updates from the Check for updates button.
EOF
cat > "$PKG/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
exit 0
EOF
chmod 755 "$PKG/DEBIAN/postinst"
mkdir -p "$OUT"
dpkg-deb --build --root-owner-group "$PKG" "$OUT/decode-rust-gui-linux_${VERSION}_${ARCH}.deb"
