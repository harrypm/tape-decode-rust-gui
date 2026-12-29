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

Last it checks the Log tab: a launched command runs with its output there,
colour sequences taken out and a returned line replaced, one command at a
time, and Stop ends it.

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
preview = window._preview_command(window._selected_tool())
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
    and [window.tab_bar.tabText(index) for index in range(window.tab_bar.count())] == ["Video decode", "Log"]
    and window.pages.count() == 2
)
print("OK: Decode HiFi offered for Hi8, not for VHS" if offered else f"FAIL: Decode HiFi offered wrongly ({selector.profile()})")

# The HiFi decoder tab goes between the form and the Log, whose page stays in view.
window.tab_bar.setCurrentIndex(1)
window.decode_hifi_check.setChecked(True)
pump(0.5)
panel = window._hifi_panel
log_kept = window.pages.currentWidget() is window.log_panel and window.tab_bar.currentIndex() == 2
window.tab_bar.setCurrentIndex(0)
tab_ok = (
    panel is not None
    and log_kept
    and window.pages.currentIndex() == 0
    and [window.tab_bar.tabText(index) for index in range(window.tab_bar.count())]
    == ["Video decode", "HiFi decoder", "Log"]
    and window.pages.count() == 3
    and window.pages.indexOf(window.log_panel) == 2
    and window.hifi_with_video_check.isChecked()
    and panel.file_input_textbox.text() == "/x/NTSC_Hi8_Tape_03_40msps.flac"
    and not panel.file_input_textbox.isVisible()
    and panel.format_combo.currentText() == decode_hifi_gui.FORMAT_8MM
    and panel.standard_combo.currentText() == "NTSC"
    and panel.file_output_textbox.text() == str(Path("/x/NTSC_Hi8_Tape_03_40msps_audio.flac"))
    and "HiFi decoder tab" in window._preview_command(window._selected_tool())
)
print("OK: HiFi decoder tab on the form's capture" if tab_ok else "FAIL: HiFi decoder tab")

# Launch starts the tab's decode with the video decode, or neither.
launched: list = []
started: list = []
start_command = window.log_panel.start
window.log_panel.start = lambda command, *rest: launched.append(command)
start_decode = panel.start_decode if panel is not None else None
answer = [True]
if panel is not None:
    panel.start_decode = lambda confirm_overwrite=True: started.append(confirm_overwrite) or answer[0]
window._launch_selected_tool()
together = (len(launched), started) == (1, [True]) and window.pages.currentWidget() is window.log_panel
window.overwrite_check.setChecked(True)
answer[0] = False
window._launch_selected_tool()
neither = (len(launched), started) == (1, [True, False]) and window.pages.currentIndex() == 1
window.hifi_with_video_check.setChecked(False)
window._launch_selected_tool()
alone = (len(launched), started) == (2, [True, False]) and "HiFi decoder tab" not in window._preview_command(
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
    and window.tab_bar.count() == 3
    and panel.format_combo.currentText() == decode_hifi_gui.FORMAT_BETAMAX
    and panel.standard_combo.currentText() == "NTSC"
)
# The tab goes while it is in view: the form takes its place.
window.tab_bar.setCurrentIndex(1)
window.input_edit.setText("/x/PAL_Betamax_Tape_02_40msps.flac")
pump(2.0)
follows = (
    follows
    and selector.profile() == "PAL_BETAMAX"
    and not window.decode_hifi_check.isEnabled()
    and window.tab_bar.count() == 2
    and window.pages.count() == 2
    and window.tab_bar.currentIndex() == 0
    and window.pages.currentIndex() == 0
    and window.pages.indexOf(window.log_panel) == 1
)
window.input_edit.setText("/x/VHS_NTSC_SP_Tape_03_40msps.flac")
pump(2.0)
follows = follows and window.tab_bar.count() == 2 and window.pages.count() == 2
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
window.log_panel.start = start_command

# The Log tab. Colour sequences come out of the text, whole or cut in two.
import decode_log  # noqa: E402

ansi = decode_log.AnsiText()
runs = ansi.feed("\x1b[2m12:00\x1b[0m \x1b[32m INFO\x1b[0m plain \x1b[1;3") + ansi.feed(
    "1mbad\x1b[0m\x1b]0;title\x07 end\x1b[K"
)
ansi_ok = (
    "".join(text for text, _style in runs) == "12:00  INFO plain bad end"
    and runs[0][1] == decode_log.Style(dim=True)
    and runs[2][1].color == decode_log.ANSI_COLORS[2]
    and runs[4][1] == decode_log.Style(color=decode_log.ANSI_COLORS[1], bold=True)
    and runs[-1][1] == decode_log.PLAIN
)
print("OK: colour sequences taken out of the log" if ansi_ok else f"FAIL: colour sequences ({runs})")

# Message boxes cannot be answered here: they are recorded instead.
boxes: list = []
answers = {"question": decode_launcher.QMessageBox.StandardButton.No}
for kind in ("warning", "critical", "question"):
    setattr(
        decode_launcher.QMessageBox,
        kind,
        staticmethod(lambda _parent, title, *rest, _kind=kind: boxes.append((_kind, title)) or answers.get(_kind)),
    )
log = window.log_panel


def wait_for_log(seconds: float) -> None:
    end = time.monotonic() + seconds
    while log.busy() and time.monotonic() < end:
        pump(0.05)


# Launch runs the selected tool with its output on the Log tab.
pick_tool("list-profiles")
window.extra_args_edit.setText("")
pump(0.3)
window.tab_bar.setCurrentIndex(0)
window._launch_selected_tool()
wait_for_log(60.0)
listed = log.text()
run_ok = (
    not boxes
    and not log.busy()
    and window.pages.currentWidget() is log
    and listed.startswith("$ ")
    and "list-profiles" in listed.splitlines()[0]
    and "\nPAL_VHS\n" in listed
    and "[decode-launcher] process finished with exit code 0" in listed
    and "\x1b" not in listed
    and "exit code 0" in log.status_label.text()
    and not log.stop_button.isEnabled()
    and window.tab_bar.tabText(1) == "Log"
)
print(
    "OK: Launch runs list-profiles on the Log tab"
    if run_ok
    else f"FAIL: list-profiles on the Log tab ({boxes}, {listed[-300:]!r})"
)

# A command that fails says so; the text of the run before it stays.
window.extra_args_edit.setText("--no-such-option")
pump(0.3)
window._launch_selected_tool()
wait_for_log(60.0)
failed_ok = (
    not boxes
    and "\nPAL_VHS\n" in log.text()
    and "--no-such-option" in log.text()
    and "process finished with exit code 2" in log.text()
    and "\x1b" not in log.text()
)
print(
    "OK: a failing command reports its exit code"
    if failed_ok
    else f"FAIL: failing command ({boxes}, {log.text()[-300:]!r})"
)
window.extra_args_edit.setText("")

# A program that is not there does not start, and says so.
log.clear_button.click()
try:
    log.start(
        [str(Path(tempfile.gettempdir(), "no-such-program-here"))], Path.cwd(), dict(os.environ), "no-such-program-here"
    )
    missing_ok = False
except RuntimeError:
    missing_ok = not log.busy() and "did not start" in log.text() and "did not start" in log.status_label.text()
print("OK: a program that is not there does not start" if missing_ok else f"FAIL: missing program ({log.text()!r})")

# Standard output and error are shown as they are written: a returned line is
# replaced and colours are taken out. Stop ends the command.
log.clear_button.click()
writer = r"""
import sys, time
out, err = sys.stdout.buffer, sys.stderr.buffer
out.write(b'first\rsecond\n')
out.write(b'\x1b[31mred\x1b[0m caf\xc3\xa9\r\n')
out.flush(); time.sleep(0.3)
err.write(b'on standard error\n'); err.flush(); time.sleep(0.3)
out.write(b'10 %\r'); out.flush(); time.sleep(0.3)
out.write(b'20 %\r'); out.flush(); time.sleep(0.3)
out.write(b'waiting'); out.flush(); time.sleep(120)
"""
log.start([sys.executable, "-c", writer], Path.cwd(), dict(os.environ), "writer")
end = time.monotonic() + 30.0
while "waiting" not in log.text() and time.monotonic() < end:
    pump(0.05)
shown = log.text()
running_ok = (
    log.busy()
    and shown.splitlines()[2:] == ["second", "red caf\u00e9", "on standard error", "waiting"]
    and log.stop_button.isEnabled()
    and window.tab_bar.tabText(1) == "Log (running)"
    and log.status_label.text().startswith("Running ")
)
print("OK: output shown as it is written" if running_ok else f"FAIL: output as written ({shown!r})")

# One command at a time: another launch is refused, and closing asks first.
window.tab_bar.setCurrentIndex(0)
window._launch_selected_tool()
refused_ok = boxes == [("warning", "Command still running")] and window.pages.currentWidget() is log and log.busy()
window.close()
pump(0.2)
refused_ok = (
    refused_ok
    and boxes[1:] == [("question", "Command still running")]
    and window.isVisible()
    and log.busy()
)
print("OK: one command at a time" if refused_ok else f"FAIL: one command at a time ({boxes})")

log.stop_button.click()
wait_for_log(30.0)
stopped_ok = (
    not log.busy()
    and "[decode-launcher] process stopped after" in log.text()
    and "stopped after" in log.status_label.text()
    and window.tab_bar.tabText(1) == "Log"
    and not log.stop_button.isEnabled()
)
print("OK: Stop ends the command" if stopped_ok else f"FAIL: Stop ({log.text()[-200:]!r})")
log_ok = ansi_ok and run_ok and failed_ok and missing_ok and running_ok and refused_ok and stopped_ok

window.close()
sys.exit(
    0
    if moved_total == 0 and command_ok and beta_ok and tool_ok and window_ok
    and offered and tab_ok and launch_ok and follows and decode_ok and log_ok
    else 1
)
