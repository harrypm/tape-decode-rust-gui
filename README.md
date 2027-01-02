# tape-decode

A FM RF --> 4fsc .tbc (CVBS/S-Video) decoder for analog videotape tape formats, written in Rust. Ported from the [vhs-decode](https://github.com/oyvindln/vhs-decode) project, with a cut off at commit [6cfd37b5](https://github.com/oyvindln/vhs-decode/commit/6cfd37b5b910a17b4cc89f88cbb117a0560a4d70).

It also decodes the FM audio of VHS HiFi, Video8, Hi8 and NTSC Betamax HiFi captures to FLAC or WAV (`tape-decode hifi-decode`), ported from vhs-decode's HiFi-Decode at commit [15e480ac](https://github.com/oyvindln/vhs-decode/commit/15e480ac); Betamax HiFi follows the decoder of [MISRC GUI](https://github.com/harrypm/MISRC-GUI) at commit edd17064.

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
| Windows | `decode-rust-gui-windows_<version>_<arch>_setup.exe` (Start Menu entry, uninstaller, per-user by default) | `decode-rust-gui-windows_<version>_<arch>.zip` (a folder: unzip it anywhere and run `decode-rust-gui.exe` in it; keep `_internal` beside the EXE) |
| Linux | `decode-rust-gui-linux_<version>_<amd64\|arm64>.deb` (`sudo apt install ./decode-rust-gui-linux_*.deb`) | `decode-rust-gui-linux_<version>_<arch>.zip` (AppImage) |
| macOS | `decode-rust-gui-macos_<version>_<arch>.dmg` | |
| Android (ARM64) | | `tape-decode-android_<version>_arm64.zip` (the `tape-decode` command-line decoder alone, for [Termux](https://termux.dev): see [docs/ANDROID.md](docs/ANDROID.md)) |

Every desktop package is self-contained and starts from its files as they lie, with nothing unpacked at start: the launcher bundles the parts of Qt it uses, the profiles and the `tape-decode` binary (x86-64 builds carry one per [CPU feature level](https://en.wikipedia.org/wiki/X86-64#Microarchitecture_levels); Auto asks the baseline build for this CPU's level with `tape-decode cpu-level` and runs the highest build up to it. The launcher shows the level and greys out the builds the CPU cannot run; a level can still be forced).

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
  cvbs-decode    Decode a capture of the composite video signal itself (CVBS), with a CVBS profile
  hifi-decode    Decode the FM audio (VHS HiFi, Video8 and Hi8 AFM, Betamax HiFi) of an RF capture to an audio file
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
          Input format. Without it, the one the input file's extension states (.flac, .ldf, .s16, .u16, .r16, .u8, .r8, .s8, .f32), else u8

          Possible values:
          - u8:    Unsigned 8-bit samples
          - s8:    Signed 8-bit samples
          - s16le: Signed little-endian 16-bit samples
          - u16le: Unsigned little-endian 16-bit samples
          - f32le: Little-endian 32-bit float samples
          - flac:  Mono FLAC stream (decoded to its native bit depth)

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
          Clamp every line of a CVBS capture to the blanking level and set the gain from the sync pulses. A CVBS profile does so by default; --no-clamp-agc turns it off

      --no-clamp-agc
          Leave the lines of a CVBS capture as captured, without the clamp to the blanking level

      --agc-gain-factor <FACTOR>
          Factor on the gain the line clamp sets; above 1 lowers the white level. [default: 1]

      --agc-set-gain <FRACTION>
          Fix the gain of the line clamp: the sync tip to blanking distance as a fraction of the input's full scale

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

`hifi-decode` (`tape-decode hifi-decode --help`):

```text
Decode the FM audio (VHS HiFi, Video8 and Hi8 AFM, Betamax HiFi) of an RF capture to an audio file

Usage: tape-decode hifi-decode [OPTIONS] <--profile <PROFILE>|--profile-file <PROFILE_FILE>> <INFILE> <OUTFILE>

Arguments:
  <INFILE>
          Input RF capture file, or `-` to read from standard input

  <OUTFILE>
          Output audio file: 16-bit WAV when it ends in `.wav` or is `-` (standard output), 24-bit FLAC otherwise. The dual mono modes write `_channel_1` and `_channel_2` files

Options:
      --profile <PROFILE>
          Profile name: the tape format and TV system of the recording

      --profile-file <PROFILE_FILE>
          Path to a profile to load instead of an embedded profile

      --params-file <JSON>
          vhs-decode params JSON overriding the profile: `sys_params` and `rf_params` objects keyed by vhs-decode parameter names

      --frequency <FREQUENCY>
          Input RF sample rate in MHz; Hz, kHz, MHz, M, and k suffixes are accepted. Defaults to the rate in a FLAC input's header, else 40 MHz

      --input-format <INPUT_FORMAT>
          Input format. Without it, the one the input file's extension states (.flac, .ldf, .s16, .u16, .r16, .u8, .r8, .s8, .f32), else u8

          Possible values:
          - u8:    Unsigned 8-bit samples
          - s8:    Signed 8-bit samples
          - s16le: Signed little-endian 16-bit samples
          - u16le: Unsigned little-endian 16-bit samples
          - f32le: Little-endian 32-bit float samples
          - flac:  Mono FLAC stream (decoded to its native bit depth)

      --overwrite
          Allow overwriting outputs

      --debug
          Enable debug-level logging unless RUST_LOG supplies an explicit filter

      --threads <THREADS>
          Number of threads for each stage that runs in parallel: decoding a FLAC capture, demodulating and finishing the blocks; defaults to the number of CPUs

      --monitor
          Also write the audio to standard output as 16-bit WAV while it is decoded, for listening to a decode as it runs. Needs an output file

      --stop-on-stdin-close
          End the decode when standard input closes, finishing the files with the audio decoded so far: how a program that runs the decode stops it early. Not with the capture on standard input

      --audio-mode <AUDIO_MODE>
          What the output channels carry. Defaults to the format's own: stereo for VHS and Betamax, mid-side for Video8 and Hi8. The carriers are mixed after their noise reduction is undone

          Possible values:
          - stereo:             The two carriers as left and right
          - mid-side:           The carriers hold the sum and the difference of left and right
          - dual-mono:          The two carriers as separate mono files
          - dual-mono-mid-side: Sum and difference of the carriers as separate mono files
          - left:               The first carrier only, on both channels
          - right:              The second carrier only, on both channels
          - sum:                The mix of both carriers on both channels

      --audio-rate <AUDIO_RATE>
          Output sample rate in Hz. Betamax HiFi decodes at 48000 Hz only

          [default: 48000]

      --gain <GAIN>
          Factor on the output level

          [default: 1]

      --normalize
          Raise the finished audio so its peak sits at full scale. The audio is kept in a temporary file beside the output until the peak is known

      --bias-guess
          Measure the carrier frequencies over the capture's first ten seconds and decode around them. Needs an input that can be read twice. Not for Betamax HiFi

      --auto-fine-tune
          Centre each half second's carrier filters on the carriers measured in it. Not for Betamax HiFi

      --left-carrier <FREQUENCY>
          Centre frequency of the first carrier in MHz, replacing the profile's. Not for Betamax HiFi, which has four

      --right-carrier <FREQUENCY>
          Centre frequency of the second carrier in MHz, replacing the profile's. Not for Betamax HiFi

      --left-deviation <FREQUENCY>
          Peak deviation of the first carrier in MHz, replacing the format's

      --right-deviation <FREQUENCY>
          Peak deviation of the second carrier in MHz, replacing the format's

      --no-head-switch-interpolation
          Leave the head-switch pulses in the audio

      --dropout-compensation <DROPOUT_COMPENSATION>
          What to do where a carrier is lost

          Possible values:
          - full: Fill a VHS or Betamax dropout from the other channel, or mute it where both are lost. Video8 and Hi8 dropouts are muted: a lost difference carrier leaves mono
          - mute: Always mute dropouts
          - off:  Leave dropouts as they are

          [default: full]

      --spectral-nr <AMOUNT>
          Amount of broadband spectral noise reduction, from 0 (off) to 1

          [default: 0]

      --no-expander
          Leave the audio compressed: skip the noise reduction's expander. Betamax HiFi's expander and de-emphasis are fixed: the options that tune them do not apply to it

      --expander-gain <DB>
          Gain after expansion in dB. Defaults to the format's: 30 for VHS, 0 for Video8 and Hi8

      --expander-ratio <RATIO>
          Expansion ratio. Defaults to 2

      --expander-detection <EXPANDER_DETECTION>
          How the expander measures the level. Defaults to peak

          Possible values:
          - peak: Peak detection, as the tape standards specify
          - rms:  RMS detection, as some decks use

      --expander-attack <SECONDS>
          Attack time constant of the expander in seconds

      --expander-hold <SECONDS>
          Time the expander holds its level before releasing, in seconds

      --expander-release <SECONDS>
          Release time constant of the expander in seconds

      --expander-weighting-low-tau <SECONDS>
          Low corner of the expander's weighting shelf, as a time constant in seconds

      --expander-weighting-high-tau <SECONDS>
          High corner of the expander's weighting shelf, as a time constant in seconds

      --no-deemphasis
          Leave the audio emphasised: skip both de-emphasis stages

      --deemphasis-low-tau <SECONDS>
          Low corner of the FM de-emphasis shelf, as a time constant in seconds

      --deemphasis-high-tau <SECONDS>
          High corner of the FM de-emphasis shelf, as a time constant in seconds

      --nr-deemphasis-low-tau <SECONDS>
          Low corner of the noise reduction's de-emphasis shelf, as a time constant in seconds

      --nr-deemphasis-high-tau <SECONDS>
          High corner of the noise reduction's de-emphasis shelf, as a time constant in seconds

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

The launcher defaults to guided `tape-decode decode` command creation, builds a `tape-decode cvbs-decode` command for a capture of composite video from the same form, opens a HiFi-Decode window with dials, a preview, pause and stop for that decode, and can also run `list-profiles`, `compare`, and `write-profile` (their arguments go in **Extra arguments**). **Start** runs the command, **Pause** holds it and **Stop** ends it; what it writes is shown on the launcher's **Log** tab, on Windows, macOS and Linux alike, and no terminal window opens. The **Command preview** line always shows the exact command that will run.

### Using the launcher

<img width="600" alt="Format dropdown with the full tape format names" src="docs/images/launcher-format-dark.png" />

> System / Format / Speed dropdowns: `NTSC_βmax_HiFi_Tape_01_40msps.flac` selected NTSC / Betamax (β) / HiFi from its name.

<img width="600" alt="Update menu" src="docs/images/launcher-update-menu-dark.png" />

> The Update menu.

<img width="600" alt="The cvbs-decode tool with the CVBS options" src="docs/images/launcher-cvbs-dark.png" />

> The **tape-decode cvbs-decode (guided)** tool: `Camcorder_out_cvbs_pal_16-bit_17.9msps.flac` selected PAL, flac and 17.9 MHz from its name; the format is Composite Video (CVBS) alone.

<img width="600" alt="The HiFi-Decode window with its expander controls open" src="docs/images/launcher-hifi-window-dark.png" />

> The **HiFi-Decode window** on the same capture, its expander controls open.

<img width="600" alt="The HiFi Decoder tab of a Hi8 capture" src="docs/images/launcher-hifi-tab-dark.png" />

> **Decode HiFi** ticked for a Hi8 capture: the HiFi Decoder tab, which decodes the capture's audio with the video decode.

<img width="600" alt="The Log tab after a list-profiles run" src="docs/images/launcher-log-tab-dark.png" />

> The **Log** tab: the started command, what it wrote and how it ended, with the status at the top right.

- **Profile**: pick the tape with three linked dropdowns, **System** (PAL, NTSC, SECAM, MESECAM, PAL-M, PAL60, NTSC 4.43, N-Linha, 405-line, 819-line), **Format** (full names: VHS, S-VHS, Betamax (β), SuperBeta (β), Video8, Hi8, U-matic, Video 2000, Philips VCR, EIAJ Type I, 1" Type-B, 1" Type-C, 2" Quad, VHD (Video High Density), Composite Video (CVBS)) and **Speed** (SP, LP, EP / SLP, VP, ET, HiFi, U-matic low/high band). Each dropdown only offers what exists for the choices to its left; the resulting profile name is shown beside them.
- **Use params JSON file** overrides parameters of the selected profile with a vhs-decode params JSON (`--params-file`), the same file vhs-decode's `--params_file` takes. See [Notes → Params JSON](#notes).
- **Detect profile/format from file name** (on by default): choosing an input such as `VHS_NTSC_LP_Tape_02.flac`, `NTSC_βmax_HiFi.flac` or `PAL U-Matic SP 28.6msps.u8` sets the profile, the input format (from the extension) and the sample rate (from an `NNmsps` / `NNMHz` token). Parts the name leaves out are kept from the current selection, and a frequency you typed is never replaced.
- **Frequency** left blank uses the rate in a FLAC capture's header (FLAC stores 40 MHz as 40000 Hz), else 40 MHz. The rate is written to the `.tbc.json` as `videoParameters.rfSourceSampleRate` in Hz, which tbc-tools' audio alignment reads.
- **MT distance size → Auto** (on by default) sizes `--mt-distance-size` from available memory, the thread count, the sample rate, the system's field rate and the input length; hover it to see the working and the estimated peak memory. Untick Auto to set it by hand.
- **Threads** defaults to the number of physical CPU cores, counting each hyper-threaded core once: on an 18-core / 36-thread i9-7980XE decoding PAL Hi8 for 75 s, 18 threads wrote about 5 % more output than 29 or 36 threads did.
- Stock decode options: **IRE0 adjust** = Back porch + H-sync (`--ire0-adjust backporch,hsync`), **FM audio notch Q** = Profile default (no flag: Q 1 for Video8, Hi8 and NTSC Betamax Hi-Fi, off for the rest), **Detect chroma track phase** on, **sub-deemphasis** on.
- **Composite Video (CVBS)** profiles decode a capture of the composite video signal itself. The form then shows the CVBS options in the places of the FM recording ones above: **Clamp + AGC** (`--clamp-agc`, on by default; unticked it passes `--no-clamp-agc`) with its **AGC gain factor** (`--agc-gain-factor`), and, off by default, **Fixed levels** (`--no-auto-sync`) and **Right-hand hsync** (`--right-hand-hsync`). See [Usage → Examples](#examples).
- **Tool → tape-decode cvbs-decode (guided)** builds a `tape-decode cvbs-decode` command from the form for such a capture. It offers the CVBS profiles alone: **Format** is Composite Video (CVBS) and cannot be changed, **System** lists the systems that have one, and a file name sets the system and no other format. **Speed** offers **Baseband** and, for progressive video from a game console or home computer, **240p** (NTSC, PAL-M, PAL60, NTSC 4.43) or **288p** (PAL, SECAM); a `240p` or `288p` token in the file name selects it, and changing the system keeps it. A file name names NTSC 4.43 as `NTSC443`, `NTSC-4.43` or `NTSC 4.43`, and PAL60 as `PAL60` or `PAL-60`. The decode tool with that format chosen builds `tape-decode decode` with the same profile, which decodes the same.
- **Tool → tape-decode hifi-decode (HiFi-Decode window)**, also **File → Open HiFi-Decode window**, opens a window laid out like vhs-decode's HiFi-Decode GUI that runs `tape-decode hifi-decode` from its own controls. It takes the capture chosen in the form and reads the format, TV standard and sample rate from its name. The sample format needs no setting: a capture is FLAC by its content, else what its extension says (`.u8` `.r8` `.s8` `.s16` `.u16` `.r16` `.f32`), else unsigned 8-bit.
  - Sections, folded until clicked: input options, format options (VHS, Video8/Hi8, Betamax (β); PAL or NTSC), carrier frequencies and deviations, the expander's and the de-emphasis's time constants on dials, noise reduction, dropout compensation and head switch interpolation, audio mode, sample rate, gain and threads. **Plot** draws the response of the expander's weighting and of the de-emphasis as the dials stand.
  - **Play** decodes to the output file. **Preview** (the button left of ▶) also plays all of the audio, as **Preview Mode** sets: *Preview with decode* decodes the file at full speed and plays it at the speed it was recorded, from the start behind the decode (the audio waits in a temporary file beside the output, about 10 MB a minute, and plays on after the file is finished); *Preview real-time* decodes the file at full speed and plays as fast as the decoder, rounded down to 1×, 1.25×, 1.5×, 2×, 2.5×, 3×, 4×, 5×, 6×, 8× or 10×, the pitch rising with the speed (the status line shows the speed); *Preview only* plays at the speed it was recorded without writing a file, the decoder held to at most 30 s ahead. ▶ decodes to the file without playing. **Pause** holds the decode, **Stop** ends it and leaves a finished file of the audio decoded so far. The line under the buttons shows progress and speed, and the decoder's log is in the details of the finished notice.
  - Betamax HiFi is NTSC only and decodes at 48000 Hz with its carriers, expander and de-emphasis fixed: those controls are greyed.
  - The preview plays through Qt's audio output (`PyQt6.QtMultimedia`), which the release bundles carry. A source install needs that module (`python3-pyqt6.qtmultimedia` on Debian and Ubuntu; it is part of the `PyQt6` wheel); without it the window still decodes and says why it cannot preview. Where the decode runs slower than real time, as Betamax HiFi at 40 MHz does on most machines, a preview plays in stretches: it waits for 5 s of audio each time it runs dry, and the status line says so.
- **Decode HiFi** (decode tool; Video8 and Hi8 profiles, and the NTSC Betamax and SuperBeta ones, whose FM audio is in the same capture as the video) adds a **HiFi Decoder** tab beside the form: the HiFi-Decode window's controls on the form's capture, writing `<output base>_audio.flac`. With **Decode with the video** ticked, as it is by default, **Start** starts the audio decode in the tab together with the video decode on the Log tab; **Allow overwrite** counts for the audio file too. Unticked, **Start** on that tab decodes the audio alone, and on the other tabs the video alone. The tab has no buttons of its own: **Start**, **Pause** and **Stop** under the tabs run its decode, the line under its sections shows progress and speed, and the decoder's log goes to the Log tab, each line marked `[hifi-decode]`. The sections it starts with are shown whole; opening more scrolls them. **Open in HiFi-Decode window** opens the HiFi-Decode window on the same capture, set as the tab is, for its preview and its own Play, Pause and Stop. VHS HiFi is a capture of its own and keeps to the two hifi-decode tools.
- **Start**, **Pause** and **Stop**, under every tab, run the selected tool's command and the HiFi Decoder tab's decode: both together, or either alone, as **Decode with the video** on that tab sets. **Start** runs the command and shows the Log tab. **Pause** holds it where it is, using no processor time and writing nothing, and turns into **Resume**; a decode that was paused writes the same files as one that was not. **Stop** ends it at once, paused or not: a video decode's `.tbc` files and `.tbc.json` keep every field written up to then and can be used as they are. A HiFi Decoder tab's decode is paused, resumed and stopped by the same buttons; stopped, it finishes its audio file with what it has decoded. A command or a HiFi decode that fails brings the Log tab into view; one that ends well leaves the tab in view where it is. One command runs at a time, and closing the launcher while one runs asks first, since the command ends with it. The HiFi-Decode window keeps its own Play, Pause and Stop.
- The **status** at the top right says how the command stands: `Ready`, `Running 0:12:40, 22800 fields, 30.1 FPS`, `Paused at 0:12:40`, `Finished with exit code 0 after 14 min 02 s`, `Stopped after 3 min 10 s`. A video decode's field count and rate are read every second from the metadata file it keeps up to date (so with **Write metadata output** ticked; without it they come from the decoder's own report every 500 fields); `hifi-decode` shows the audio decoded and the speed against real time. While the HiFi Decoder tab's decode runs alone, and after it ended last, the status is that tab's line: `HiFi: Decoding 0:00:25 of 0:02:43 (15 %)`.
- **Log** tab: the command line, everything the command writes to standard output and standard error as it is written (the decoder's log colours kept), when it was paused and resumed, and its exit code and run time when it ends. The HiFi Decoder tab's decode is there too: its command line, its log and how it ended, each line marked `[hifi-decode]`, warnings in yellow and errors in red. **Copy all** and **Save log…** take the text, **Clear** empties it, and the text of earlier runs stays until then (the last 50,000 lines).
- **File** menu: open input, choose output, open params JSON, launch tbc-analyse, open the HiFi-Decode window, quit. **Update** menu: version, check for updates, check at startup, open the releases page. **Help** menu: the [Tape Decode wiki](https://github.com/harrypm/tape-decode-rust-gui/wiki), the [tbc-tools wiki](https://github.com/harrypm/tbc-tools/wiki) and this README, each opened in the browser.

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

- Windows launcher bundle (folder `dist\decode-rust-gui` with the EXE and `_internal`): `scripts/ci/build-windows-decode-bin.py`
- macOS app bundle launcher: `scripts/ci/build-macos-decode-bin.py`
- Linux launcher bundle (folder `dist/decode-rust-gui`) for the AppImage and the `.deb`: `scripts/ci/build-linux-decode-bin.py`
- Linux `.deb` around the launcher folder: `scripts/release/build-deb.sh <version> <amd64|arm64> dist/decode-rust-gui <out-dir>`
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
QT_QPA_PLATFORM=offscreen ./dist/decode-rust-gui/decode-rust-gui --selftest
sh scripts/release/build-deb.sh "$(scripts/ci/git-version.sh)" amd64 dist/decode-rust-gui dist
```

For Linux arm64 local builds, replace `x86_64-unknown-linux-gnu` with `aarch64-unknown-linux-gnu` in both commands (and `amd64` with `arm64` for the `.deb`).

Windows installer, from a Windows shell after the launcher build:

```powershell
iscc /DAppVersion=<version> /DArch=x86_64 "/DSourceDir=$PWD\dist\decode-rust-gui" "/DOutDir=$PWD" resources\windows\decode-rust-gui.iss
```

GitHub Actions release formatting mirrors MISRC:
- `workflow_dispatch` supports `create_release` and `release_tag` inputs.
- Artifact names are versioned and architecture-scoped:
  - `decode-rust-gui-linux_<version>_<arch>.zip` (AppImage) and `decode-rust-gui-linux_<version>_<amd64|arm64>.deb`
  - `decode-rust-gui-windows_<version>_<arch>.zip` (the launcher folder) and `decode-rust-gui-windows_<version>_<arch>_setup.exe`
  - `decode-rust-gui-macos_<version>_<arch>.dmg`
  - `tape-decode-android_<version>_arm64.zip` (the command-line decoder, built and packed by `scripts/ci/build-android.sh <version> <out-dir>` with the Android NDK)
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

**SECAM on Quadruplex: colour fringes and the RF high boost**

On Quadruplex SECAM tapes the upper colour sideband of the FM signal (around 12 MHz) can come off the tape several dB weaker than the lower one (9 dB on the samples measured). The colour subcarrier then changes level and phase with the brightness, so every brightness edge kicks the colour: green and red fringes at the edges of bright objects, colour on black-and-white edges. `SECAM_QUADRUPLEX` puts its RF high-boost band on 10-14 MHz, where that sideband sits, with no boost by default. `--high-boost 3` to `--high-boost 5` restores the balance and cuts the false colour at edges by a third to two thirds, at the cost of some 10-20 % more colour noise and, on some tapes, a few more streaks; choose it per tape. In the launcher it goes in Extra arguments.

```bash
tape-decode decode \
  --luma-out decoded.tbc \
  --metadata-out decoded.tbc.json \
  --profile SECAM_QUADRUPLEX \
  --high-boost 3 \
  --frequency 40 \
  --input-format flac \
  capture.flac
```

**Composite video (CVBS) captures**

The `NTSC_CVBS`, `PAL_CVBS`, `MPAL_CVBS` (PAL-M), `PAL60_CVBS`, `NTSC443_CVBS` and `SECAM_CVBS` profiles decode a direct capture of a composite video signal, the port of vhs-decode's `cvbs-decode`: the samples are the video, so there is no FM demodulation, de-emphasis or dropout detection, and the sync, time base correction and output are the tape decoder's. Like the composite tape formats they write a single `.tbc`, at the capture's own sample rate (no resampling).

```bash
tape-decode cvbs-decode \
  --luma-out decoded.tbc \
  --metadata-out decoded.tbc.json \
  --profile PAL_CVBS \
  --input-format flac \
  --mt-threads 8 \
  cvbs_capture.flac
```

- `cvbs-decode` is `decode` for these profiles alone: it takes the same options, writes the same files and refuses a profile of an RF recording. `decode --profile PAL_CVBS` decodes the same.
- The levels are measured from each field's sync tip and back porch, so the capture's gain and offset do not matter. `--no-auto-sync` takes them as recorded instead, with the sync tip at negative full scale and white near positive full scale.
- Every line is clamped to its blanking level and each field's gain set from its sync depth, by default (`--clamp-agc`): an AC-coupled capture's level drifts down the field with the picture's content, and some captures hum. `--no-clamp-agc` leaves the lines as captured; `--no-auto-sync` does too unless `--clamp-agc` is given with it. `--agc-gain-factor` scales that gain (above 1 lowers white); `--agc-set-gain` fixes it, as the sync tip to blanking distance in fractions of the input's full scale.
- NTSC lines are locked to the colour burst, which also gives each field its place in the four-field colour sequence (`fieldPhaseID`); `--disable-burst-hsync` leaves them on the sync alone.
- PAL60 and NTSC 4.43 are 525-line, 59.94 Hz video with colour on PAL's 4.43361875 MHz subcarrier, as a multi-standard VCR or a console plays a tape or game to a PAL set: PAL60 with PAL colour, 7:3 sync and no setup, NTSC 4.43 with NTSC colour, 10:4 sync and 7.5 IRE setup (none with `--ntscj`). The output has 1127 samples a line, 4fsc of the 4.43 MHz subcarrier to within 0.011 %. The subcarrier turns 281.78 cycles a line and keeps no place on the output's samples, so, as on PAL and PAL-M, the colour burst steadies the lines against their neighbours rather than locking them; `--disable-burst-hsync` leaves them on the sync alone. On simulated unstable captures the steadying halves the picture error of a VCR-like timebase and cuts a weak signal's by about 40 %.
- The sidecar's `system` is `PAL60` or `NTSC443`. Their colour decodes with tbc-tools' `pal2d` (PALcolour, which decodes NTSC 4.43 without its V-switch) in a tbc-tools that knows the two systems; Transform PAL and the NTSC comb filters need 625-line PAL's or NTSC-M's subcarrier and do not apply.
- The right-edge hsync refinement is off for a clean source; `--right-hand-hsync` turns it on for a capture of tape playback.
- The sidecar's black and white are the standard levels (`--level-adjust` defaults to 0 here, 0.1 on tape profiles).
- The luma band is limited to the video bandwidth before the 4fsc resample (`video_lpf_freq`: 12 MHz for NTSC and PAL-M, 14 MHz for 625-line, PAL60 and NTSC 4.43, half of which is the -6 dB point), which keeps noise above the output's Nyquist frequency from folding into the picture.
- `--nldeemp` and `--subdeemp` are refused. `MPAL_CVBS` has been tested on hacktv-generated PAL-M only, `PAL60_CVBS` on hacktv-generated PAL60 and `NTSC443_CVBS` on NTSC 4.43 from a hacktv with an added NTSC 4.43 mode; none of the three yet on a hardware capture.

`NTSC_CVBS_240P`, `MPAL_CVBS_240P`, `PAL60_CVBS_240P`, `NTSC443_CVBS_240P`, `PAL_CVBS_288P` and `SECAM_CVBS_288P` decode progressive video, the 240 or 288 lines a field of game consoles and home computers that do not interlace:

- Each field is found from its own vertical sync and runs to the next one: 262 or 263 lines on 525-line timing, 312 or 313 on 625-line timing. The vertical sync may be a standard first field's equalizing and broad pulses, broad pulses alone (as the NES sends), or one long pulse.
- Every field is placed as a first field, so the picture stays on the same output rows from field to field. A vertical sync that starts half a line off the source's lines, as a second field's does, puts line 0 on the earlier of the two lines it falls between, in every field alike.
- The fields are written first and second in turn from the first one, so the `.tbc` stays the field sequence tbc-tools expect. The sidecar says `"scanType": "progressive"` so that a tool can show and export each field as a picture of its own instead of weaving two into a frame. `--fallback-vsync`, `--relaxed-line0`, `--field-order-confidence` and `--field-order-action` are refused: they steer the interlaced field order.
- On NTSC the colour burst sets `fieldPhaseID` as on interlaced video when the source's subcarrier is locked to its lines; a console whose lines hold another count of subcarrier cycles (the NES and the Genesis) is timed by its sync, and its `fieldPhaseID` follows its place in the output.
- Tested on an NES capture and on hacktv-generated signals; not yet on a 288p hardware capture.

**FM audio (VHS HiFi, Video8, Hi8 and Betamax HiFi)**

`hifi-decode` decodes the FM audio the video heads recorded: VHS and S-VHS HiFi and Video8 and Hi8 AFM, the port of vhs-decode's `hifi-decode`, and NTSC Betamax HiFi, after the decoder of MISRC GUI. It takes the profiles, input formats and `--frequency` of `decode`, from a capture of the HiFi RF alone or of the video and HiFi RF together; the profile gives the carrier frequencies and the format its deviation, emphasis and noise reduction.

```bash
tape-decode hifi-decode \
  --profile PAL_VHS \
  --input-format flac \
  --frequency 10 \
  hifi_rf_capture.flac \
  audio.flac
```

- The output is 24-bit FLAC, or 16-bit WAV when its name ends in `.wav`, at 48 kHz unless `--audio-rate` sets another rate. It starts at the capture's first sample and runs for the capture's length, with no padding at either end.
- `--audio-mode` is `stereo` for VHS and Betamax, whose carriers are left and right, and `mid-side` for Video8 and Hi8, whose carriers are the sum and the difference of left and right. The noise reduction of each carrier is undone before the carriers are mixed: the recorder compressed each on its own. `left`, `right` and `sum` give mono from one carrier or both; `dual-mono` and `dual-mono-mid-side` write two mono files, `_channel_1` and `_channel_2`.
- Head-switch interpolation, dropout compensation, de-emphasis and the noise reduction's expander are on; `--no-head-switch-interpolation`, `--dropout-compensation off`, `--no-deemphasis` and `--no-expander` turn each off. `--spectral-nr 0.5` adds broadband spectral noise reduction, which is off by default.
- Where a carrier is lost, VHS and Betamax audio is filled from the other channel and muted where both are lost. Video8 and Hi8 audio is muted there: a mono Video8 recording has no difference carrier, and comes out as mono on both channels.
- The decode ends with a report: the peak level, each carrier's distance from its nominal frequency, the share of the capture with dropouts, and any carrier missing from half the capture or more (`No second carrier in 100.0 % of the capture`). A capture that decodes to silence has no FM audio carrier, or the profile or the sample rate is wrong.
- For a deck or a recording off the nominal carriers, `--bias-guess` measures them over the first ten seconds and decodes around those, and `--auto-fine-tune` centres the filters on the carriers of every half second (about twice the decoding time). `--left-carrier` and `--right-carrier` set them by hand.
- Betamax HiFi (`--profile NTSC_BETAMAX_HIFI`, for a SuperBeta HiFi tape too: its audio carriers are the same) has four carriers. Each head records left and right on a pair of its own, and each field is decoded from the carriers of the head on the tape. It decodes at 48 kHz only; its expander and de-emphasis are fixed, so of their options only `--no-expander` and `--no-deemphasis` apply; and `--bias-guess`, `--auto-fine-tune`, `--left-carrier` and `--right-carrier` are refused. PAL Betamax HiFi, which records its audio with heads of its own, is not decoded.
- `--normalize` raises the finished audio to full scale; `--gain` is a plain factor on the level.
- `-` reads the capture from standard input (not with `--bias-guess`, which reads it twice) and `-` as the output writes WAV to standard output.
- The carrier filters lean on fused multiply-add: an x86-64-v3 or v4 build, which the launcher's Auto picks where the CPU has them, or a `target-cpu=native` build as above, runs many times faster than the x86-64 baseline build. The output is the same from all of them.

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

With `--profile`, the sidecar's `system` and `tapeFormat` come from the profile name (`NTSC_VHS_LP` gives NTSC / VHS). A `--profile-file` profile has no name: `system` comes from its line standard, colour system and subcarrier (`PAL`, `NTSC`, `MPAL` for 525-line PAL, `PAL60` and `NTSC443` for 525-line PAL and NTSC on a 4.43 MHz subcarrier, `SECAM`, `405`, `819`) and `tapeFormat` is `custom`. A params file does not change either. `medium` is `TAPE`, or `CVBS` for a composite video capture profile. A `240P` or `288P` suffix is not part of the format (`NTSC_CVBS_240P` gives NTSC / CVBS): those profiles add `"scanType": "progressive"`. Interlaced sidecars carry no `scanType`, and a reader takes its absence for interlaced.

</details>

## Using in your project

The tape-decode crate hosting the main decoder can be used as a library in your Rust project. You can also use a `cdylib` to call the decoder from other languages.

## License

This project is based on vhs-decode, which is licensed under GPL-3.0. The Rust port is also licensed under GPL-3.0. See [COPYING](COPYING) for details.
