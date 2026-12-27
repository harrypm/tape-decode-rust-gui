#!/usr/bin/env python3
"""Check the HiFi-Decode window.

Opens the window off-screen and checks that
- its format standards are the decoder's (`CompanderParams::standard` and
  `FmAudioSystem::deviations` in the Rust source);
- no control is cut off, in any format, with the sections folded and open;
- the play, pause and stop marks are of one size, their row stands clear of
  the section above, and a notice has buttons of full size;
- the commands it builds from its controls are the expected ones;
- a capture's sample format is found by itself;
- a preview's audio waits in order, and playing waits for audio at the start
  and after running dry;
- Preview real-time's speeds, and its audio played faster, are the expected
  ones.

With `--capture`, a FLAC RF capture of at least 20 s whose name states its
format and TV standard, it also decodes through the window with a built
tape-decode:
- Play writes the file `tape-decode hifi-decode` writes;
- Pause holds the decoder and what it resumed to is the same file;
- Stop leaves a finished file holding the start of the audio;
- Preview only plays every sample with the decoder held to the playback;
- Preview real-time decodes the file at full speed and plays every sample as
  fast as the decoder, at speeds of PREVIEW_SPEEDS;
- Preview with decode decodes the file at full speed and plays every sample
  behind it.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen python3 scripts/dev/check_hifi_window.py [--capture FILE]
"""
from __future__ import annotations

import argparse
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import wave
from fractions import Fraction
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
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QWidget  # noqa: E402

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

transport = (window.play_button, window.pause_button, window.stop_button)
mark_sizes = {(button.iconSize().width(), button.iconSize().height()) for button in transport}
marks_ok = (
    all(not button.icon().isNull() and not button.text() and button.accessibleName() for button in transport)
    and len(mark_sizes) == 1
    and window.play_button.height() // 2 <= window.play_button.iconSize().height() <= window.play_button.height() - 6
)
check(marks_ok, "play, pause and stop marks are of one size", f"{mark_sizes} in {window.play_button.height()} px")
for section in window._sections:
    section.set_collapsed(False)
pump(0.3)
last_section = window._sections[-1]
row_gap = window.play_button.mapTo(window, window.play_button.rect().topLeft()).y() - (
    last_section.mapTo(window, last_section.rect().bottomLeft()).y() + 1
)
for section in window._sections:
    section.set_collapsed(section.default_collapsed)
pump(0.3)
check(row_gap >= gui.TRANSPORT_GAP, "the transport row stands clear of the last section", f"{row_gap} px")

long_name = "Tape_test_PAL_SP_quick_2026.04.23_14.51.09_hifi_rf_8-bit_10msps_HiFi_Decoded.flac"
box = window._overwrite_box([str(Path("/captures/of a tape") / long_name)])
box.show()
pump(0.3)
line_height = box.fontMetrics().height()
box_sizes = [(button.text(), button.width(), button.height()) for button in box.buttons()]
box_ok = (
    len(box_sizes) == 2
    and all(width >= 64 and height >= line_height + 6 for _text, width, height in box_sizes)
    and any(label.text().startswith(long_name + "\n") and not label.wordWrap() for label in box.findChildren(QLabel))
)
check(box_ok, "a notice has buttons of full size and names a file on one line", f"{box_sizes}, line {line_height} px")
box.close()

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

# ----------------------------------------------------------------- playback


class RecordingOutput:
    """Stands in for the audio device: takes audio at `speed` times the rate
    one plays it, and keeps it."""

    def __init__(self, sample_rate: int, speed: float = 1.0):
        self.error = ""
        self.sample_rate = sample_rate
        self.speed = speed
        self.data = bytearray()
        self._room = 0.0
        self._last = time.monotonic()

    def free_bytes(self) -> int:
        now = time.monotonic()
        rate = self.sample_rate * 4 * self.speed
        self._room = min(self._room + (now - self._last) * rate, 0.25 * rate)
        self._last = now
        return int(self._room)

    def write(self, data: bytes) -> int:
        self._room -= len(data)
        self.data += data
        return len(data)

    def playing(self) -> bool:
        return False

    def set_paused(self, paused: bool) -> None:
        pass

    def close(self) -> None:
        pass


# A capture's sample format is found without a control for it.
with tempfile.TemporaryDirectory(prefix="hifi_window_check_") as folder:
    named = {"capture.bin": b"fLaC" + bytes(64), "capture.r16": bytes(64), "capture.raw": bytes(64), "capture.s16": bytes(64)}
    for name, content in named.items():
        Path(folder, name).write_bytes(content)
    found = [gui.capture_input_format(str(Path(folder, name))) for name in named]
check(
    found == ["flac", "u16le", "u8", "s16le"] and not hasattr(window, "input_format_combo"),
    "the capture's sample format is found by itself",
    str(found),
)

# Audio waits in order, in memory and in a temporary file.
pattern = bytes(range(256)) * 40
spool_ok = True
with tempfile.TemporaryDirectory(prefix="hifi_window_check_") as folder:
    for directory in (None, folder):
        spool = gui.PreviewSpool(directory)
        read = bytearray()
        position = 0
        for step in range(1, 60):
            spool.write(pattern[position:position + step * 37])
            position += step * 37
            read += spool.read(step * 11)
        read += spool.read(len(pattern))
        spool_ok = spool_ok and bytes(read) == pattern[:position] and spool.waiting() == 0
        spool.close()
    spool_ok = spool_ok and not os.listdir(folder)
check(spool_ok, "the preview's audio waits in order and leaves no file")

# Playing waits for a start of audio, plays all of it, and after running dry
# waits for more than a start.
window = gui.HifiDecodeWindow()
rate_bytes = 44100 * 4
window._wav.sample_rate, window._wav.frame_bytes, window._wav.in_data = 44100, 4, True
window._run_preview = True
window._buffering = True
window._played_bytes = 0
window._output = device = RecordingOutput(44100, speed=1000.0)
window._spool = gui.PreviewSpool()


def fed(seconds: float) -> int:
    """Audio played after `seconds` more of it arrived."""
    window._spool.write(bytes(int(seconds * rate_bytes)))
    time.sleep(0.01)
    for _turn in range(200):
        window._feed_output()
    return len(device.data)


waits = fed(gui.PREVIEW_START_SECONDS / 2) == 0
starts = fed(gui.PREVIEW_START_SECONDS / 2) == int(gui.PREVIEW_START_SECONDS * rate_bytes) and window._buffering
played = len(device.data)
refills = fed(gui.PREVIEW_START_SECONDS) == played and fed(gui.PREVIEW_REFILL_SECONDS) > played
window._audio_ended = True
played = len(device.data)
ends = fed(0.1) == played + int(0.1 * rate_bytes) and not window._buffering
check(waits and starts and refills and ends, "playing waits for audio at the start and after running dry", f"{waits} {starts} {refills} {ends}")
window._output = window._spool = None
window.close()


def faster_reference(frames: list[tuple[int, int]], speed: float) -> bytes:
    """`frames` played `speed` times as fast, one window at a time."""
    ratio = Fraction(speed).limit_denominator(8)
    taken, put = ratio.numerator, ratio.denominator
    bounds = [index * taken // put for index in range(put + 1)]
    played = bytearray()
    for block in range(len(frames) // taken):
        for index in range(put):
            window_frames = frames[block * taken + bounds[index]:block * taken + bounds[index + 1]]
            played += struct.pack(
                "<hh", *(int(sum(frame[channel] for frame in window_frames) / len(window_frames)) for channel in (0, 1))
            )
    return bytes(played)


# Preview real-time's speeds, and audio played faster: each frame the mean of
# the frames it stands for, whatever pieces the audio comes in.
speeds = [gui.preview_speed(speed) for speed in (0.4, 1.0, 1.3, 1.99, 2.0, 2.6, 7.9, 9.99, 10.0, 37.0)]
frames_in = [((n * 7919) % 65536 - 32768, (n * 104729) % 65536 - 32768) for n in range(6000)]
raw = b"".join(struct.pack("<hh", *frame) for frame in frames_in)
faster_ok = True
for speed in gui.PREVIEW_SPEEDS:
    changer = gui.SpeedUp()
    played = bytearray()
    position = turn = 0
    while position < len(raw):
        size = (1, 7, 64, 333, 2)[turn % 5] * 4
        played += changer.convert(raw[position:position + size], speed)
        position += size
        turn += 1
    wanted = faster_reference(frames_in, speed)
    if bytes(played) != wanted or abs(len(played) / 4 - len(frames_in) / speed) > 10:
        faster_ok = False
        print(f"    {speed:g}x: {len(played)} bytes for {len(wanted)}")
check(
    speeds == [1.0, 1.0, 1.25, 1.5, 2.0, 2.5, 6.0, 8.0, 10.0, 10.0] and faster_ok,
    "Preview real-time's speeds and its audio played faster",
    str(speeds),
)

# ------------------------------------------------------------------ decodes

if args.capture is None:
    print("no --capture given: the decodes through the window were not run")
    sys.exit(1 if failures else 0)

capture = str(args.capture.resolve())
scratch = tempfile.TemporaryDirectory(prefix="hifi_window_check_")
out = Path(scratch.name)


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

# What a preview plays: the 16-bit audio of a decode at the preview rate.
preview_reference = out / "preview_reference.wav"
command = build_tape_decode_command(
    ["hifi-decode", "--profile", profile, "--input-format", "flac", "--audio-rate", "44100", capture, str(preview_reference)]
)
subprocess.run(command, check=True, capture_output=True, env=child_environment())
with wave.open(str(preview_reference), "rb") as stream:
    preview_audio = stream.readframes(stream.getnframes())
preview_seconds = len(preview_audio) / (44100 * 4)
expected_frames = len(preview_audio) // 4
gui.AudioOutput.unavailable_reason = staticmethod(lambda: "")
outputs: list[RecordingOutput] = []


def previewing(output: Path, mode: int) -> gui.HifiDecodeWindow:
    """A window previewing into a stand-in device that plays at real time."""
    outputs.clear()
    made = new_window(output, os.cpu_count() or 1)
    made._open_output = lambda rate: outputs.append(RecordingOutput(rate)) or outputs[-1]
    made.preview_mode_combo.setCurrentIndex(mode)
    made.on_preview_clicked()
    return made


def lead_seconds(running: gui.HifiDecodeWindow) -> float:
    """How far the audio taken from the decoder is ahead of the audio played."""
    return (running._audio_bytes - len(outputs[0].data)) / (44100 * 4) if outputs else 0.0


# Preview only: every sample at the speed it is played, the decoder held a
# set time ahead, no file.
messages.clear()
ahead, gui.PREVIEW_AHEAD_SECONDS = gui.PREVIEW_AHEAD_SECONDS, 3.0
window = previewing(out / "preview_only.flac", gui.PREVIEW_ONLY)
lit = window.transport_state == gui.PREVIEW_STATE
furthest = 0.0
end = time.monotonic() + 6.0
while time.monotonic() < end:
    pump(0.05)
    furthest = max(furthest, lead_seconds(window))
held = window._process is not None and window._process.exit_code() is None and not window._audio_ended
heard = len(outputs[0].data) / (44100 * 4) if outputs else 0.0
status = window.status_label.text()
if outputs:
    outputs[0].speed = 40.0
finished = wait_stopped(window)
check(
    lit and held and 4.0 < heard < 7.0 and furthest < gui.PREVIEW_AHEAD_SECONDS + 1.0 and status.startswith("Previewing 0:00:0"),
    "Preview only holds the decoder to the playback",
    f"{heard:.1f} s heard after 6 s, at most {furthest:.1f} s ahead, {status}",
)
check(
    finished and len(outputs) == 1 and outputs[0].sample_rate == 44100 and bytes(outputs[0].data) == preview_audio
    and not (out / "preview_only.flac").exists() and not messages,
    "Preview only plays every sample and writes no file",
    f"{len(outputs[0].data) if outputs else 0} of {len(preview_audio)} bytes, {window.status_label.text()}, {messages}",
)
window.close()
gui.PREVIEW_AHEAD_SECONDS = ahead

# Preview real-time: the file decoded at the decoder's own speed, and every
# sample played as fast as the decoder, rounded down to a speed of
# PREVIEW_SPEEDS. Four decoder threads keep the decode long enough to watch the
# speed follow it.
conversions: list[tuple[int, float]] = []
too_fast: list[tuple[float, float]] = []
changes: list[tuple[float, float, float]] = []
outputs.clear()
window = new_window(out / "preview_real_time.flac", 4)
window._open_output = lambda rate: outputs.append(RecordingOutput(rate)) or outputs[-1]
window.preview_mode_combo.setCurrentIndex(gui.PREVIEW_REAL_TIME)
convert, follow = window._speed_up.convert, window._follow_decoder


def converting(data: bytes, speed: float) -> bytes:
    conversions.append((len(data), speed))
    return convert(data, speed)


def following() -> None:
    before = window._play_speed
    follow()
    if window._play_speed != before:
        changes.append((round(time.monotonic() - started, 1), window._play_speed, round(window._decoder_speed, 2)))
    if window._play_speed > before and window._play_speed > window._decoder_speed:
        too_fast.append((window._play_speed, window._decoder_speed))


window._speed_up.convert, window._follow_decoder = converting, following
started = time.monotonic()
window.on_preview_clicked()
speeds_seen: set[float] = set()
statuses: set[str] = set()
end = time.monotonic() + 300.0
while window._decode_speed is None and window._process is not None and time.monotonic() < end:
    pump(0.05)
    speeds_seen.add(window._play_speed)
    statuses.add(window.status_label.text())
heard_when_decoded = window._played_seconds()
decoder_speed = window._decode_speed or 0.0
file_frames = flac_frames(out / "preview_real_time.flac")
if outputs:
    outputs[0].speed = 40.0
finished = wait_stopped(window)
fastest = max(speeds_seen)
check(
    finished and fastest > 1.0 and speeds_seen <= set(gui.PREVIEW_SPEEDS) and not too_fast
    and heard_when_decoded < preview_seconds and any(f" at {fastest:g}×" in status for status in statuses)
    and file_frames == expected_frames,
    "Preview real-time decodes at full speed and plays as fast as the decoder",
    f"speeds {sorted(speeds_seen)}, faster than the decoder {too_fast}, decoder {decoder_speed:.1f}x, "
    f"{heard_when_decoded:.1f} of {preview_seconds:.1f} s heard when decoded, {file_frames} frames for {expected_frames}",
)
print(f"    speed changes (s, speed, decoder): {changes}; decoder {decoder_speed:.1f}x over the decode")
replay = gui.SpeedUp()
position = 0
replayed = bytearray()
for size, speed in conversions:
    replayed += replay.convert(preview_audio[position:position + size], speed)
    position += size
check(
    finished and bool(outputs) and window._played_bytes == position == len(preview_audio)
    and bytes(outputs[0].data) == bytes(replayed) and not list(out.glob("hifi_preview_*")) and not messages,
    "Preview real-time plays every sample at the speeds it chose",
    f"{window._played_bytes} of {len(preview_audio)} bytes taken, {len(outputs[0].data) if outputs else 0} played "
    f"for {len(replayed)}, {messages}",
)
window.close()

# Preview with decode: the file is decoded at full speed while all of the
# audio plays behind it.
window = previewing(out / "preview.flac", gui.PREVIEW_WITH_DECODE)
end = time.monotonic() + 120.0
while window._decode_speed is None and window._process is not None and time.monotonic() < end:
    pump(0.05)
pump(0.5)
decoded_first = window._process is not None and window._decode_speed is not None
heard = len(outputs[0].data) / (44100 * 4) if outputs else 0.0
file_frames = flac_frames(out / "preview.flac")
status = window.status_label.text()
if outputs:
    outputs[0].speed = 40.0
finished = wait_stopped(window)
check(
    decoded_first and heard < preview_seconds / 2 and file_frames == expected_frames and "the file is decoded" in status,
    "Preview with decode decodes the file ahead of the playback",
    f"{heard:.1f} of {preview_seconds:.1f} s heard, {file_frames} frames for {expected_frames}, {status}",
)
check(
    finished and bytes(outputs[0].data) == preview_audio and not list(out.glob("hifi_preview_*")) and not messages,
    "Preview with decode plays every sample",
    f"{len(outputs[0].data) if outputs else 0} of {len(preview_audio)} bytes, {window.status_label.text()}, {messages}",
)
window.close()

# Stopped after its decode ended, a preview with decode keeps the whole file.
window = previewing(out / "preview_stopped.flac", gui.PREVIEW_WITH_DECODE)
end = time.monotonic() + 120.0
while window._decode_speed is None and window._process is not None and time.monotonic() < end:
    pump(0.05)
window.on_stop_clicked()
finished = wait_stopped(window, 30.0)
check(
    finished and flac_frames(out / "preview_stopped.flac") == expected_frames
    and window.status_label.text().startswith("Finished") and "Preview stopped at" in window.status_label.text(),
    "a preview stopped after its decode keeps the whole file",
    window.status_label.text(),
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
