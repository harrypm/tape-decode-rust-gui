# Dev note: Decode Launcher (decode-rust-gui) internals

How the PyQt6 launcher is put together, the rules its layout follows, how the
automatic `--mt-distance-size` is derived, and how it is versioned, packaged
and updated. User-facing behaviour is in the README ("Decode Launcher GUI").

## Module map

| File | Role | Qt? |
|---|---|---|
| `decode.py` | Entry point / dispatcher: no args or a launcher alias opens the GUI, `--selftest` runs the self-test, anything else is passed to `tape-decode`. | no |
| `decode_launcher.py` | The window: form, `ProfileSelector`, menu bar, command building, launching on the Log tab, update-check UI. | yes |
| `decode_log.py` | The Log tab (`LogPanel`): runs the started command as a child process, shows its output, pauses, resumes and stops it; `AnsiText` takes the colour sequences out of the output, `DecodeProgress` reads how far a decode is. | yes |
| `decode_hifi_gui.py` | The HiFi-Decode window: its controls, the `hifi-decode` command they make, running, pausing and stopping the decoder, the audio preview, the response plot. Also runs alone (`python3 decode_hifi_gui.py [capture]`). | yes |
| `decode_detect.py` | Profile-name split/join, display labels and ordering for System / Format / Speed, field rate per system, file-name detection. | no |
| `decode_runtime.py` | `tape-decode` binary resolution (bundle, microarch levels from the CPU's real level), Qt environment isolation, profile listing, composite-profile and FM audio probes, the auto MT distance model, available memory, FLAC STREAMINFO parsing. | no |
| `decode_update.py` | GitHub latest-release query and version comparison (stdlib only). | no |
| `decode_version.py` | `VERSION`; `"dev"` in the repo, overwritten by CI before packaging. | no |
| `decode_selftest.py` | `--selftest`: Qt plugin load + isolation, bundled binary, CVBS and FM audio detection, file-name detection, update module import, the HiFi-Decode window, a command run on the Log tab. CI runs it on every bundle. | yes |

Keep logic that can be tested without a display in the Qt-free modules. Every
module the bundle imports must also be listed as a `--hidden-import` in all
three `scripts/ci/build-*-decode-bin.py` scripts; the self-test imports them
so a missing entry fails CI rather than the user.

## Profiles: System / Format / Speed

Embedded profile names follow `<SYSTEM>_<FORMAT>[_<SPEED>]`.
`decode_detect.split_profile_name` splits off a trailing speed only when it is
one of `_VARIANTS` (`SP LP EP VP ET HI HIFI 240P 288P`), so `NTSC_BETAMAX_HIFI` is
Betamax / HiFi, `PAL_UMATIC` is U-matic / base, `PAL_UMATIC_SP` is U-matic / SP,
`NTSC_CVBS_240P` is Composite Video (CVBS) / 240p.
Every embedded profile must split and rejoin to itself:

```python
from decode_detect import split_profile_name, join_profile_name
assert all(join_profile_name(*split_profile_name(p)) == p for p in profiles)
```

Do not split on the JSON `sys_params.base` / `format.base`: those are internal
(N-Linha's base is `MPAL`, all Hi8 speeds share `HI8`).

`ProfileSelector` fills each dropdown from what exists for the choices to its
left and keeps the user's format/speed when they exist under a new system,
or the speed's counterpart there (`EQUIVALENT_SPEEDS`: 240p on 525 lines is
288p on 625), else falls back to the first that does. It emits `profileChanged(name)` only
when the composed name changes. A new system, format or speed needs no code:
it shows under its profile-name spelling. To give it a readable label or a
place in the order, add it to `SYSTEM_LABELS`, `FORMAT_LABELS` or
`SPEED_LABELS` (dict order is display order); a format whose base profile is
not SP goes in `BASE_SPEED_LABELS`. A new 525-line system goes in
`SYSTEMS_525`, which sets its field rate for the MT model.

Format labels are full tape format names and are fixed by a hard project rule
(CLAUDE.md): VHS, S-VHS, Betamax (β), SuperBeta (β), Betacam (β), Video8,
Hi8, U-matic, Video 2000, Philips VCR, EIAJ Type I, 1" Type-B, 1" Type-C,
2" Quad, VHD (Video High Density). `decode_selftest` compares
`FORMAT_LABELS` against `FULL_FORMAT_NAMES` and fails on any difference;
change both only when explicitly asked, and give a new format its full name
in both.

## File-name detection

`decode_detect.detect(path, profiles, current)` returns profile, input format
and frequency. The stem is upper-cased and split on non-alphanumerics;
adjacent tokens that spell a known alias are joined (`S-VHS`, `U-Matic`,
`Hi-8`, `Video 8`, `Type C`, `PAL-M`). β is read as "Beta" first, so `βmax`,
`βcam`, `Super β` and the dropdown spellings (`Betamax (β)`) match. The first token that is a system, the
first that is a format and any speed tokens are matched (`SLP` means EP), and
missing parts come from the current profile. The first speed that forms a
real profile wins, else the base profile. Numeric systems (405, 819) are never
taken from a name, as numbers in names are usually dates or tape numbers.
The extension sets the input format; `NNmsps` / `NN.NMHz` (`28p6msps` too)
sets the frequency.

In the window, detection never replaces a frequency the user typed: it only
fills an empty field or one it filled itself (`_auto_frequency`). The Detect
checkbox's tooltip lists what was set.

## Params JSON

**Use params JSON file** adds `--params-file <JSON>` to the command: a
vhs-decode `--params_file` JSON (`sys_params` / `rf_params` keyed by
vhs-decode names) applied on top of the selected profile, which stays
`--profile`. The mapping lives in `crates/tape-decode-cli/src/profiles/params.rs`
and is documented in the README's Notes section. With a params file:

- the composite probe runs `write-profile --profile X --params-file P --out -`
  and is not cached, since the file can change between runs;
- Auto MT distance takes the field rate from the file's `sys_params.FPS`
  (`decode_runtime.params_field_rate_hz`, 2 × FPS) when it sets one, else from
  the System.

## Layout rules (no shifting)

The form must not move while it is used. The rules that keep it still:

- Combo boxes whose items change size from a fixed character count:
  `setSizeAdjustPolicy(AdjustToMinimumContentsLengthWithIcon)` +
  `setMinimumContentsLength(n)`.
- Labels whose text changes get a fixed width (the profile name label is as
  wide as the longest profile name).
- No status text under the form: the tool's description is the Tool
  dropdown's tooltip, what file-name detection set is in the Detect
  checkbox's tooltip, and the composite (CVBS) explanation is the chroma
  checkbox's tooltip while it is forced off.
- Alternatives share one slot through a `QStackedWidget` with a fixed vertical
  policy instead of hiding and showing rows (blank ⇄ params JSON path,
  blank ⇄ Params JSON… button, and the options of a tape profile and of a
  CVBS profile in `option_stacks`).
- The profile selector has no captions: the three dropdowns (tooltips name
  them) and the resolved profile name share one row; captions beside the
  boxes would push the minimum window width past 1000 px. System and Speed
  are eight characters wide; Format is as wide as its longest full name
  (measured in pixels, not characters) and takes the row's spare width. The
  minimum window width is 948 px.
- Disable rather than hide controls that do not apply (MT controls at 0
  threads, Speed with a single choice).

Check after any form change:

```bash
QT_QPA_PLATFORM=offscreen python3 scripts/dev/check_launcher_layout.py
```

It drives the selections that change labels and choices and fails if any
widget's position or size changes. It also checks the Tool list, the
`cvbs-decode` command built from the form, the profiles that tool offers
(240p and 288p beside Baseband), and that the binary the launcher runs has
the command.

## Text is drawn whole (no clipping)

Qt clips a text to the rectangle its widget or style draws it in. A rectangle
lower than the font cuts the feet of g, j, p, q and y; one narrower than the
text cuts its end.

- Fusion draws the name of a tab that is not in front in a rectangle two
  pixels lower than that of the tab in front. With Segoe UI 9 pt on Windows
  (16 px high, 3 px under the line) that is 14 px: the "g" of "Log" lost its
  last row whenever another tab was in front. `WholeTextStyle`, the
  `QProxyStyle` the launcher sets over Fusion in `_apply_fusion_dark_mode`,
  makes `SE_TabBarTabText` as high as the font, about its own middle.
- No fixed height on a widget that shows text; no fixed width narrower than
  its longest text. A text that may not fit is shortened with an ellipsis by
  the widget itself (the status label), never left to be cut.
- `check_launcher_layout.py` runs under the launcher's own style and fails
  when a tab name, label, button, checkbox or dropdown of any tab (the HiFi
  Decoder tab also with every section open) has a rectangle lower than its
  font or narrower than its text, and when a tab name shows fewer rows of ink
  than the same text drawn free, in front or behind.
- The off-screen platform plugin on Windows has no real fonts. Look at
  pixels there with the `windows` plugin and `WA_DontShowOnScreen`, or on
  Linux, where the off-screen plugin uses the system's fonts.

## Help menu

`HELP_LINKS` lists the entries and the page each opens in the browser
(`QDesktopServices.openUrl`): the Tape Decode wiki and the README of
`decode_update.REPO`, and the tbc-tools wiki. The URL is the entry's
tooltip.

## Tools

`TOOLS` is the Tool dropdown: a `ToolSpec` each, with the subcommand of
`tape-decode` it runs.

- `decode` and `cvbs-decode` build their command from the form
  (`ToolSpec.decodes_video`, `_build_decode_args`). `cvbs-decode` is the
  binary's `decode` for the CVBS profiles alone: the same arguments, and a
  profile of an RF recording refused. Its `ToolSpec.format` is `CVBS_FORMAT`,
  which `ProfileSelector.set_only_format` takes: the selector then offers the
  profiles of that format alone (`profiles()`, the systems that have one),
  the Format dropdown holds the one entry and is disabled, and file-name
  detection, which picks among `profiles()`, sets the system and no other
  format. A binary without CVBS profiles leaves every profile on offer. The
  decode tool offers every format, CVBS among them.
- Four places of the form hold an option of a tape profile and, in its stead
  for a CVBS profile, one of a CVBS capture (`option_stacks`, two pages
  each). `_refresh_tool_state` turns them by the profile, not by the tool.
- `hifi-decode (HiFi-Decode window)` runs no command (next section).
- `list-profiles`, `compare` and `write-profile` run with the Extra
  arguments alone. Every command's output is on the Log tab; the names say
  nothing of it.
- There is no `hifi-decode` from the form: the HiFi Decoder tab decodes the
  FM audio a capture holds with its video, the HiFi-Decode window any
  capture. `_derive_hifi_output` names the tab's audio file: an output base
  that names an audio file (`.flac`, `.wav`) is that file, any other gains
  `_audio.flac`, so the default base, the capture's name without its
  extension, never names the capture itself.
- `decode_runtime.flattened_fm_audio_system` reads the profile's
  `fm_audio_channels.system` from the flattened profile the composite check
  already fetches; Decode HiFi is offered by it.

## HiFi-Decode window

`decode_hifi_gui.py` is laid out like vhs-decode's HiFi-Decode GUI and runs
`tape-decode hifi-decode`. The tool `tape-decode hifi-decode (HiFi-Decode
window)` is a `ToolSpec` whose subcommand, `HIFI_WINDOW_TOOL`, is no
command: `_start_selected_tool` and **File → Open HiFi-Decode window** call
`_open_hifi_window`, which keeps one window (`_hifi_window`) and hands it
the form's capture unless it is decoding.

- `FORMATS` holds each format's profiles, deviations and compander standard.
  They must be `CompanderParams::standard` (`hifi/post.rs`) and
  `FmAudioSystem::deviations` (`request.rs`); the carrier defaults are read
  from the flattened profile. `hifi_arguments` makes the command from a
  `HifiSettings` and passes only what differs from the format's standard.
- `DecodeProcess` runs the decoder with `subprocess.Popen` and reader
  threads rather than `QProcess`, because the window must be able to stop
  reading. Every decode to a file is run with `--monitor`: standard output
  is then the audio as a WAV stream (`WavStream`), whose frames are the
  progress, and standard error the log (`clean_log_line`). Pause stops
  reading the stream, which holds the decoder at its next write. Stop closes
  standard input, on which `--stop-on-stdin-close` finishes the files; a
  decoder still running 20 s later is killed.
- The preview plays through `AudioOutput`, a `QAudioSink`, at 44100 Hz
  (Betamax HiFi 48000 Hz). Every sample the decoder sends goes into a
  `PreviewSpool` and from there to the device as it has room
  (`_feed_output`), so all of the audio is heard. "Preview only" keeps the
  spool in memory and stops taking audio from the decoder once
  `PREVIEW_AHEAD_SECONDS` wait (`_decoder_held`), which holds the decoder
  as Pause does. "Preview with decode" and "Preview real-time" never hold
  it: their spool is a temporary file beside the output file, and playing
  goes on after the decoder has ended (`_decode_speed` is set from then on).
  "Preview with decode" plays at the speed the audio was recorded.
  "Preview real-time" plays as fast as the decoder (`_follow_decoder`): its
  speed, measured from the arrivals of audio over
  `PREVIEW_SPEED_WINDOW_SECONDS`, rounded down to one of `PREVIEW_SPEEDS`
  (1x to 10x). A faster step is taken once the decoder is
  `PREVIEW_SPEED_MARGIN` faster than it and `PREVIEW_SPEED_LEAD_SECONDS` of
  playing at it wait; a slower one as soon as the decoder is slower or less
  than `PREVIEW_SPEED_LOW_SECONDS` of playing waits. `SpeedUp` plays the
  audio faster with its pitch raised as much, each frame the mean of the
  frames it stands for. Playing starts with `PREVIEW_START_SECONDS` of
  audio waiting and, after running dry, with `PREVIEW_REFILL_SECONDS` (of
  playing at the current speed). A preview
  decodes without spectral noise reduction and fine tuning, and "Preview
  only" decodes to `-` in stereo.
- The capture's sample format is not a control: `capture_input_format`
  takes FLAC from the file's first bytes, else the extension's format
  (`decode_detect`), else `u8`.
- `HifiDecodeWindow(embedded=True)` is the same window as a panel: no input
  file row, no transport buttons, no preview (so no Preview Mode), the
  sections in a scroll area whose least height shows the sections it starts
  with whole, no fixed size, and no notice when a decode ends. The window it
  is a panel of runs it: `start_decode`, `on_pause_clicked`,
  `resume_decode`, `on_stop_clicked`, with `busy()` and `paused()` for how it
  stands, and the signals `decodeStarted` (the command), `logLine` (level
  and text of each line of the decoder's log), `statusChanged` and
  `decodeEnded` (whether as asked, and a failure's reason). The launcher's
  HiFi decoder tab is one (below).
- `set_values` sets the controls to a `HifiSettings`, the format and
  standard first since they set the controls after them; `get_values` of one
  window into `set_values` of another copies it.
- `PlotWindow` draws the shelf filters of `hifi/design.rs` with QPainter
  (`low_shelf_db`, `high_shelf_db`).
- Folding a section resizes the window (`resize_window`); its width is the
  width of the layout with every section open, so nothing moves sideways.
- Left out, because `hifi-decode` has nothing they would set: the Hilbert
  demodulator choice, the resampler quality and the expander's low-pass.

`scripts/dev/check_hifi_window.py` checks the standards against the Rust
source, that no control is cut off, and the commands of the controls; with
`--capture FILE` it also decodes through the window (Play, Pause, Stop and
the three previews, with a stand-in for the audio output that keeps what it
is given: a preview must hand it the 16-bit audio of a decode at the preview
rate, sample for sample):

```bash
QT_QPA_PLATFORM=offscreen python3 scripts/dev/check_hifi_window.py --capture VHS_NTSC_hifi_rf_10msps.flac
```

## HiFi decoder tab

Video8, Hi8 and Betamax HiFi record their FM audio in the video's capture.
`_fm_audio_with_video` names it for the selected profile: the profile's
`fm_audio_channels.system` (`video8_afm`, `beta_hifi`), and `beta_hifi` for
every NTSC Betamax and SuperBeta profile, since a tape of those may carry
HiFi whichever video profile decodes it (a SuperBeta capture is detected as
`NTSC_SUPERBETA`, which has no HiFi variant). For those profiles the decode
tool enables **Decode HiFi**, which sits in the video page of the place
beside the detect checkbox.

- The pages are the tabs of `tabs`, a `QTabWidget`: its pane is the one
  frame around a page and joins the tab in front, so the form has no box of
  its own (a tab bar over a separately framed page reads as tabs that belong
  to nothing). The tab names are `FORM_TAB` ("Video Decode"), `HIFI_TAB`
  ("HiFi Decoder") and `LOG_TAB`. The HiFi-Decode panel shows the pane's
  ground: it leaves out `WINDOW_GROUND_STYLE` and its scroll area does not
  fill its own.
- The form is the first tab and the Log the last. `_refresh_hifi_tab`, called from
  `_refresh_tool_state`, puts the HiFi decoder tab between them and takes it
  away; a tab whose decode is running stays until it ends (`transportChanged`
  refreshes the form). The page in view stays in view when its place
  changes, and the form takes over from a HiFi decoder tab that goes.
- The page holds **Decode with the video** and the panel
  (`_create_hifi_page`). `_give_hifi_panel` hands the panel the capture, the
  format and TV standard of the profile, a typed sample rate and the audio
  file of the output base, each when it changes (`_hifi_given`), so a value
  set on the tab afterwards stays. Nothing is handed over during a decode.
- `_start_selected_tool` starts the panel's decode (`start_decode`) before
  the video decode on the Log tab, and neither when the panel did not start.
  A video decode that does not start stops the panel again. With **Decode
  with the video** unticked it starts the panel's decode alone when the HiFi
  decoder tab is in view, and the video decode alone otherwise. The
  launcher's `closeEvent` asks while either runs and ends a running panel
  decode with its file finished.
- The panel has no buttons: the launcher's Start, Pause and Stop run it.
  `_transport_state` takes the Log tab's command and the panel's decode
  together (`RUNNING` while either runs, `PAUSED` while all there is holds),
  `_pause_or_resume` and `_stop` act on both.
- The panel's decode is in the Log: `_on_hifi_started` writes its command,
  `_on_hifi_log_line` each line of its log (warnings and errors coloured) and
  `_on_hifi_ended` how it ended, through `LogPanel.write_line`, which marks
  them `[hifi-decode]` and holds a line back until the command has ended the
  line it is writing, so no line of the video decode is cut in two.
- A failure brings the Log into view (`_show_log`): `_on_hifi_ended` for the
  panel's decode, `_on_log_state` for a command that `LogPanel.failed()`
  (did not start, ended abnormally or with an exit code other than 0).
- **Open in HiFi-Decode window** (`_open_hifi_window_from_tab`) opens the
  HiFi-Decode window on the form's capture and sets it as the panel is
  (`get_values` into `set_values`), unless that window is decoding.

`check_launcher_layout.py` checks the offer, the tab (no buttons of its own,
nothing cut), the window opened from it, the launch, that a failed decode in
the tab and a failed command bring the Log into view, and with
`--capture FILE` (a Video8, Hi8 or Betamax HiFi capture) that Start decodes
the audio in the tab to the file the CLI writes and that Start, Pause and
Stop run the tab's decode alone.

## Log tab, Start / Pause / Stop and the status

Start runs the selected tool's command as a child process of the launcher
and shows what it writes on the Log tab (`decode_log.LogPanel`), the same on
Windows, macOS and Linux. No terminal emulator, `cmd.exe` or AppleScript is
involved, so the launcher's own Start, Pause and Stop are how a command is
run, held and ended.

- `LogPanel.start` runs the command with `QProcess`: standard output and
  standard error merged into one stream, standard input the null device (a
  command that asks a question reads end of file instead of waiting), the
  environment `child_environment` gives with the selected level's exports,
  and `host_dll_search_path` around the start as for every child of a frozen
  Windows bundle. It waits for the start, so a program that is missing
  raises there and Start reports it; the signals are connected before the
  start, since a short command can end inside that wait.
- One command runs at a time: `_refresh_transport` enables Start only while
  neither a command nor the HiFi decoder tab's decode runs (and for the
  HiFi-Decode window tool, which opens a window whatever runs), and Pause
  and Stop only while one of them does. `closeEvent` asks
  before it ends a running one: the command is a child and goes with the
  launcher. `LogPanel.state()` is `IDLE`, `RUNNING` or `PAUSED`;
  `stateChanged` renames the tab **Log (running)** / **Log (paused)** and
  refreshes the buttons and the status.
- **Pause** suspends the process and **Resume** lets it go on
  (`_hold_process`): `SIGSTOP` / `SIGCONT` on Linux and macOS,
  `NtSuspendProcess` / `NtResumeProcess` through `ctypes` on Windows. A
  suspended decode uses no processor time and writes nothing; its memory
  stays allocated. `running_time()` leaves the paused time out. It acts on
  the one process the launcher started, which is the decoder in every
  bundle and whenever a built `tape-decode` is found; run from source on
  Windows without one, the command is `cargo run`, and Pause and Stop then
  act on cargo, not on the decoder cargo started (on Linux and macOS cargo
  becomes the decoder).
- **Stop** kills the process, paused or not. `tape-decode decode` appends to
  its `.tbc` files and rewrites the end of its `.tbc.json` after every
  field, so what a stopped video decode leaves is a whole number of fields
  with metadata that matches (checked: 169 fields in each of the three
  files of a Video8 decode stopped part of the way). What a stopped
  `hifi-decode` leaves of its audio file has not been checked; the HiFi
  decoder tab's decode and the HiFi-Decode window's are stopped by closing
  the decoder's standard input, which finishes the file.
- The status label is the corner widget at the right end of the tab bar
  (`setCornerWidget`) with a fixed width, so its text never moves anything;
  its bottom margin puts the text level with the tabs' text.
  `_refresh_status` writes it from the panel's state, `running_time()` and
  `outcome`, and from `decode_log.DecodeProgress`: the decoder's log lines
  (`lineWritten`: every 500 fields, every ten seconds of audio, the totals
  at the end) and, between them, once a second (`_status_timer`), the
  `numberOfSequentialFields` of the metadata file's last 8 KiB, whose growth
  over the last six seconds of running time is the live FPS. A multithreaded
  decode writes in bursts, so the live rate swings around the true one; the
  final figure is the decoder's own.
- Output is decoded as UTF-8 by an incremental decoder (a character cut by
  the end of a read is finished by the next) and passed through `AnsiText`,
  which turns SGR colour sequences into text formats (the eight colours and
  their bright forms, bold, dim, `38;5;n` up to 15, `38;2;r;g;b`), drops
  every other escape sequence and holds a sequence cut by the end of a read
  for the next. The decoder's log is coloured unless `NO_COLOR` is set in
  the launcher's environment. A bare carriage return makes the next text
  replace the line, as a progress line expects.
- The view is a read-only `QPlainTextEdit` in the system's fixed font that
  keeps the last `MAX_LINES` lines and follows the output while it shows the
  end. Each run adds the command line, the working directory and, when it
  ends, `process finished with exit code N after T`, `stopped` or `ended
  abnormally`; a pause and its end are noted between them. Earlier runs stay
  until **Clear**.

`check_launcher_layout.py` checks the colour sequences, `DecodeProgress`, a
`list-profiles` run through Start, a failing command's exit code, a program
that is not there, output arriving in pieces on both streams, Pause (nothing
written, time standing still), Resume, the question on closing, Stop of a
paused command, and the buttons, tab name and status label at each step.
The self-test runs `list-profiles` on a `LogPanel`, which proves the child
process and its pipes inside each bundle.

## Screenshots

The README screenshots in `docs/images/` are rendered, not captured:

```bash
python3 scripts/dev/render_launcher_screenshots.py --version 4.3.0
```

It renders off-screen in the launcher's own dark theme (needs a built
`tape-decode` for the profile list), and paints the open Format dropdown and
Update menu onto the window image; the fourth image is the form with the
`cvbs-decode` tool selected, the fifth the HiFi-Decode window, the sixth the
HiFi decoder tab of a Hi8 capture, the seventh the Log tab after a
`list-profiles` run. Re-run it after a visible form change and attach the
images to the release.

## Build selection (x86-64 levels)

x86-64 bundles carry one `tape-decode` per psABI level (`target-x86-64-vN`).
Auto picks one from the CPU's real level:

1. `decode_runtime.host_microarch_level` runs `tape-decode cpu-level`, asking
   the v1 build first (then unlevelled builds, then higher levels in rising
   order), since a build above the CPU's level can fault before it answers.
   `cpu-level` uses the standard library's runtime detection: CPUID for the
   level's full feature list, and XGETBV for the OS saving AVX / AVX-512
   state. The answer is cached for the session.
2. Auto tries the builds from that level down, each checked once with
   `list-profiles`. Builds above the CPU's level are never run.
3. If no build answers `cpu-level` (one predating it), Auto falls back to
   trying every level from the top with the `list-profiles` check.

The launcher names the level in the Auto entry ("Auto (x86-64-v3 on this
CPU)") and greys out higher levels; an explicit level, or
`TAPE_DECODE_MICROARCH`, still forces a build.

The builds must use `-C target-cpu=x86-64[-vN]` on nightly, as upstream's CI
does. Measured on an i9-7980XE (`PAL_HI8`, single thread, 60 s): a v3 build
with only `-C target-feature=+avx,+avx2` wrote 138 MB, against 377 MB with
`-C target-cpu=x86-64-v3` on stable and 412-416 MB on nightly. Without FMA in
the feature set every `mul_add` becomes a call into compiler_builtins'
software `fma`; stable compiles out the `nightly_portable_simd` kernels.
`[profile.release] codegen-units = 1` keeps the hot kernels' code generation
from shifting with unrelated edits (one edit that only touched filter design
measured 7-11 % slower under the default 16 units, and 2 % faster under one).

## Thread count

The Threads box starts at the physical core count
(`decode_runtime.physical_core_count`): distinct package/core pairs in the
process's affinity set from `/sys` on Linux, `RelationProcessorCore` records
from `GetLogicalProcessorInformationEx` on Windows, `hw.physicalcpu` on macOS,
else the logical CPU count. Hyper-threaded siblings share a core's SIMD units,
so threads past one per core add contention, not throughput. On the 18-core /
36-thread i9-7980XE (`PAL_HI8`, 40 MHz FLAC, distance 40, 75 s from 30 s in):

| threads | luma written in 75 s | time to 1000 fields |
|---|---|---|
| 18 (physical cores) | 1080 MB | 44.3 s |
| 29 (old default: 80 % of logical CPUs) | 1022 MB | 45.1 s |
| 36 (logical CPUs) | 1025 MB | 46.7 s |

## Auto `--mt-distance-size`

`tape-decode` multithreads by starting a decoder every `distance` fields and
stitching each onto the next once `--mt-overlap-count` fields agree. The
shared input buffer spans the live workers, so it holds about
threads × distance fields of f32 RF; memory is the binding limit. Each
segment also costs about six fields of redundant decode (warm-up, overlap
matches, hand-off margin), so short distances waste work, and with fewer
segments than threads cores sit idle.

Measured peak RSS (`PAL_HI8`, 40 MHz FLAC, 800k samples/field, 36-thread
host, `--luma-out /dev/null`):

| threads | distance | 45 s peak | model estimate |
|---|---|---|---|
| 8 | 20 | 1437 MB | 1542 MB |
| 8 | 80 | 2244 MB | 2567 MB |
| 16 | 40 | 2629 MB | 2967 MB |
| 16 | 80 | 3715 MB (4241 MB over 180 s) | 4334 MB |

Model (`decode_runtime.mt_peak_bytes`):
`0.8 GB + 50 MB × threads + 2.8 B × samples_per_field × threads × distance`,
with `samples_per_field = rate / field_rate` (59.94 for NTSC, PAL-M and
N-Linha, else 50; twice the params file's `FPS` when it sets one). The estimate sits at or above every measured peak.

`auto_mt_distance_size` takes the largest distance up to 120 that keeps the
estimate within half of available memory and leaves each thread at least two
segments of the input when its length is known, rounded down to a multiple
of 10 and never below 10. Available memory: `MemAvailable` on Linux,
`GlobalMemoryStatusEx` on Windows, half of `hw.memsize` on macOS. Input
length: FLAC STREAMINFO total samples, or file size / sample width for raw
formats. Capture tools that stream FLAC can leave a stale count in the
header (an 11.7 GB capture claiming 51 s); a count smaller than the file size
can hold is ignored.

To re-measure after decoder changes, sample `VmRSS` of a running decode:

```bash
tape-decode decode --profile PAL_HI8 --input-format flac --luma-out /dev/null \
  --overwrite --mt-threads 16 --mt-distance-size 80 capture.flac &
pid=$!; peak=0
for _ in $(seq 720); do
  r=$(awk '/VmRSS/{print $2}' /proc/$pid/status 2>/dev/null) || break
  [ "${r:-0}" -gt "$peak" ] && peak=$r; sleep 0.25
done; kill $pid; echo "peak $((peak / 1024)) MB"
```

Run it for minutes, not seconds: the peak keeps growing until the worker
cohort is spread across the input.

## RF sample rate and metadata

FLAC cannot store RF rates, so captures record kHz as Hz (40 MHz is stored as
40000). `tape-decode` reads STREAMINFO (`flac::probe_rf_rate_mhz`) when
`--frequency` is absent and warns when an explicit `--frequency` disagrees.
The rate goes into the sidecar as `videoParameters.rfSourceSampleRate` in Hz,
which tbc-tools' audio alignment (`detectRfSourceSampleRateFromJson`) reads in
place of the decoded `.tbc` rate. The launcher leaves Frequency blank by
default so the header rate is used.

## Updates, versioning and packaging

- CI writes `VERSION = "<version>"` into `decode_version.py` in the "Resolve
  build version" step of every workflow. `decode_update.is_newer` compares
  numeric dotted versions, so `dev` and `dev-<sha>` builds never prompt.
- The update check queries
  `api.github.com/repos/harrypm/tape-decode-rust-gui/releases/latest` off the
  UI thread and offers to open the release page; it never downloads or
  installs. It runs at startup unless **Update → Check at startup** is off
  (`QSettings` key `update/check_on_startup`) or
  `DECODE_RUST_GUI_NO_UPDATE_CHECK` is set.
- Every bundle is a PyInstaller folder bundle (`--onedir`: the executable
  with `_internal` beside it; on macOS the `.app`), so the launcher starts
  from its files as they lie. A single-file bundle unpacked itself into the
  temporary folder on every start: 259 MB in 3,612 files on Windows, 3.6 s
  to the window against 0.45 s for the folder. The build scripts name no Qt
  package to collect whole: PyInstaller's PyQt6 hooks take what the imported
  modules (QtCore, QtGui, QtWidgets, QtMultimedia) and their plugins need,
  149 MB in 242 files on Windows.
- The Windows EXE is a console program, so `list-profiles` and
  `--selftest` write to the terminal they are run in; started from Explorer
  or a shortcut its own console window is hidden by the bootloader
  (`--hide-console hide-early`).
- The Windows portable ZIP holds one folder named like the ZIP; the AppImage
  holds the folder in `usr/lib/decode-rust-gui` with a `usr/bin` link.
- `.deb`: `scripts/release/build-deb.sh` installs the launcher folder to
  `/usr/lib/decode-rust-gui/` with a `/usr/bin` link, the desktop file and the
  icon. Debian versions must start with a digit; non-numeric versions become
  `0~<version>`.
- Windows installer: `resources/windows/decode-rust-gui.iss` (Inno Setup 6)
  installs the launcher folder (and removes an installed `_internal` first,
  so no file of an older version stays), per-user by default, Start Menu shortcut, optional desktop shortcut, x64 or
  arm64 by `/DArch`. CI installs Inno Setup via Chocolatey when `iscc` is not
  on the runner.
- The release job uploads `*.zip`, `*.dmg`, `*.tar.xz`, `*.deb` and
  `*_setup.exe` from the build artifacts.
