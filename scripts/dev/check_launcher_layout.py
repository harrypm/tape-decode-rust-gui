#!/usr/bin/env python3
"""Check that the Decode Launcher form does not move while it is used.

Opens the launcher off-screen, records the on-window geometry of every
visible widget, drives the selections that change labels and choices (profile
parts, a composite profile, file-name detection, thread count, the profile
params JSON path, the hifi-decode tool and its options) and reports any widget
whose position or size changed. Also checks the command the hifi-decode tool
builds from the form, and what it refuses for Betamax HiFi. Exits 1 if
anything moved or a command is wrong.

It then checks Decode HiFi: offered for the formats that record their FM
audio with the video, it adds the HiFi decoder tab on the form's capture, and
Launch starts that tab's decode with the video decode unless the tab says
otherwise. With `--capture`, a Video8, Hi8 or Betamax HiFi RF capture named
for its format, Launch decodes its audio in the tab to the file
`tape-decode hifi-decode` writes.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen python3 scripts/dev/check_launcher_layout.py [--capture FILE]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
# A Windows console in a legacy code page cannot print every status line.
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(errors="backslashreplace")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DECODE_RUST_GUI_NO_UPDATE_CHECK", "1")
parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--capture", type=Path, help="Video8, Hi8 or Betamax HiFi RF capture to decode in the tab")
args = parser.parse_args()
sys.argv = sys.argv[:1]

import decode_launcher  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication(sys.argv)
window = decode_launcher.DecodeLauncherWindow()
window.show()


def pump(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)


def snapshot() -> dict[int, tuple[str, int, int, int, int]]:
    shapes = {0: ("window", 0, 0, window.width(), window.height())}
    for child in window.findChildren(QWidget):
        if child.isVisible():
            origin = child.mapTo(window, child.rect().topLeft())
            shapes[id(child)] = (
                type(child).__name__,
                origin.x(),
                origin.y(),
                child.width(),
                child.height(),
            )
    return shapes


pump(1.5)
baseline = snapshot()
selector = window.profile_selector


def pick(combo, text: str) -> None:
    combo.setCurrentIndex(combo.findText(text))


def pick_tool(subcommand: str) -> None:
    window.tool_combo.setCurrentIndex(
        [tool.subcommand for tool in decode_launcher.TOOLS].index(subcommand)
    )


steps = [
    ("format U-matic", lambda: pick(selector.format_combo, "U-matic")),
    ("system 405-line", lambda: pick(selector.system_combo, "405-line")),
    (
        "PAL Quadruplex (composite)",
        lambda: (pick(selector.system_combo, "PAL"), pick(selector.format_combo, '2" Quad')),
    ),
    (
        "PAL Composite Video (baseband)",
        lambda: pick(selector.format_combo, "Composite Video (CVBS)"),
    ),
    ("CVBS clamp + AGC ticked", lambda: window.clamp_agc_check.setChecked(True)),
    (
        "file-name detection",
        lambda: (
            pick(selector.format_combo, "VHS"),
            window.input_edit.setText("/x/Video_RF_VHS_SP_NTSC_20msps_12_bit.u8"),
        ),
    ),
    ("4 threads", lambda: window.threads_spin.setValue(4)),
    ("params JSON ticked", lambda: window.use_params_file_check.setChecked(True)),
    ("params JSON unticked", lambda: window.use_params_file_check.setChecked(False)),
    ("HiFi-Decode window tool", lambda: pick_tool(decode_launcher.HIFI_WINDOW_TOOL)),
    ("hifi-decode tool", lambda: pick_tool("hifi-decode")),
    (
        "HiFi options",
        lambda: (
            pick(window.hifi_mode_combo, "Dual Mono (L) (R)"),
            pick(window.hifi_rate_combo, "96000"),
            pick(window.hifi_format_combo, "WAV 16-bit"),
            pick(window.hifi_dropout_combo, "Mute"),
            window.hifi_spectral_nr_spin.setValue(0.5),
            window.hifi_gain_spin.setValue(2.0),
            window.hifi_normalize_check.setChecked(True),
            window.hifi_bias_guess_check.setChecked(True),
            window.hifi_auto_fine_tune_check.setChecked(True),
            window.hifi_head_switch_check.setChecked(False),
            window.hifi_expander_check.setChecked(False),
            window.hifi_deemphasis_check.setChecked(False),
        ),
    ),
]

moved_total = 0
for label, action in steps:
    action()
    pump(2.0)  # covers the debounced composite-profile check
    current = snapshot()
    moved = [
        (baseline[key], shape)
        for key, shape in current.items()
        if key in baseline and baseline[key] != shape
    ]
    moved_total += len(moved)
    print(f"{label}: {len(moved)} moved")
    for before, after in moved[:8]:
        print(f"    {before[0]} {before[1:]} -> {after[1:]}")

print("OK: nothing moved" if moved_total == 0 else f"FAIL: {moved_total} widget moves")

# The form as the steps left it, as a hifi-decode command.
expected = [
    "hifi-decode",
    "--profile", "NTSC_VHS",
    "--frequency", "20",
    "--input-format", "u8",
    "--threads", "4",
    "--audio-mode", "dual-mono",
    "--audio-rate", "96000",
    "--dropout-compensation", "mute",
    "--spectral-nr", "0.50",
    "--gain", "2.00",
    "--normalize",
    "--bias-guess",
    "--auto-fine-tune",
    "--no-head-switch-interpolation",
    "--no-expander",
    "--no-deemphasis",
    "/x/Video_RF_VHS_SP_NTSC_20msps_12_bit.u8",
    str(Path("/x/Video_RF_VHS_SP_NTSC_20msps_12_bit_audio.wav")),
]
built = window._build_hifi_args(strict=True)
command_ok = built == expected
print("OK: hifi-decode command" if command_ok else f"FAIL: hifi-decode command is {built}")


def refused() -> bool:
    try:
        window._build_hifi_args(strict=True)
    except RuntimeError:
        return True
    return False


# Betamax HiFi is refused at another audio rate and with the carriers measured
# or fine tuned, and built once those are left alone.
window.input_edit.setText("/x/NTSC_Betamax_HiFi_Tape_01_40msps.flac")
pump(2.0)
beta_ok = selector.profile() == "NTSC_BETAMAX_HIFI" and refused()
pick(window.hifi_rate_combo, "48000")
beta_ok = beta_ok and refused()
window.hifi_bias_guess_check.setChecked(False)
window.hifi_auto_fine_tune_check.setChecked(False)
built = [] if refused() else window._build_hifi_args(strict=True)
beta_ok = beta_ok and built[:3] == ["hifi-decode", "--profile", "NTSC_BETAMAX_HIFI"] and "--audio-rate" not in built
print("OK: Betamax HiFi command" if beta_ok else f"FAIL: Betamax HiFi command is {built}")

pick_tool("decode")
pump(0.5)
shown = [widget.isVisible() for widget in (window.hifi_mode_combo, window.hifi_normalize_check)]
tool_ok = not any(shown)
print("OK: HiFi options hidden for decode" if tool_ok else "FAIL: HiFi options shown for decode")

# The HiFi-Decode window tool opens one window, with the form's capture.
pick_tool(decode_launcher.HIFI_WINDOW_TOOL)
pump(0.5)
preview = window._terminal_preview_command(window._selected_tool())
window._launch_selected_tool()
pump(0.5)
opened = window._hifi_window
window._launch_selected_tool()
pump(0.2)
window_ok = (
    "HiFi-Decode window" in preview
    and window.input_edit.isEnabled()
    and opened is not None
    and window._hifi_window is opened
    and opened.isVisible()
    and opened.file_input_textbox.text() == window.input_edit.text()
)
print("OK: HiFi-Decode window tool" if window_ok else f"FAIL: HiFi-Decode window tool ({preview})")
if opened is not None:
    opened.close()

# Decode HiFi: for the formats whose FM audio is in the video's capture.
import decode_hifi_gui  # noqa: E402

pick_tool("decode")
pick(window.hifi_format_combo, "FLAC 24-bit")
window.input_edit.setText("/x/VHS_NTSC_SP_Tape_03_40msps.flac")
pump(2.0)
offered = not window.decode_hifi_check.isEnabled()
window.input_edit.setText("/x/NTSC_Hi8_Tape_03_40msps.flac")
pump(2.0)
offered = (
    offered
    and selector.profile() == "NTSC_HI8"
    and window.decode_hifi_check.isEnabled()
    and window.tab_bar.count() == 1
    and not window.tab_bar.isVisible()
)
print("OK: Decode HiFi offered for Hi8, not for VHS" if offered else f"FAIL: Decode HiFi offered wrongly ({selector.profile()})")

window.decode_hifi_check.setChecked(True)
pump(0.5)
panel = window._hifi_panel
tab_ok = (
    panel is not None
    and window.tab_bar.count() == 2
    and window.tab_bar.isVisible()
    and window.tab_bar.tabText(1) == "HiFi decoder"
    and window.pages.count() == 2
    and window.hifi_with_video_check.isChecked()
    and panel.file_input_textbox.text() == "/x/NTSC_Hi8_Tape_03_40msps.flac"
    and not panel.file_input_textbox.isVisible()
    and panel.format_combo.currentText() == decode_hifi_gui.FORMAT_8MM
    and panel.standard_combo.currentText() == "NTSC"
    and panel.file_output_textbox.text() == str(Path("/x/NTSC_Hi8_Tape_03_40msps_audio.flac"))
    and "HiFi decoder tab" in window._terminal_preview_command(window._selected_tool())
)
print("OK: HiFi decoder tab on the form's capture" if tab_ok else "FAIL: HiFi decoder tab")

# Launch starts the tab's decode with the video decode, or neither.
launched: list = []
started: list = []
open_terminal = decode_launcher._open_terminal
decode_launcher._open_terminal = lambda command, *rest, **more: launched.append(command)
start_decode = panel.start_decode if panel is not None else None
answer = [True]
if panel is not None:
    panel.start_decode = lambda confirm_overwrite=True: started.append(confirm_overwrite) or answer[0]
window._launch_selected_tool()
together = (len(launched), started) == (1, [True])
window.overwrite_check.setChecked(True)
answer[0] = False
window._launch_selected_tool()
neither = (len(launched), started) == (1, [True, False]) and window.pages.currentIndex() == 1
window.hifi_with_video_check.setChecked(False)
window._launch_selected_tool()
alone = (len(launched), started) == (2, [True, False]) and "HiFi decoder tab" not in window._terminal_preview_command(
    window._selected_tool()
)
launch_ok = together and neither and alone
print("OK: Launch starts the HiFi decode with the video" if launch_ok else f"FAIL: launch with HiFi ({together} {neither} {alone})")
window.hifi_with_video_check.setChecked(True)
window.overwrite_check.setChecked(False)
if panel is not None:
    panel.start_decode = start_decode

# The tab follows the form: Betamax HiFi, a typed rate, and gone for VHS.
window.input_edit.setText("/x/NTSC_Betamax_HiFi_Tape_01_28p6msps.flac")
pump(2.0)
follows = (
    panel is not None
    and panel.file_input_textbox.text() == "/x/NTSC_Betamax_HiFi_Tape_01_28p6msps.flac"
    and panel.format_combo.currentText() == decode_hifi_gui.FORMAT_BETAMAX
    and abs(panel.get_values().input_rate_mhz - 28.6) < 1e-6
)
# A SuperBeta tape's video profile has no HiFi variant: its tab decodes as Betamax HiFi.
window.input_edit.setText("/x/NTSC_SuperBeta_HiFi_Tape_02_40msps.flac")
pump(2.0)
follows = (
    follows
    and selector.profile() == "NTSC_SUPERBETA"
    and window.tab_bar.count() == 2
    and panel.format_combo.currentText() == decode_hifi_gui.FORMAT_BETAMAX
    and panel.standard_combo.currentText() == "NTSC"
)
window.input_edit.setText("/x/PAL_Betamax_Tape_02_40msps.flac")
pump(2.0)
follows = follows and selector.profile() == "PAL_BETAMAX" and not window.decode_hifi_check.isEnabled()
window.input_edit.setText("/x/VHS_NTSC_SP_Tape_03_40msps.flac")
pump(2.0)
follows = follows and window.tab_bar.count() == 1 and window.pages.count() == 1 and not window.tab_bar.isVisible()
print("OK: the tab follows the form" if follows else "FAIL: the tab does not follow the form")

decode_ok = True
if args.capture is not None and panel is not None:
    # Launch on a real capture: the tab writes the file tape-decode writes.
    capture = str(args.capture.resolve())
    with tempfile.TemporaryDirectory(prefix="launcher_check_") as folder:
        window.input_edit.setText(capture)
        window.output_edit.setText(str(Path(folder, "tab")))
        pump(2.0)
        launched.clear()
        window._launch_selected_tool()
        end = time.monotonic() + 600.0
        notices: list = []
        panel.generic_message_box = lambda title, message, *rest, **more: notices.append(title)
        while panel.busy() and time.monotonic() < end:
            pump(0.1)
        chosen = panel.get_values()
        profile = decode_hifi_gui.FORMATS[chosen.format].profiles[chosen.standard]
        reference = Path(folder, "reference.flac")
        subprocess.run(
            decode_launcher.build_tape_decode_command(
                ["hifi-decode", "--profile", profile, "--input-format", chosen.input_format,
                 "--frequency", f"{chosen.input_rate_mhz:.9g}", capture, str(reference)]
            ),
            check=True,
            capture_output=True,
            env=decode_launcher.child_environment(),
        )
        written = Path(folder, "tab_audio.flac")
        decode_ok = (
            len(launched) == 1
            and notices == ["Decode Finished"]
            and written.is_file()
            and written.read_bytes() == reference.read_bytes()
        )
        print(
            f"OK: Launch decodes the capture's audio in the tab ({profile}, {written.stat().st_size} bytes)"
            if decode_ok
            else f"FAIL: decode in the tab ({profile}, {notices}, {panel.status_label.text()})"
        )
decode_launcher._open_terminal = open_terminal
window.close()
sys.exit(
    0
    if moved_total == 0 and command_ok and beta_ok and tool_ok and window_ok
    and offered and tab_ok and launch_ok and follows and decode_ok
    else 1
)
