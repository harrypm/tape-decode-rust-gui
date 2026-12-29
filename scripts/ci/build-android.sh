#!/usr/bin/env bash
# Build the tape-decode command-line decoder for Android (arm64) and pack it
# as tape-decode-android_<version>_arm64.zip.
#
#   scripts/ci/build-android.sh <version> <out-dir>
#
# Needs the Android NDK (ANDROID_NDK_LATEST_HOME, ANDROID_NDK_HOME or
# ANDROID_NDK_ROOT, else the newest under ~/Android/Sdk/ndk) and the Rust
# target aarch64-linux-android. TOOLCHAIN picks the cargo toolchain
# (default: nightly, like the other release builds).
set -euo pipefail

VERSION="${1:?usage: build-android.sh <version> <out-dir>}"
OUT_DIR="${2:?usage: build-android.sh <version> <out-dir>}"
TARGET="aarch64-linux-android"
# Android 7.0, the oldest release Termux runs on.
API="${ANDROID_API:-24}"
TOOLCHAIN="${TOOLCHAIN:-nightly}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

NDK="${ANDROID_NDK_LATEST_HOME:-${ANDROID_NDK_HOME:-${ANDROID_NDK_ROOT:-}}}"
if [ -z "$NDK" ]; then
  NDK="$(ls -d "$HOME"/Android/Sdk/ndk/*/ 2>/dev/null | sort -V | tail -n 1 || true)"
  NDK="${NDK%/}"
fi
if [ -z "$NDK" ] || [ ! -d "$NDK" ]; then
  echo "Android NDK not found: set ANDROID_NDK_HOME" >&2
  exit 1
fi
BIN_DIR="$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin"
CLANG="$BIN_DIR/${TARGET}${API}-clang"
if [ ! -x "$CLANG" ]; then
  echo "No $CLANG in the NDK at $NDK" >&2
  exit 1
fi
echo "NDK: $NDK (API $API)"

# 16 KiB segment alignment: Android 15 devices with 16 KiB pages refuse a
# binary aligned to 4 KiB, and a 16 KiB one loads on 4 KiB pages as well.
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$CLANG"
cargo "+$TOOLCHAIN" build --release --target "$TARGET" --bin tape-decode \
  --config "target.$TARGET.rustflags=[\"-C\", \"link-arg=-Wl,-z,max-page-size=16384\"]"

BUILT="${CARGO_TARGET_DIR:-target}/$TARGET/release/tape-decode"
if [ ! -f "$BUILT" ]; then
  echo "No binary at $BUILT" >&2
  exit 1
fi

READELF="$BIN_DIR/llvm-readelf"
HEADER="$("$READELF" -hW "$BUILT")"
SEGMENTS="$("$READELF" -lW "$BUILT")"
DYNAMIC="$("$READELF" -dW "$BUILT")"
grep -E "Machine:|Type:" <<<"$HEADER"
if ! grep -q "AArch64" <<<"$HEADER"; then
  echo "Not an ARM64 binary" >&2
  exit 1
fi
if ! grep -q "/system/bin/linker64" <<<"$SEGMENTS"; then
  echo "Not linked for Android's linker" >&2
  exit 1
fi
# Every loadable segment aligned to 16 KiB.
MISALIGNED="$(awk '$1 == "LOAD" && $NF != "0x4000"' <<<"$SEGMENTS")"
if [ -n "$MISALIGNED" ]; then
  echo "A LOAD segment is not aligned to 16 KiB:" >&2
  echo "$MISALIGNED" >&2
  exit 1
fi
# Only the libraries every Android has.
NEEDED="$(sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p' <<<"$DYNAMIC" | sort | tr '\n' ' ')"
echo "Needs: $NEEDED"
for lib in $NEEDED; do
  case "$lib" in
    libc.so | libm.so | libdl.so | liblog.so) ;;
    *)
      echo "Unexpected library: $lib" >&2
      exit 1
      ;;
  esac
done

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
PACKAGE="tape-decode-android_${VERSION}_arm64"
mkdir -p "$STAGE/$PACKAGE"
"$BIN_DIR/llvm-strip" -o "$STAGE/$PACKAGE/tape-decode" "$BUILT"
chmod 755 "$STAGE/$PACKAGE/tape-decode"
cp docs/ANDROID.md "$STAGE/$PACKAGE/README.md"
for license in LICENSE LICENSE.md LICENSE.txt COPYING; do
  if [ -f "$license" ]; then cp "$license" "$STAGE/$PACKAGE/"; fi
done

mkdir -p "$OUT_DIR"
OUT="$(cd "$OUT_DIR" && pwd)/$PACKAGE.zip"
rm -f "$OUT"
(cd "$STAGE" && zip -q -r -X "$OUT" "$PACKAGE")
ls -l "$OUT"
