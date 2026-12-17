#!/usr/bin/env bash
# Build environment for the Linux release on AlmaLinux 9 (glibc 2.34), run as root in an
# almalinux:9 container. glibc 2.34 is the floor PyQt6 6.10+ wheels need anyway, so building
# here makes the whole bundle (libpython, the Qt xcb libraries, the tape-decode binaries) need
# no newer glibc than Qt itself: the AppImage runs on EL9, Debian 12, Ubuntu 22.04 and every
# newer distro. Built on Ubuntu 22.04 it needed glibc 2.35 and failed on AlmaLinux 9
# (linux-distro-harness, 2026-12-17).
#
#   setup-el9.sh <rust target triple>
set -euo pipefail
target="${1:?usage: setup-el9.sh <rust target triple>}"

dnf -y -q install epel-release
dnf -y -q install dnf-plugins-core
dnf config-manager --set-enabled crb
dnf -y -q install \
  git wget findutils which file gcc gcc-c++ make zip unzip dpkg \
  python3.12 python3.12-devel python3.12-pip \
  libglvnd-egl libglvnd-glx libglvnd-opengl mesa-libEGL mesa-libGL \
  fontconfig freetype dbus-libs libxkbcommon libxkbcommon-x11 \
  libxcb xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil \
  libX11-xcb libXext libXrender libSM libICE \
  gtk3 cups-libs
# gtk3 and cups-libs: the bundled Qt GTK3 theme and print support plugins need them, and
# PyInstaller bundles what they link to, as the Ubuntu-built releases did.

# python3 / pip resolve to 3.12, the version the launcher bundle is built and tested with.
alternatives --set python3 /usr/bin/python3.12 2>/dev/null || ln -sf /usr/bin/python3.12 /usr/local/bin/python3
ln -sf /usr/bin/pip3.12 /usr/local/bin/pip

# Rust nightly (the crates use std::simd under the nightly cfg).
if ! command -v cargo >/dev/null; then
  curl -fsSL --retry 5 https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain nightly \
    --target "$target"
fi
"$HOME/.cargo/bin/rustup" target add "$target" >/dev/null
echo "$HOME/.cargo/bin" >> "${GITHUB_PATH:-/dev/null}"

python3 --version
"$HOME/.cargo/bin/cargo" --version
