#!/usr/bin/env python3
"""Check the HiFi-Decode window.

Opens the window off-screen and checks that
- its format standards are the decoder's (`CompanderParams::standard` and
  `FmAudioSystem::deviations` in the Rust source);
- no control is cut off, in any format, with the sections folded and open;
- the commands it builds from its controls are the expected ones.

With `--capture`, a FLAC RF capture of at least 20 s whose name states its
format and TV standard, it also decodes through the window with a built
tape-decode:
- Play writes the file `tape-decode hifi-decode` writes;
- Pause holds the decoder and what it resumed to is the same file;
- Stop leaves a finished file holding the start of the audio;
- Preview only plays audio at the preview rate and writes no file.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen python3 scripts/dev/check_hifi_window.py [--capture FILE]
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# A Windows console in a legacy code page cannot print every format name.
for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(errors="backslashreplace")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--capture", type=Path, help="FLAC RF capture to decode through the window")
args = parser.parse_args()
sys.argv = sys.argv[:1]

import decode_hifi_gui as gui  # noqa: E402
from decode_runtime import build_tape_decode_command, child_environment  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLineEdit, QWidget  # noqa: E402

app = QApplication(sys.argv)
failures: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    print(f"{'OK' if ok else 'FAIL'}: {label}{'' if ok or not detail else ' - ' + detail}")
    if not ok:
        failures.append(label)


def pump(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


# ---------------------------------------------------------------- standards

post = (ROOT / "crates/tape-decode/src/hifi/post.rs").read_text(encoding="utf-8")
request = (ROOT / "crates/tape-decode/src/request.rs").read_text(encoding="utf-8")
FIELDS = {
    "gain_db": "expander_gain",
    "ratio": "expander_ratio",
    "attack_tau": "expander_attack_tau",
    "hold_tau": "expander_hold_tau",
    "release_tau": "expander_release_tau",
    "weighting_low_tau": "expander_weighting_low_tau",
    "weighting_high_tau": "expander_weighting_high_tau",
    "deemphasis_low_tau": "deemphasis_low_tau",
    "deemphasis_high_tau": "deemphasis_high_tau",
    "nr_deemphasis_low_tau": "nr_deemphasis_low_tau",
    "nr_deemphasis_high_tau": "nr_deemphasis_high_tau",
}
standard_ok = True
for system, name in (("VhsHifi", gui.FORMAT_VHS), ("Video8Afm", gui.FORMAT_8MM)):
    block = re.search(rf"FmAudioSystem::{system} => CompanderParams \{{(.*?)\}}", post, re.S)
    values = dict(re.findall(r"(\w+): ([-0-9.e]+),", block.group(1))) if block else {}
    for rust_name, python_name in FIELDS.items():
        if float(values.get(rust_name, "nan")) != getattr(gui.FORMATS[name], python_name):
            standard_ok = False
            print(f"    {name} {python_name}: decoder {values.get(rust_name)}, window {getattr(gui.FORMATS[name], python_name)}")
standard_ok = standard_ok and "FmAudioSystem::BetaHifi => Self::standard(FmAudioSystem::VhsHifi)" in post
deviations = re.search(r"pub fn deviations.*?\{(.*?)\n    \}", request, re.S)
for systems, low, high in re.findall(r"((?:FmAudioSystem::\w+(?: \| )?)+) => \[([0-9e.]+), ([0-9e.]+)\]", deviations.group(1)):
    for system, name in (("VhsHifi", gui.FORMAT_VHS), ("Video8Afm", gui.FORMAT_8MM), ("BetaHifi", gui.FORMAT_BETAMAX)):
        if system in systems and (float(low), float(high)) != tuple(map(float, gui.FORMATS[name].deviations_hz)):
            standard_ok = False
            print(f"    {name} deviations: decoder {low}, {high}, window {gui.FORMATS[name].deviations_hz}")
check(standard_ok, "format standards are the decoder's")

# ------------------------------------------------------------------- layout

window = gui.HifiDecodeWindow()
messages: list[tuple[str, str]] = []
window.generic_message_box = lambda title, message, *rest, **more: messages.append((title, message))
window._confirm_overwrite = lambda targets: True
window.show()
pump(0.3)
folded_height = window.height()


def cut_off() -> list[str]:
    found = []
    for child in window.findChildren(QWidget):
        if not child.isVisible():
            continue
        parent = child.parentWidget()
        if not parent.rect().contains(child.geometry()):
            found.append(f"{type(child).__name__} {child.geometry().getRect()} outside {parent.rect().getRect()}")
        if isinstance(child, QLineEdit) and isinstance(parent, gui.DialControl):
            needed = child.fontMetrics().horizontalAdvance(child.text()) + 10
            if needed > child.width():
                found.append(f"'{child.text()}' needs {needed} px of {child.width()}")
    return found


layout_ok = True
for section in window._sections:
    section.set_collapsed(False)
pump(0.3)
open_height = window.height()
for name in gui.FORMATS:
    window.format_combo.setCurrentText(name)
    pump(0.2)
    for problem in cut_off():
        layout_ok = False
        print(f"    {name}: {problem}")
for section in window._sections:
    section.set_collapsed(section.default_collapsed)
pump(0.3)
layout_ok = layout_ok and window.height() == folded_height < open_height and not cut_off()
check(layout_ok, "nothing is cut off", f"heights {folded_height}, {open_height}, {window.height()}")

# ----------------------------------------------------------------- commands


def built(preview: bool = False) -> list[str]:
    return gui.hifi_arguments(window.get_values(), window._current_carriers(), preview=preview)


threads = str(os.cpu_count() or 1)
carriers_known = window._current_carriers() is not None
window.set_input_file("/x/VHS_PAL_SP_Tape_07_hifi_rf_8-bit_10msps.u8")
expected = [
    "hifi-decode", "--profile", "PAL_VHS", "--frequency", "10", "--input-format", "u8",
    "--threads", threads, "--stop-on-stdin-close", "--audio-mode", "stereo", "--audio-rate", "48000",
    "--monitor", "--overwrite",
    "/x/VHS_PAL_SP_Tape_07_hifi_rf_8-bit_10msps.u8", "/x/VHS_PAL_SP_Tape_07_hifi_rf_8-bit_10msps_HiFi_Decoded.flac",
]
check(built() == expected, "command of a VHS PAL capture", str(built()))

window.set_input_file("/x/Hi8_NTSC_Tape_03_40msps.s16")
expected = [
    "hifi-decode", "--profile", "NTSC_VIDEO8", "--frequency", "40", "--input-format", "s16le",
    "--threads", threads, "--stop-on-stdin-close", "--audio-mode", "mid-side", "--audio-rate", "48000",
    "--monitor", "--overwrite", "/x/Hi8_NTSC_Tape_03_40msps.s16", "/x/Hi8_NTSC_Tape_03_40msps_HiFi_Decoded.flac",
]
check(built() == expected, "command of a Hi8 NTSC capture", str(built()))

# Every control moved from its standard: all of it reaches the command.
window.automatic_fine_tuning_checkbox.setChecked(True)
window.bias_guess_checkbox.setChecked(True)
window.afe_left_carrier_spinbox.setValue(1_501_000)
window.afe_right_carrier_deviation_spinbox.setValue(60_000)
window.enable_expander_checkbox.setChecked(False)
window.expander_env_detection_combo.setCurrentText("RMS")
window.expander_gain_dial_control.setValue(6)
window.expander_attack_tau_dial_control.setValue(0.004)
window.deemphasis_high_tau_dial_control.setValue(2.5e-05)
window.spectral_nr_amount_dial_control.setValue(0.5)
window.head_switching_interpolation_checkbox.setChecked(False)
window.doc_combo.setCurrentText("Muting Only")
window.volume_dial_control.setValue(1.5)
window.normalize_checkbox.setChecked(True)
window.audio_mode_combo.setCurrentText("Dual Mono (L) (R)")
window.sample_rate_combo.setCurrentText("96000")
window.threads_spinbox.setValue(4)
tuned = [
    "hifi-decode", "--profile", "NTSC_VIDEO8", "--frequency", "40", "--input-format", "s16le",
    "--threads", "4", "--stop-on-stdin-close", "--audio-mode", "dual-mono", "--audio-rate", "96000",
    "--monitor", "--gain", "1.5", "--normalize", "--bias-guess", "--auto-fine-tune",
    *(["--left-carrier", "1501000Hz"] if carriers_known else []),
    "--right-deviation", "60000Hz", "--no-head-switch-interpolation", "--dropout-compensation", "mute",
    "--spectral-nr", "0.5", "--no-expander", "--expander-detection", "rms", "--expander-gain", "6.0",
    "--expander-attack", "0.004", "--deemphasis-high-tau", "2.5e-05", "--overwrite",
    "/x/Hi8_NTSC_Tape_03_40msps.s16", "/x/Hi8_NTSC_Tape_03_40msps_HiFi_Decoded.flac",
]
check(built() == tuned, "command with every control moved", str(built()))
check(
    gui.output_targets(window.get_values())
    == [str(Path(f"/x/Hi8_NTSC_Tape_03_40msps_HiFi_Decoded_channel_{channel}.flac")) for channel in (1, 2)],
    "dual mono names its two files",
)

# A preview decodes at the preview rate without spectral noise reduction or
# fine tuning; one without a file plays the two programmes as stereo.
window.preview_mode_combo.setCurrentIndex(gui.PREVIEW_ONLY)
preview = built(preview=True)
preview_ok = (
    preview[preview.index("--audio-rate") + 1] == "44100"
    and preview[preview.index("--audio-mode") + 1] == "stereo"
    and preview[-1] == "-"
    and not {"--monitor", "--normalize", "--overwrite", "--spectral-nr", "--auto-fine-tune"} & set(preview)
)
window.preview_mode_combo.setCurrentIndex(gui.PREVIEW_WITH_DECODE)
preview = built(preview=True)
preview_ok = preview_ok and "--monitor" in preview and preview[-1].endswith("_HiFi_Decoded.flac")
check(preview_ok, "preview commands", str(preview))

# Betamax HiFi: NTSC only, 48000 Hz, its carriers, expander and de-emphasis fixed.
window.set_input_file("/x/NTSC_βmax_HiFi_Tape_01_40msps.flac")
beta = built()
beta_ok = (
    window.format_combo.currentText() == gui.FORMAT_BETAMAX
    and window.standard_combo.currentText() == "NTSC"
    and beta[:3] == ["hifi-decode", "--profile", "NTSC_BETAMAX_HIFI"]
    and beta[beta.index("--audio-rate") + 1] == "48000"
    and not any(option.startswith(("--expander-", "--deemphasis-", "--nr-deemphasis-", "--left-carrier", "--right-carrier")) for option in beta)
    and not {"--bias-guess", "--auto-fine-tune"} & set(beta)
    and not window.sample_rate_combo.isEnabled()
    and not window.expander_gain_dial_control.isEnabled()
)
preview = built(preview=True)
beta_ok = beta_ok and preview[preview.index("--audio-rate") + 1] == "48000"
window.standard_combo.setCurrentText("PAL")
try:
    built()
    beta_ok = False
except ValueError:
    pass
check(beta_ok, "Betamax HiFi command", str(beta))

window.format_combo.setCurrentText(gui.FORMAT_VHS)
window.expander_gain_dial_control.textbox.setText("")
try:
    window.get_values()
    check(False, "an empty value box is refused")
except ValueError as error:
    check("Gain (db)" in str(error), "an empty value box is refused", str(error))
window.close()

# ------------------------------------------------------------------ decodes

if args.capture is None:
    print("no --capture given: the decodes through the window were not run")
    sys.exit(1 if failures else 0)

capture = str(args.capture.resolve())
scratch = tempfile.TemporaryDirectory(prefix="hifi_window_check_")
out = Path(scratch.name)


class RecordingOutput:
    """Stands in for the audio device: takes audio at the rate one plays it."""

    def __init__(self, sample_rate: int):
        self.error = ""
        self.sample_rate = sample_rate
        self.taken = 0
        self._started = time.monotonic()

    def free_bytes(self) -> int:
        return max(0, int((time.monotonic() - self._started + 0.1) * self.sample_rate) * 4 - self.taken)

    def write(self, data: bytes) -> int:
        self.taken += len(data)
        return len(data)

    def playing(self) -> bool:
        return False

    def set_paused(self, paused: bool) -> None:
        pass

    def close(self) -> None:
        pass


def new_window(output: Path, threads: int) -> gui.HifiDecodeWindow:
    made = gui.HifiDecodeWindow(input_file=capture)
    made.generic_message_box = lambda title, message, *rest, **more: messages.append((title, message))
    made._confirm_overwrite = lambda targets: True
    made.file_output_textbox.setText(str(output))
    made.threads_spinbox.setValue(threads)
    made.show()
    return made


def wait_stopped(running: gui.HifiDecodeWindow, seconds: float = 300.0) -> bool:
    end = time.monotonic() + seconds
    while running._process is not None and time.monotonic() < end:
        pump(0.05)
    return running._process is None


def flac_frames(path: Path) -> int:
    head = path.read_bytes()[:26]
    return ((head[21] & 0x0F) << 32) | int.from_bytes(head[22:26], "big") if head[:4] == b"fLaC" else -1


reference = out / "reference.flac"
window = new_window(reference, 1)
chosen = window.get_values()
profile = gui.FORMATS[chosen.format].profiles[chosen.standard]
window.close()
print(f"capture taken as {chosen.standard} {chosen.format} at {chosen.input_rate_mhz:g} MHz: {profile}")
command = build_tape_decode_command(
    ["hifi-decode", "--profile", profile, "--input-format", "flac", capture, str(reference)]
)
subprocess.run(command, check=True, capture_output=True, env=child_environment())
total_frames = flac_frames(reference)

# Play.
messages.clear()
window = new_window(out / "play.flac", os.cpu_count() or 1)
window.on_play_clicked()
finished = wait_stopped(window)
check(
    finished and (out / "play.flac").read_bytes() == reference.read_bytes(),
    "Play writes the file tape-decode writes",
    window.status_label.text(),
)
check(
    [title for title, _message in messages] == ["Decode Finished"] and window.transport_state == gui.STOP_STATE,
    "Play ends with the finished notice",
    str(messages),
)
window.close()

# Pause holds the decoder; resumed, it writes the same file.
messages.clear()
paused = out / "pause.flac"
window = new_window(paused, 1)
window.on_play_clicked()
while window._frames < 48000 and window._process is not None:
    pump(0.02)
window.on_pause_clicked()
pump(2.0)
frames_held, size_held = window._frames, paused.stat().st_size
pump(2.0)
held = (
    window._process is not None
    and window._process.exit_code() is None
    and window.transport_state == gui.PAUSE_STATE
    and (window._frames, paused.stat().st_size) == (frames_held, size_held)
    and window.status_label.text().startswith("Paused at")
)
window.on_play_clicked()
resumed = window.transport_state == gui.PLAY_STATE
finished = wait_stopped(window)
check(held and frames_held < total_frames, "Pause holds the decoder", f"{frames_held} of {total_frames} frames, {window.status_label.text()}")
check(
    resumed and finished and paused.read_bytes() == reference.read_bytes(),
    "a paused decode resumes to the same file",
    window.status_label.text(),
)
window.close()

# Stop finishes the file with the audio decoded so far.
messages.clear()
stopped = out / "stop.flac"
window = new_window(stopped, 1)
window.on_play_clicked()
while window._frames < 2 * 48000 and window._process is not None:
    pump(0.02)
window.on_stop_clicked()
finished = wait_stopped(window, 30.0)
frames = flac_frames(stopped) if stopped.is_file() else -1
check(
    finished and 0 < frames < total_frames and not messages and window.status_label.text().startswith("Stopped at"),
    "Stop leaves a finished file of the start",
    f"{frames} of {total_frames} frames, {window.status_label.text()}, {messages}",
)
flac_tool = subprocess.run(["flac", "-t", "-s", str(stopped)], capture_output=True) if frames > 0 else None
check(flac_tool is not None and flac_tool.returncode == 0, "the stopped file passes flac -t")
window.close()

# Preview only: audio at the preview rate, no file.
messages.clear()
gui.AudioOutput.unavailable_reason = staticmethod(lambda: "")
outputs: list[RecordingOutput] = []
window = new_window(out / "preview_only.flac", os.cpu_count() or 1)
window._open_output = lambda rate: outputs.append(RecordingOutput(rate)) or outputs[-1]
window.preview_mode_combo.setCurrentIndex(gui.PREVIEW_ONLY)
window.on_preview_clicked()
lit = window.transport_state == gui.PREVIEW_STATE
finished = wait_stopped(window)
check(
    lit and finished and len(outputs) == 1 and outputs[0].sample_rate == 44100 and outputs[0].taken > 44100 * 4
    and not (out / "preview_only.flac").exists() and not messages,
    "Preview only plays at the preview rate and writes no file",
    f"{outputs[0].taken if outputs else 0} bytes, {window.status_label.text()}, {messages}",
)
window.close()

# Preview with decode: audio and the file of a preview-rate decode.
outputs.clear()
window = new_window(out / "preview.flac", os.cpu_count() or 1)
window._open_output = lambda rate: outputs.append(RecordingOutput(rate)) or outputs[-1]
window.on_preview_clicked()
finished = wait_stopped(window)
expected_frames = round(total_frames * 44100 / 48000)
check(
    finished and len(outputs) == 1 and outputs[0].taken > 0 and abs(flac_frames(out / "preview.flac") - expected_frames) <= 1,
    "Preview with decode plays and writes the file",
    f"{flac_frames(out / 'preview.flac')} frames for {expected_frames}, {window.status_label.text()}",
)
window.close()

# A capture that is not there is refused before anything runs.
messages.clear()
window = new_window(out / "missing.flac", 1)
window.file_input_textbox.setText(str(out / "no_such_capture.flac"))
window.on_play_clicked()
check(
    window._process is None and [title for title, _message in messages] == ["I/O Error"],
    "a missing capture is refused",
    str(messages),
)
window.close()

scratch.cleanup()
sys.exit(1 if failures else 0)
