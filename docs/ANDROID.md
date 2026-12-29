# tape-decode on Android

`tape-decode-android_<version>_arm64.zip` holds the `tape-decode`
command-line decoder built for 64-bit ARM Android (Android 7.0 and later).
It is the same decoder the desktop launcher runs: `decode` for video,
`hifi-decode` for HiFi audio, `list-profiles` for the tape formats. There is
no graphical launcher for Android; the decoder runs in a terminal app such as
[Termux](https://termux.dev).

## Install in Termux

```sh
termux-setup-storage            # once: lets Termux read the shared storage
pkg install unzip
cd ~
unzip ~/storage/downloads/tape-decode-android_*_arm64.zip
install -m 755 tape-decode-android_*_arm64/tape-decode "$PREFIX/bin/"
tape-decode list-profiles
```

The binary has to lie inside Termux's own directory (`~` or `$PREFIX/bin`):
Android does not run programs from the shared storage (`/sdcard`,
`~/storage/...`). Captures and decoded files can stay there.

## Use

```sh
cd ~/storage/shared/captures
tape-decode decode --profile PAL_VHS --input-format flac \
  --luma-out tape.tbc --chroma-out tape_chroma.tbc --metadata-out tape.tbc.json \
  tape.flac
tape-decode hifi-decode --profile PAL_VHS --input-format flac \
  tape_hifi.flac tape_hifi_audio.flac
```

A FLAC capture needs `--input-format flac`; its sample rate is read from the
file, and `--frequency` gives it for the raw formats (`u8`, `s16le`, ...).
`tape-decode decode --help` and `tape-decode hifi-decode --help` list every
option; they are the options the launcher's command preview shows on the
desktop.

A decode needs as much free storage as on the desktop: each of the two
`.tbc` files of a video decode grows by about 2.1 GB per minute of PAL video
(1.7 GB for NTSC). An SD card formatted as FAT32 cannot hold a file over
4 GB.

## Over adb

Without Termux the decoder also runs from an adb shell:

```sh
adb push tape-decode /data/local/tmp/
adb shell chmod 755 /data/local/tmp/tape-decode
adb shell /data/local/tmp/tape-decode list-profiles
```

## Build

`scripts/ci/build-android.sh <version> <out-dir>` builds and packs it with
the Android NDK and the Rust target `aarch64-linux-android`
(`rustup target add aarch64-linux-android`). The binary links only against
Android's own `libc`, `libm` and `libdl`, and its segments are aligned for
devices with 16 KiB pages. The script checks both.

Without a device the binary runs on a Linux PC under QEMU's user emulation,
with Android's linker and libraries taken from the
`termux/termux-docker:aarch64` image (its `/system` directory, exported to a
folder):

```sh
qemu-aarch64 -L <folder> tape-decode list-profiles
```

Use a current QEMU. With QEMU 6.2 the Android binary starts and lists its
profiles but computes wrong results (a video decode finds no sync pulses);
with QEMU 10.0 its output equals that of the ARM64 Linux build.
