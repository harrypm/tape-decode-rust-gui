# tape-decode

A FM RF --> 4fsc .tbc (CVBS/S-Video) decoder for analog videotape tape formats, written in Rust. Ported from the [vhs-decode](https://github.com/oyvindln/vhs-decode) project, with a cut off at commit [6cfd37b5](https://github.com/oyvindln/vhs-decode/commit/6cfd37b5b910a17b4cc89f88cbb117a0560a4d70).

Workflow Example

VCR --> ADC --> MISRC GUI --> FLAC FM RF Files --> Tape Decode --> TBC-Tools --> FFV1 Video Files


## GUI


<img width="700" alt="Decode Launcher with a profile detected from the file name" src="docs/images/launcher-dark.png" />

> Tape Decode GUI Launcher

<img width="800" height="" alt="decoded" src="https://github.com/user-attachments/assets/7f1ac4d0-7f60-405a-871b-13ae82de4981" />
> Decoded Result in [tbc-tools](https://github.com/harrypm/tbc-tools) tbc-analyse. 


## Installation


You can install for Windows / MacOS / Linux for x86 and ARM64 via self-contained binary [releases here](https://github.com/harrypm/tape-decode-rust-gui/releases). Each release carries:

| Platform | Installer | Portable |
|---|---|---|
| Windows | `decode-rust-gui-windows_<version>_<arch>_setup.exe` (Start Menu entry, uninstaller, per-user by default) | `decode-rust-gui-windows_<version>_<arch>.zip` (single EXE) |
| Linux | `decode-rust-gui-linux_<version>_<amd64\|arm64>.deb` (`sudo apt install ./decode-rust-gui-linux_*.deb`) | `decode-rust-gui-linux_<version>_<arch>.zip` (AppImage) |
| macOS | `decode-rust-gui-macos_<version>_<arch>.dmg` | |

Every package is self-contained: the launcher bundles Qt, the profiles and the `tape-decode` binary (x86-64 builds carry one per [CPU feature level](https://en.wikipedia.org/wiki/X86-64#Microarchitecture_levels); Auto asks the baseline build for this CPU's level with `tape-decode cpu-level` and runs the highest build up to it. The launcher shows the level and greys out the builds the CPU cannot run; a level can still be forced).

The GUI checks GitHub for a newer release at startup and from **Update → Check for updates…**; it offers to open the download page and never installs anything by itself. Turn the startup check off with **Update → Check at startup**, or set `DECODE_RUST_GUI_NO_UPDATE_CHECK=1`.

Use nightly Rust for new feature testing builds.


### From source


```bash
RUSTFLAGS="-C target-cpu=native" cargo build --release
```

## Usage

```bash
tape-decode --help
```

<details>
<summary><code>tape-decode</code> CLI command reference</summary>

Captured from the built binary (click to expand). Run `tape-decode <command> --help` for the same output.

Top-level (`tape-decode --help`):

```text
Extracts video from RAW RF captures of colour-under & composite modulated tapes

Usage: tape-decode <COMMAND>

Commands:
  decode         Decode an RF capture
  write-profile  Flatten a named profile and write it to a JSON file
  list-profiles  List the names of all embedded profiles
  compare        Compare two decode outputs
  cpu-level      Print the highest x86-64 level this CPU and OS support
  help           Print this message or the help of the given subcommand(s)

Options:
  -h, --help  Print help
```

`decode` (`tape-decode decode --help`):

```text
Decode an RF capture

Usage: tape-decode decode [OPTIONS] --luma-out <LUMA_OUT> <--profile <PROFILE>|--profile-file <PROFILE_FILE>> <INFILE>

Arguments:
  <INFILE>
          Input RF capture file, or `-` to read from standard input

Options:
      --profile <PROFILE>
          Profile name

      --profile-file <PROFILE_FILE>
          Path to a profile to load instead of an embedded profile

      --params-file <JSON>
          vhs-decode params JSON overriding the profile: `sys_params` and `rf_params` objects keyed by vhs-decode parameter names

      --frequency <FREQUENCY>
          Input RF sample rate in MHz; Hz, kHz, MHz, M, and k suffixes are accepted. Defaults to the rate in a FLAC input's header, else 40 MHz

      --offset <OFFSET>
          Input sample offset to seek before decoding

      --input-format <INPUT_FORMAT>
          Input format

          Possible values:
          - u8:    Unsigned 8-bit samples
          - s8:    Signed 8-bit samples
          - s16le: Signed little-endian 16-bit samples
          - u16le: Unsigned little-endian 16-bit samples
          - f32le: Little-endian 32-bit float samples
          - flac:  Mono FLAC stream (decoded to its native bit depth)
          
          [default: u8]

      --overwrite
          Allow overwriting outputs

      --debug
          Enable debug-level logging unless RUST_LOG supplies an explicit filter

      --export-raw-tbc
          Export raw f32 TBC luma

      --luma-out <LUMA_OUT>
          Luma output path, or `-` to write to standard output

      --chroma-out <CHROMA_OUT>
          Chroma output path, or `-` to write to standard output

      --metadata-out <METADATA_OUT>
          Metadata output path

      --chroma-trap
          Apply a chroma trap to the luma path

      --sharpness <SHARPNESS>
          Video EQ sharpening amount from 0 to 100; 0 disables sharpening
          
          [default: 0]

      --notch <NOTCH>
          Apply an RF notch filter at the given frequency in MHz

      --notch-q <NOTCH_Q>
          Q factor for the RF notch filter
          
          [default: 10]

      --ntscj
          Treat NTSC black level as 0 IRE instead of 7.5 IRE

      --level-adjust <LEVEL_ADJUST>
          Fraction by which the metadata's black level is lowered and its white level raised: black16bIRE * (1 - x), white16bIRE * (1 + x). Defaults to the profile's, 0.1 for tape and 0 for CVBS

      --ire0-adjust <MODE>
          Adjust the video levels from each field's sync and blanking: backporch, hsync, or both separated by a comma

          Possible values:
          - backporch: Set the black level from each field's back porch level
          - hsync:     Scale the levels from each field's sync tip to back porch distance, which corrects AGC errors on second-generation tapes

      --no-auto-sync
          Take a CVBS capture's levels as recorded, with the sync tip at negative full scale, instead of measuring them from each field's sync

      --clamp-agc
          Clamp every line of a CVBS capture to the blanking level and set the gain from the sync pulses

      --agc-gain-factor <FACTOR>
          Factor on the gain --clamp-agc sets; above 1 lowers the white level
          
          [default: 1]

      --agc-set-gain <FRACTION>
          Fix the gain of --clamp-agc: the sync tip to blanking distance as a fraction of the input's full scale

      --high-boost <HIGH_BOOST>
          Override the profile's RF high-boost multiplier

      --disable-diff-demod
          Disable differential video demodulation

      --fm-audio-notch <Q>
          Notch the FM audio carriers out of the RF with this Q factor; by default the profile's setting, 0 for no notch. Formats without FM audio carriers skip the notch

      --nldeemp
          Enable nonlinear deemphasis

      --subdeemp
          Enable sub-deemphasis

      --y-comb <IRE>
          Luma Y comb filter clamp in IRE; 0 leaves the comb off
          
          [default: 0]

      --cafc[=<CAFC>]
          Override chroma automatic frequency control; omitting the value enables it
          
          [possible values: true, false]

      --track-phase <TRACK_PHASE>
          Force a chroma track phase instead of using the detected/default phase

      --detect-chroma-track-phase
          Detect chroma track phase from the decoded signal

      --enable-color-killer
          Enable the color killer: blank the chroma of fields without a detectable color burst

      --disable-phase-correction
          Disable chroma phase correction

      --disable-burst-hsync
          Disable burst-based hsync correction

      --secam-servo-passes <SECAM_SERVO_PASSES>
          SECAM carrier servo mode (ME-SECAM only): 0 never measures the rest carrier pair to fine-tune the chroma up-conversion, 1 measures and adapts during the decode, 2 runs a short calibration decode first and applies its converged LO trim from the first field
          
          [default: 1]

      --secam-lo-trim <HZ>
          Seed the SECAM chroma conversion LO trim in Hz (e.g. a converged servo value from a previous run) so it applies from the first field; with --secam-servo-passes 0 it is a fixed trim (ME-SECAM only)

      --cti-mix <CTI_MIX>
          Chroma transient improvement mix (color-under only); 0 disables it
          
          [default: 1]

      --cti-width <CTI_WIDTH>
          Chroma transient improvement width in subcarrier cycles (color-under only): wider sharpens color edges more at the cost of hue detail
          
          [default: 2]

      --no-comb
          Disable chroma comb filtering

      --disable-right-hsync
          Disable the right-edge hsync zero-crossing refinement

      --right-hand-hsync
          Use the right-edge hsync zero-crossing refinement on a profile that leaves it off (CVBS), which helps on tape sources

      --fallback-vsync[=<FALLBACK_VSYNC>]
          Override fallback vsync recovery; omitting the value enables it
          
          [possible values: true, false]

      --relaxed-line0
          Relax line-0 recovery checks when sync is difficult to lock

      --field-order-confidence <FIELD_ORDER_CONFIDENCE>
          Required confidence percentage for accepting detected field order
          
          [default: 100]

      --field-order-action <FIELD_ORDER_ACTION>
          Action to take when consecutive fields have the same detected order
          
          [possible values: detect, duplicate, drop, none]

      --use-saved-levels
          Reuse previously detected levels until sync issues require recalculation

      --skip-hsync-refine
          Skip hsync location refinement after initial pulse detection

      --no-dod
          Disable RF dropout detection

      --dod-threshold-p <DOD_THRESHOLD_P>
          RF dropout threshold as a fraction of the field average envelope
          
          [default: 0.18]

      --dod-threshold-a <DOD_THRESHOLD_A>
          Absolute RF dropout threshold on the envelope's 0 to 1 scale, overriding the fractional threshold

      --dod-hysteresis <DOD_HYSTERESIS>
          Hysteresis ratio used by RF dropout detection
          
          [default: 1.25]

      --wow-level-adjust-smoothing <WOW_LEVEL_ADJUST_SMOOTHING>
          Smoothing window, in lines, for the wow level adjustment, by default half the frame's lines; 0 disables the smoothing

      --wow-interpolation-method <WOW_INTERPOLATION_METHOD>
          Interpolation method for wow correction
          
          [default: linear]
          [possible values: linear, quadratic, cubic]

      --mt-threads <MT_THREADS>
          Number of decoding threads; 0 decodes serially on a single thread
          
          [default: 0]

      --mt-distance-size <MT_DISTANCE_SIZE>
          Fields of distance between each thread's start, and the overlap width searched for a stitch
          
          [default: 20]

      --mt-overlap-count <MT_OVERLAP_COUNT>
          Consecutive matching fields required to stitch one thread onto the next
          
          [default: 2]

      --mt-threshold <MT_THRESHOLD>
          Per-field MSRE threshold below which overlapping fields are treated as matching
          
          [default: 64]

      --mt-trim-fraction <MT_TRIM_FRACTION>
          Fraction of the largest per-sample deviations discarded before averaging when matching fields
          
          [default: 0.1]

  -h, --help
          Print help (see a summary with '-h')
```

`write-profile` (`tape-decode write-profile --help`):

```text
Flatten a named profile and write it to a JSON file

Usage: tape-decode write-profile [OPTIONS] --out <OUT> <--profile <PROFILE>|--profile-file <PROFILE_FILE>>

Options:
      --profile <PROFILE>            Profile key from the embedded profile table
      --profile-file <PROFILE_FILE>  Path to a JSON profile object to load instead of an embedded profile key
      --params-file <JSON>           vhs-decode params JSON overriding the profile: `sys_params` and `rf_params` objects keyed by vhs-decode parameter names
      --overwrite                    Allow replacing an existing output file
      --out <OUT>                    Destination path for the flattened profile JSON, or `-` to write to standard output
  -h, --help                         Print help
```

`list-profiles` (`tape-decode list-profiles --help`):

```text
List the names of all embedded profiles

Usage: tape-decode list-profiles

Options:
  -h, --help  Print help
```

`compare` (`tape-decode compare --help`):

```text
Compare two decode outputs

Usage: tape-decode compare [OPTIONS]

Options:
      --metadata <REFERENCE> <CANDIDATE>
          Reference and candidate metadata sidecars (`.tbc.json`)
      --luma <REFERENCE> <CANDIDATE>
          Reference and candidate luma `.tbc` files
      --chroma <REFERENCE> <CANDIDATE>
          Reference and candidate chroma `_chroma.tbc` files
      --threshold <THRESHOLD>
          Per-field MSRE threshold below which TBC fields are considered matching [default: 64]
      --trim-fraction <TRIM_FRACTION>
          Fraction of the largest per-sample squared deviations discarded before averaging [default: 0.1]
      --float-abs-tol <FLOAT_ABS_TOL>
          Absolute tolerance for comparing JSON float values [default: 0.11]
      --float-rel-tol <FLOAT_REL_TOL>
          Relative tolerance for comparing JSON float values [default: 0.000000001]
  -h, --help
          Print help
```

`cpu-level` (`tape-decode cpu-level --help`):

```text
Print the highest x86-64 level this CPU and OS support.

Prints x86-64-v1 to x86-64-v4, or `none` on other architectures. Run it from an x86-64-v1 build: a higher build can fault before printing on a CPU below its level.

Usage: tape-decode cpu-level

Options:
  -h, --help
          Print help (see a summary with '-h')
```

</details>

## Decode Launcher GUI (decode-rust-gui)

The repository includes a Qt6 launcher (`decode.py` + `decode_launcher.py`) modeled after the vhs-decode Decode Launcher and wired to `tape-decode`.

The launcher defaults to guided `tape-decode decode` command creation and can also run `list-profiles`, `compare`, and `write-profile` in a terminal. The **Terminal preview** line always shows the exact command that will run.

### Using the launcher

<img width="600" alt="Format dropdown with the full tape format names" src="docs/images/launcher-format-dark.png" />

> System / Format / Speed dropdowns: `NTSC_βmax_HiFi_Tape_01_40msps.flac` selected NTSC / Betamax (β) / HiFi from its name.

<img width="600" alt="Update menu" src="docs/images/launcher-update-menu-dark.png" />

> The Update menu.

- **Profile**: pick the tape with three linked dropdowns, **System** (PAL, NTSC, SECAM, MESECAM, PAL-M, N-Linha, 405-line, 819-line), **Format** (full names: VHS, S-VHS, Betamax (β), SuperBeta (β), Video8, Hi8, U-matic, Video 2000, Philips VCR, EIAJ Type I, 1" Type-B, 1" Type-C, 2" Quad, VHD (Video High Density), Composite Video (CVBS)) and **Speed** (SP, LP, EP / SLP, VP, ET, HiFi, U-matic low/high band). Each dropdown only offers what exists for the choices to its left; the resulting profile name is shown beside them.
- **Use params JSON file** overrides parameters of the selected profile with a vhs-decode params JSON (`--params-file`), the same file vhs-decode's `--params_file` takes. See [Notes → Params JSON](#notes).
- **Detect profile/format from file name** (on by default): choosing an input such as `VHS_NTSC_LP_Tape_02.flac`, `NTSC_βmax_HiFi.flac` or `PAL U-Matic SP 28.6msps.u8` sets the profile, the input format (from the extension) and the sample rate (from an `NNmsps` / `NNMHz` token). Parts the name leaves out are kept from the current selection, and a frequency you typed is never replaced.
- **Frequency** left blank uses the rate in a FLAC capture's header (FLAC stores 40 MHz as 40000 Hz), else 40 MHz. The rate is written to the `.tbc.json` as `videoParameters.rfSourceSampleRate` in Hz, which tbc-tools' audio alignment reads.
- **MT distance size → Auto** (on by default) sizes `--mt-distance-size` from available memory, the thread count, the sample rate, the system's field rate and the input length; hover it to see the working and the estimated peak memory. Untick Auto to set it by hand.
- **Threads** defaults to the number of physical CPU cores, counting each hyper-threaded core once: on an 18-core / 36-thread i9-7980XE decoding PAL Hi8 for 75 s, 18 threads wrote about 5 % more output than 29 or 36 threads did.
- Stock decode options: **IRE0 adjust** = Back porch + H-sync (`--ire0-adjust backporch,hsync`), **FM audio notch Q** = Profile default (no flag: Q 1 for Video8, Hi8 and NTSC Betamax Hi-Fi, off for the rest), **Detect chroma track phase** on, **sub-deemphasis** on.
- **Composite Video (CVBS)** profiles decode a capture of the composite video signal itself. The form then shows the CVBS options, all off by default, in the places of the FM recording ones above: **Clamp + AGC** (`--clamp-agc`) with its **AGC gain factor** (`--agc-gain-factor`), **Fixed levels** (`--no-auto-sync`) and **Right-hand hsync** (`--right-hand-hsync`). See [Usage → Examples](#examples).
- **File** menu: open input, choose output, open params JSON, launch tbc-analyse, quit. **Update** menu: version, check for updates, check at startup, open the releases page.

### Run from source

```bash
python3 -m venv .venv-launcher
source .venv-launcher/bin/activate
python -m pip install -r requirements-launcher.txt
python decode.py
```

If your distro uses an externally-managed Python environment (PEP 668), use this venv flow instead of installing launcher dependencies into system Python.

### CLI passthrough via dispatcher

`decode.py` also forwards normal CLI args directly to `tape-decode`:

```bash
python3 decode.py decode --profile PAL_VHS --luma-out out.tbc capture.flac
```

### Build/package notes

- Windows EXE launcher bundle: `scripts/ci/build-windows-decode-bin.py`
- macOS app bundle launcher: `scripts/ci/build-macos-decode-bin.py`
- Linux launcher binary for AppImage staging: `scripts/ci/build-linux-decode-bin.py`
- Linux `.deb` around the launcher binary: `scripts/release/build-deb.sh <version> <amd64|arm64> dist/decode-rust-gui <out-dir>`
- Windows installer (Inno Setup): `resources/windows/decode-rust-gui.iss`
- Shared Git version resolver (MISRC-style): `scripts/ci/git-version.sh`
- Launcher version: CI writes the build version into `decode_version.py` before packaging; source runs report `dev` and never prompt for updates.

x86-64 level builds, as CI makes them: one per level with `-C target-cpu` (`x86-64`, `x86-64-v2`, `x86-64-v3`, `x86-64-v4`), which enables the level's whole feature set (FMA, BMI, ...), on the nightly toolchain, which turns on the portable-SIMD kernels. CI passes the CPU through `--config "target.<triple>.rustflags=[...]"` so it adds to `.cargo/config.toml`'s per-target flags rather than replacing them:

```bash
for level in v1 v2 v3 v4; do
  cpu=$([ "$level" = v1 ] && echo x86-64 || echo "x86-64-$level")
  CARGO_TARGET_DIR="target-x86-64-$level" cargo +nightly build --release \
    --target x86_64-unknown-linux-gnu --bin tape-decode \
    --config "target.x86_64-unknown-linux-gnu.rustflags=[\"-C\", \"target-cpu=$cpu\"]"
done
```

Linux local packaging sequence (matching CI workflow):

```bash
cargo build --release --target x86_64-unknown-linux-gnu --bin tape-decode
source .venv-launcher/bin/activate
python -m pip install pyinstaller -r requirements-launcher.txt
TAPE_DECODE_BIN=target/x86_64-unknown-linux-gnu/release/tape-decode \
  python scripts/ci/build-linux-decode-bin.py
QT_QPA_PLATFORM=offscreen ./dist/decode-rust-gui --selftest
sh scripts/release/build-deb.sh "$(scripts/ci/git-version.sh)" amd64 dist/decode-rust-gui dist
```

For Linux arm64 local builds, replace `x86_64-unknown-linux-gnu` with `aarch64-unknown-linux-gnu` in both commands (and `amd64` with `arm64` for the `.deb`).

Windows installer, from a Windows shell after the launcher build:

```powershell
iscc /DAppVersion=<version> /DArch=x86_64 /DSourceExe=dist\decode-rust-gui.exe /DOutDir=. resources\windows\decode-rust-gui.iss
```

GitHub Actions release formatting mirrors MISRC:
- `workflow_dispatch` supports `create_release` and `release_tag` inputs.
- Artifact names are versioned and architecture-scoped:
  - `decode-rust-gui-linux_<version>_<arch>.zip` (AppImage) and `decode-rust-gui-linux_<version>_<amd64|arm64>.deb`
  - `decode-rust-gui-windows_<version>_<arch>.zip` (EXE) and `decode-rust-gui-windows_<version>_<arch>_setup.exe`
  - `decode-rust-gui-macos_<version>_<arch>.dmg`
- Version is resolved from tags (`v*`) or `scripts/ci/git-version.sh` fallback (`dev-<sha>` style).

Releases build every platform from `.github/workflows/build.yml` (push a `v*` tag, or dispatch it with `create_release=true`). `build_linux_decode.yml`, `build_windows_decode.yml` and `build_macos_decode.yml` are single-platform test builds (manual dispatch, portable artifacts only).

Developer notes for the launcher internals are in [docs/DEV_NOTE_decode_launcher.md](docs/DEV_NOTE_decode_launcher.md).

### Examples

**List available profiles**

```bash
tape-decode list-profiles
```

Output:

```text
405_BETAMAX
819_QUADRUPLEX
MESECAM_VHS
...
```

**Decode a 40 MHz PAL VHS tape from `capture.flac`**

```bash
tape-decode decode \
  --luma-out decoded.tbc \
  --chroma-out decoded_chroma.tbc \
  --metadata-out decoded.tbc.json \
  --profile PAL_VHS \
  --frequency 40 \
  --input-format flac \
  capture.flac
```

**Decode a 16 MHZ NTSC VHS tape from `capture.u8`, with 16 threads and 60 field per-thread offset**

```bash
tape-decode decode \
  --luma-out decoded.tbc \
  --chroma-out decoded_chroma.tbc \
  --metadata-out decoded.tbc.json \
  --profile NTSC_VHS \
  --frequency 16 \
  --mt-threads 16 \
  --mt-distance-size 60 \
  capture.u8
```

**Composite (CVBS) formats write a single combined `.tbc`**

SMPTE Type C (`*_TYPEC`), Quadruplex (`*_QUADRUPLEX`), Type B and VHD profiles - including the direct-composite SECAM variants (`SECAM_QUADRUPLEX`, `SECAM_TYPEC`) - record the whole composite signal: the luma `.tbc` already contains the combined composite (luma + chroma), so these formats write a single `.tbc` plus the `.tbc.json` sidecar and `--chroma-out` is ignored (with a warning). The Decode Launcher GUI detects this and disables the chroma-output checkbox for them.

```bash
tape-decode decode \
  --luma-out decoded.tbc \
  --chroma-out decoded_chroma.tbc \
  --metadata-out decoded.tbc.json \
  --profile PAL_QUADRUPLEX \
  --frequency 40 \
  --input-format flac \
  capture.flac
# WARN: Composite (CVBS) profile: the luma output is the combined composite
# signal, so --chroma-out is ignored and a single .tbc is written
```

Colour is decoded downstream from that single combined `.tbc` (e.g. `tbc-chroma-decoder --input-json decoded.tbc.json decoded.tbc`).

**Composite video (CVBS) captures**

The `NTSC_CVBS`, `PAL_CVBS`, `MPAL_CVBS` (PAL-M) and `SECAM_CVBS` profiles decode a direct capture of a composite video signal, the port of vhs-decode's `cvbs-decode`: the samples are the video, so there is no FM demodulation, de-emphasis or dropout detection, and the sync, time base correction and output are the tape decoder's. Like the composite tape formats they write a single `.tbc`, at the capture's own sample rate (no resampling).

```bash
tape-decode decode \
  --luma-out decoded.tbc \
  --metadata-out decoded.tbc.json \
  --profile PAL_CVBS \
  --input-format flac \
  --mt-threads 8 \
  cvbs_capture.flac
```

- The levels are measured from each field's sync tip and back porch, so the capture's gain and offset do not matter. `--no-auto-sync` takes them as recorded instead, with the sync tip at negative full scale and white near positive full scale.
- `--clamp-agc` clamps every line to its blanking level and sets each field's gain from its sync depth, for captures whose level drifts or hums. `--agc-gain-factor` scales that gain (above 1 lowers white); `--agc-set-gain` fixes it, as the sync tip to blanking distance in fractions of the input's full scale.
- NTSC lines are locked to the colour burst, which also gives each field its place in the four-field colour sequence (`fieldPhaseID`); `--disable-burst-hsync` leaves them on the sync alone.
- The right-edge hsync refinement is off for a clean source; `--right-hand-hsync` turns it on for a capture of tape playback.
- The sidecar's black and white are the standard levels (`--level-adjust` defaults to 0 here, 0.1 on tape profiles).
- The luma band is limited to the video bandwidth before the 4fsc resample (`video_lpf_freq`: 12 MHz for 525-line, 14 MHz for 625-line, half of which is the -6 dB point), which keeps noise above the output's Nyquist frequency from folding into the picture.
- `--nldeemp` and `--subdeemp` are refused. `MPAL_CVBS` has been tested on hacktv-generated PAL-M only, not yet on a hardware capture.

**Livestream 40 MHz PAL VHS from `/dev/cxadc0`**

```bash
cat /dev/cxadc0 \
  | tape-decode decode \
    --luma-out - \
    --profile PAL_VHS \
    --frequency 40 \
    --mt-threads 16 \
    --mt-distance-size 60 \
    - \
  | ffmpeg \
    -f rawvideo \
    -pixel_format gray16le \
    -video_size 1135x626 \
    -r 25 \
    -i - \
    -f yuv4mpegpipe \
    -filter:v "format=yuv444p" \
    - \
  | mpv -
```

## Notes

<details>
<summary>Params JSON: vhs-decode <code>--params_file</code> schema</summary>

`--params-file <JSON>` (also spelled `--params_file`, as in vhs-decode) overrides parameters of the profile chosen with `--profile` or `--profile-file`. It takes the same file as vhs-decode's `--params_file`: a `sys_params` and an `rf_params` object, keyed by vhs-decode's parameter names.

```json
{
  "sys_params": { "hsyncPulseUS": 4.8 },
  "rf_params": { "deemph_gain": 12.0, "video_lpf_freq": 3200000, "video_rf_peak_freq": 4000000 }
}
```

- Each key replaces that parameter of the selected profile; parameters the file leaves out keep the profile's values.
- As in vhs-decode, a key the group does not have is reported and left unchanged. Keys of vhs-decode features tape-decode does not implement are reported as such (see below).
- Check the result with `tape-decode write-profile --profile PAL_VHS --params-file my.json --out -`, which prints the profile the decode would use and the changes made.
- In the launcher, tick **Use params JSON file** and drop or browse to the file; the System / Format / Speed selection stays the base. Auto MT distance uses the file's `FPS` when it sets one.

vhs-decode names that tape-decode stores under another name or inside a group:

| vhs-decode | tape-decode profile |
|---|---|
| `FPS`, `activeVideoUS`, `colorBurstUS`, `eqPulseUS`, `hsyncPulseUS`, `vsyncPulseUS`, `numPulses`, `outputZero`, `LD_VITS_whitelocs` | `sys_params.fps`, `active_video_us`, `color_burst_us`, `eq_pulse_us`, `hsync_pulse_us`, `vsync_pulse_us`, `num_pulses`, `output_zero`, `ld_vits_whitelocs` |
| `deemph_mid`, `deemph_gain`, `deemph_q` | `decoder_params.deemph.{mid, gain, q}` |
| `video_bpf_low`, `video_bpf_high`, `video_bpf_order` | `decoder_params.video_bpf.{low, high, order}` |
| `boost_bpf_low`, `boost_bpf_high`, `boost_bpf_mult` | `decoder_params.boost_bpf.{low, high, mult}` |
| `video_rf_peak_freq`, `video_rf_peak_gain`, `video_rf_peak_bandwidth` | `decoder_params.video_rf_peak.{freq, gain, bandwidth}` |
| `fm_audio_channel_0_freq`, `fm_audio_channel_1_freq` | `decoder_params.fm_audio_channels.{channel_0_freq, channel_1_freq}` |
| `boost_rf_linear_0`, `boost_rf_linear_20`, `start_rf_linear` | `decoder_params.boost_ramp.{rf_linear_0, rf_linear_20, start_freq}` |
| `nonlinear_highpass_freq`, `nonlinear_highpass_limit_h`, `nonlinear_highpass_limit_l`, `nonlinear_exp_scaling`, `nonlinear_scaling_1`, `nonlinear_scaling_2`, `nonlinear_static_factor`, `nonlinear_bandpass_upper`, `nonlinear_amp_lpf_freq`, `use_sub_deemphasis` | `decoder_params.nonlinear.{highpass_freq, highpass_limit_h, highpass_limit_l, exp_scaling, scaling_1, scaling_2, static_factor, bandpass_upper, amp_lpf_freq, use_sub_deemphasis}` |
| `nonlinear_logistic_mid`, `nonlinear_logistic_rate` | `decoder_params.nonlinear.logistic.{mid, rate}` |
| `video_custom_luma_filters` entries `{"type": "analog" \| "highshelf" \| "lowshelf", ...}` | `{"kind": "Analog" \| "Shelf", "shelf_kind": "High" \| "Low", ...}` |

All other names are the same in both (`ire0`, `hz_ire`, `vsync_ire`, `fsc_mhz`, `video_lpf_freq`, `color_under_carrier`, `chroma_bpf_upper`, `chroma_rotation`, `video_eq`, ...). A group that is off in the profile (for example `video_bpf` on VHS) is turned on by setting all of its parameters. vhs-decode's `video_eq` bands carry a `gain` that vhs-decode itself does not read; it is dropped.

tape-decode parameters with no vhs-decode counterpart, named in the same style: `color_system` (`sys_params`), `chroma_offset`, `chroma_deemphasis_enabled`, `is_composite_color`, `baseband`, `nonlinear_bandpass_order` (`rf_params`).

vhs-decode parameters tape-decode does not use (reported, not applied): `sys_params` `LD_VITS_code_slices`, `analog_audio`, `audio_lfreq`, `audio_rfreq`, `audio_rfreq_AC3`, `fieldPhases`, `firstFieldH`, `outfreq`, `outlinelen_pilot`, `pilot_mhz`; `rf_params` `MTF_basemult`, `MTF_freq`, `MTF_poledist`, `audio_filterorder`, `audio_filterwidth`, `audio_notchorder`, `audio_notchwidth`, `boost_rf_linear_double`, `deemph_tau`, `luma_carrier`, `video_bpf_high_order`, `video_bpf_low_order`, `video_bpf_supergauss`, `video_deemp`, `video_hpf_freq`, `video_hpf_order`.

</details>

<details>
<summary>Metadata: System and Format in the <code>.tbc.json</code></summary>

With `--profile`, the sidecar's `system` and `tapeFormat` come from the profile name (`NTSC_VHS_LP` gives NTSC / VHS). A `--profile-file` profile has no name: `system` comes from its line standard and colour system (`PAL`, `NTSC`, `MPAL` for 525-line PAL, `SECAM`, `405`, `819`) and `tapeFormat` is `custom`. A params file does not change either. `medium` is `TAPE`, or `CVBS` for a composite video capture profile.

</details>

## Using in your project

The tape-decode crate hosting the main decoder can be used as a library in your Rust project. You can also use a `cdylib` to call the decoder from other languages.

## License

This project is based on vhs-decode, which is licensed under GPL-3.0. The Rust port is also licensed under GPL-3.0. See [COPYING](COPYING) for details.
