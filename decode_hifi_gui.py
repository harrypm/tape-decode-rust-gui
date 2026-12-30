#!/usr/bin/env python3
"""The HiFi-Decode window.

File rows, option sections that fold away, dials with a text box each and
transport buttons. Play decodes the capture's FM audio to a file with
`tape-decode hifi-decode`; Preview also plays all of the audio, at the speed
it was recorded or, in Preview real-time, as fast as the decoder up to ten
times; Pause holds the decode; Stop ends it with the file finished.
The window also serves as a panel inside another window.
"""
from __future__ import annotations

import cmath
import math
import os
import queue
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
from array import array
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable, Optional

from decode_detect import FORMAT_LABELS, detect
from decode_runtime import (
    MICROARCH_AUTO,
    build_tape_decode_command,
    child_environment,
    flac_streaminfo,
    flattened_profile,
    host_dll_search_path,
    input_sample_count,
    isolate_qt_environment,
)

# Before any PyQt6 import: Qt reads its search paths when it is loaded.
isolate_qt_environment()

try:
    from PyQt6.QtCore import QLocale, QPoint, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
    from PyQt6.QtGui import (
        QColor,
        QDoubleValidator,
        QFont,
        QFontMetrics,
        QIcon,
        QPainter,
        QPainterPath,
        QPen,
        QPixmap,
        QPolygon,
    )
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDial,
        QFileDialog,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QInputDialog,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSpinBox,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:
    raise SystemExit("PyQt6 is required for the HiFi-Decode window.") from exc

# Why the preview's Qt module could not be loaded, or "" when it was.
AUDIO_IMPORT_ERROR = ""
try:
    from PyQt6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
except ImportError as exc:
    QAudioSink = None
    AUDIO_IMPORT_ERROR = str(exc) or type(exc).__name__


STOP_STATE = 0
PLAY_STATE = 1
PAUSE_STATE = 2
PREVIEW_STATE = 3

OUTPUT_FILE_SUFFIX = "_HiFi_Decoded.flac"

FORMAT_VHS = FORMAT_LABELS["VHS"]
FORMAT_8MM = f"{FORMAT_LABELS['VIDEO8']}/{FORMAT_LABELS['HI8']}"
FORMAT_BETAMAX = FORMAT_LABELS["BETAMAX"]

STANDARDS = ("PAL", "NTSC")

# (label, RF sample rate in MHz); the last entry asks for the rate.
INPUT_RATES = (
    ("DdD (40)", 40.0),
    ("Clockgen (10)", 10.0),
    ("RTLSDR (8)", 8.0),
    ("cxadc (28.64)", 28.64),
    ("cxadc3 (35.8)", 35.8),
    ("10cxadc (14.32)", 14.32),
    ("10cxadc3 (17.9)", 17.9),
)
INPUT_RATE_OTHER = "Other"
# The sample format of a raw capture whose name states none: tape-decode's own.
DEFAULT_INPUT_FORMAT = "u8"

# (label, --audio-mode value)
AUDIO_MODES = (
    ("Stereo (L, R)", "stereo"),
    ("Stereo (L+R, L-R)", "mid-side"),
    ("Dual Mono (L) (R)", "dual-mono"),
    ("Dual Mono (L+R) (L-R)", "dual-mono-mid-side"),
    ("Mono (L)", "left"),
    ("Mono (R)", "right"),
    ("Mono Sum (L+R)", "sum"),
)
# The stereo file a dual mono mode's two programmes make for listening.
DUAL_MONO_AS_STEREO = {"dual-mono": "stereo", "dual-mono-mid-side": "mid-side"}

# (label, --dropout-compensation value)
DROPOUT_MODES = (("Full", "full"), ("Muting Only", "mute"), ("Off", "off"))
# (label, --expander-detection value)
ENVELOPE_DETECTIONS = (("Peak", "peak"), ("RMS", "rms"))

AUDIO_RATES = ("44100", "48000", "96000", "192000")
DEFAULT_AUDIO_RATE = 48000
PREVIEW_AUDIO_RATE = 44100
BETAMAX_AUDIO_RATE = 48000

PREVIEW_WITH_DECODE = 0
PREVIEW_REAL_TIME = 1
PREVIEW_ONLY = 2
PREVIEW_MODES = ("Preview with decode", "Preview real-time", "Preview only")

# A preview that holds the decoder to the playback decodes this far ahead of
# what is heard.
PREVIEW_AHEAD_SECONDS = 30.0
# Playing starts with this much audio waiting, and starts again with this
# much after the decoder fell behind.
PREVIEW_START_SECONDS = 1.0
PREVIEW_REFILL_SECONDS = 5.0
# Preview real-time plays as fast as the decoder, rounded down to one of these.
PREVIEW_SPEEDS = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0)
# The decoder's speed is taken from the audio it sent over this long; it sends
# audio in bursts of up to a few seconds.
PREVIEW_SPEED_WINDOW_SECONDS = 10.0
# A faster playing speed is taken once the decoder is this much faster than it
# and this many seconds of playing at it wait; a slower one once less than
# PREVIEW_SPEED_LOW_SECONDS of playing waits.
PREVIEW_SPEED_MARGIN = 1.05
PREVIEW_SPEED_LEAD_SECONDS = 3.0
PREVIEW_SPEED_LOW_SECONDS = 1.0

POLL_MILLISECONDS = 20
# Longest wait for the audio device to play out what a preview ended with.
PREVIEW_TAIL_SECONDS = 2.0
# Pixels between the last section and the transport buttons.
TRANSPORT_GAP = 8
# How long a decode told to stop may take to finish its files.
STOP_GRACE_SECONDS = 20.0


@dataclass(frozen=True)
class FormatStandard:
    """What a tape format's FM audio standard sets: the values of
    `CompanderParams::standard` and `FmAudioSystem::deviations`, and the
    profile that holds its carriers for each TV standard."""

    profiles: dict
    audio_mode: str
    deviations_hz: tuple
    expander_gain: float
    expander_ratio: float
    expander_attack_tau: float
    expander_hold_tau: float
    expander_release_tau: float
    expander_weighting_low_tau: float
    expander_weighting_high_tau: float
    deemphasis_low_tau: float
    deemphasis_high_tau: float
    nr_deemphasis_low_tau: float
    nr_deemphasis_high_tau: float
    # A carrier per head for each channel, and a fixed expander and de-emphasis.
    carriers_per_head: bool = False


_VHS_STANDARD = dict(
    audio_mode="stereo",
    deviations_hz=(150_000, 150_000),
    expander_gain=30.0,
    expander_ratio=2.0,
    expander_attack_tau=6.5e-3,
    expander_hold_tau=0.0,
    expander_release_tau=70e-3,
    expander_weighting_low_tau=240e-6,
    expander_weighting_high_tau=24e-6,
    deemphasis_low_tau=56e-6,
    deemphasis_high_tau=20e-6,
    nr_deemphasis_low_tau=240e-6,
    nr_deemphasis_high_tau=56e-6,
)

FORMATS = {
    FORMAT_VHS: FormatStandard(profiles={"PAL": "PAL_VHS", "NTSC": "NTSC_VHS"}, **_VHS_STANDARD),
    FORMAT_8MM: FormatStandard(
        profiles={"PAL": "PAL_VIDEO8", "NTSC": "NTSC_VIDEO8"},
        audio_mode="mid-side",
        deviations_hz=(100_000, 50_000),
        expander_gain=0.0,
        expander_ratio=2.0,
        expander_attack_tau=3e-3,
        expander_hold_tau=15e-3,
        expander_release_tau=40e-3,
        expander_weighting_low_tau=75e-6,
        expander_weighting_high_tau=27e-6,
        deemphasis_low_tau=75e-6,
        deemphasis_high_tau=27e-6,
        nr_deemphasis_low_tau=75e-6,
        nr_deemphasis_high_tau=19e-6,
    ),
    FORMAT_BETAMAX: FormatStandard(
        profiles={"NTSC": "NTSC_BETAMAX_HIFI"}, carriers_per_head=True, **_VHS_STANDARD
    ),
}

FORMAT_TIP = (
    f"{FORMAT_VHS} also decodes {FORMAT_LABELS['SVHS']} HiFi.\n"
    f"{FORMAT_BETAMAX} is NTSC Betamax HiFi and also decodes {FORMAT_LABELS['SUPERBETA']} HiFi."
)
BETAMAX_FIXED_TIP = f"Fixed for {FORMAT_BETAMAX} HiFi."


@dataclass
class HifiSettings:
    """Everything the window's controls hold."""

    input_file: str
    output_file: str
    input_rate_mhz: float
    input_format: str
    threads: int
    standard: str
    format: str
    automatic_fine_tuning: bool
    bias_guess: bool
    left_carrier_hz: int
    left_deviation_hz: int
    right_carrier_hz: int
    right_deviation_hz: int
    enable_expander: bool
    expander_detection: str
    expander_gain: float
    expander_ratio: float
    expander_attack_tau: float
    expander_hold_tau: float
    expander_release_tau: float
    expander_weighting_low_tau: float
    expander_weighting_high_tau: float
    enable_deemphasis: bool
    deemphasis_low_tau: float
    deemphasis_high_tau: float
    nr_deemphasis_low_tau: float
    nr_deemphasis_high_tau: float
    spectral_nr: float
    head_switch_interpolation: bool
    dropout: str
    gain: float
    normalize: bool
    audio_mode: str
    audio_rate: int
    preview_mode: int


def _differs(value: float, standard: float) -> bool:
    return not math.isclose(value, standard, rel_tol=1e-9, abs_tol=1e-15)


def writes_file(settings: HifiSettings, preview: bool) -> bool:
    return not (preview and settings.preview_mode == PREVIEW_ONLY)


def capture_input_format(path: str) -> str:
    """The sample format of a capture: FLAC by its first bytes, else what its
    extension states, else unsigned 8-bit."""
    try:
        with open(path, "rb") as stream:
            if stream.read(4) == b"fLaC":
                return "flac"
    except OSError:
        pass
    return detect(path, []).input_format or DEFAULT_INPUT_FORMAT


def output_targets(settings: HifiSettings) -> list[str]:
    """The files a decode with these settings writes."""
    output = settings.output_file
    if settings.audio_mode not in DUAL_MONO_AS_STEREO:
        return [output]
    path = Path(output)
    return [str(path.with_name(f"{path.stem}_channel_{channel}{path.suffix}")) for channel in (1, 2)]


def hifi_arguments(
    settings: HifiSettings,
    standard_carriers_hz: Optional[tuple],
    *,
    preview: bool,
) -> list[str]:
    """The `tape-decode hifi-decode` arguments for the settings. Only what
    differs from the format's standard is passed. A preview decodes at the
    preview rate without spectral noise reduction or fine tuning, and one
    without a file sends its audio to standard output alone.

    `standard_carriers_hz` are the profile's two carriers, or None when they
    are not known and so not compared. Raises ValueError for a combination
    that is not decoded."""
    fmt = FORMATS[settings.format]
    profile = fmt.profiles.get(settings.standard)
    if profile is None:
        raise ValueError(f"{settings.standard} {settings.format} HiFi is not decoded.")
    to_file = writes_file(settings, preview)

    mode = settings.audio_mode
    if not to_file:
        mode = DUAL_MONO_AS_STEREO.get(mode, mode)
    if fmt.carriers_per_head:
        rate = BETAMAX_AUDIO_RATE
    else:
        rate = PREVIEW_AUDIO_RATE if preview else settings.audio_rate

    args = [
        "hifi-decode",
        "--profile", profile,
        "--frequency", f"{settings.input_rate_mhz:.9g}",
        "--input-format", settings.input_format,
        "--threads", str(max(1, settings.threads)),
        "--stop-on-stdin-close",
        "--audio-mode", mode,
        "--audio-rate", str(rate),
    ]
    if to_file:
        args.append("--monitor")
    if _differs(settings.gain, 1.0):
        args += ["--gain", f"{settings.gain:g}"]
    if settings.normalize and to_file:
        args.append("--normalize")

    if not fmt.carriers_per_head:
        if settings.bias_guess:
            args.append("--bias-guess")
        if settings.automatic_fine_tuning and not preview:
            args.append("--auto-fine-tune")
        if standard_carriers_hz is not None:
            for option, value, standard in (
                ("--left-carrier", settings.left_carrier_hz, standard_carriers_hz[0]),
                ("--right-carrier", settings.right_carrier_hz, standard_carriers_hz[1]),
            ):
                if value != round(standard):
                    args += [option, f"{value}Hz"]
    for option, value, standard in (
        ("--left-deviation", settings.left_deviation_hz, fmt.deviations_hz[0]),
        ("--right-deviation", settings.right_deviation_hz, fmt.deviations_hz[1]),
    ):
        if value != standard:
            args += [option, f"{value}Hz"]

    if not settings.head_switch_interpolation:
        args.append("--no-head-switch-interpolation")
    if settings.dropout != "full":
        args += ["--dropout-compensation", settings.dropout]
    if settings.spectral_nr > 0.0 and not preview:
        args += ["--spectral-nr", f"{settings.spectral_nr:g}"]

    if not settings.enable_expander:
        args.append("--no-expander")
    if not settings.enable_deemphasis:
        args.append("--no-deemphasis")
    if not fmt.carriers_per_head:
        if settings.expander_detection != "peak":
            args += ["--expander-detection", settings.expander_detection]
        for option, name in (
            ("--expander-gain", "expander_gain"),
            ("--expander-ratio", "expander_ratio"),
            ("--expander-attack", "expander_attack_tau"),
            ("--expander-hold", "expander_hold_tau"),
            ("--expander-release", "expander_release_tau"),
            ("--expander-weighting-low-tau", "expander_weighting_low_tau"),
            ("--expander-weighting-high-tau", "expander_weighting_high_tau"),
            ("--deemphasis-low-tau", "deemphasis_low_tau"),
            ("--deemphasis-high-tau", "deemphasis_high_tau"),
            ("--nr-deemphasis-low-tau", "nr_deemphasis_low_tau"),
            ("--nr-deemphasis-high-tau", "nr_deemphasis_high_tau"),
        ):
            value = getattr(settings, name)
            if _differs(value, getattr(fmt, name)):
                args += [option, repr(float(value))]

    if to_file:
        args.append("--overwrite")
    args += [settings.input_file, settings.output_file if to_file else "-"]
    return args


def detect_format_and_standard(file_name: str) -> tuple[Optional[str], Optional[str]]:
    """The tape format and TV standard a capture's file name states."""
    name = file_name.lower().replace("β", "beta")
    tokens = set(re.split(r"[^a-z0-9]+", name))
    fmt = None
    if "beta" in name and "betacam" not in name:
        fmt = FORMAT_BETAMAX
    elif any(word in name for word in ("video8", "video_8", "video-8", "hi8", "hi-8", "hi_8")) or "8mm" in tokens:
        fmt = FORMAT_8MM
    elif "vhs" in name:
        fmt = FORMAT_VHS
    standard = None
    # PAL-M and PAL-N tapes carry the 525-line systems' audio carriers.
    if tokens & {"ntsc", "ntscj", "ntsc443", "palm", "mpal", "paln"}:
        standard = "NTSC"
    elif tokens & {"pal", "secam", "mesecam"}:
        standard = "PAL"
    return fmt, standard


def clock_text(seconds: float) -> str:
    whole = int(max(0.0, seconds))
    return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}"


# ------------------------------------------------------------------ decoder


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_LOG_PREFIX_RE = re.compile(r"^\S+\s+(TRACE|DEBUG|INFO|WARN|ERROR)\s+[\w:]+:\s*")


def clean_log_line(raw: str) -> tuple[str, str]:
    """(level, message) of a line the decoder wrote to standard error."""
    line = _ANSI_RE.sub("", raw).rstrip()
    match = _LOG_PREFIX_RE.match(line)
    if match:
        return match.group(1), line[match.end():]
    return "", line


class DecodeProcess:
    """A running `tape-decode hifi-decode`.

    Its audio arrives in chunks on `audio`, ending with None, and the lines of
    its log on `log`. While paused nothing is read from the decoder, which
    holds it once its pipe is full. Closing its standard input ends it with
    its files finished."""

    def __init__(self, command: list[str], working_directory: str):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with host_dll_search_path():
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=working_directory,
                env=child_environment({"NO_COLOR": "1"}),
                creationflags=flags,
            )
        self.audio: queue.Queue = queue.Queue(maxsize=16)
        self.log: queue.SimpleQueue = queue.SimpleQueue()
        self._reading = threading.Event()
        self._reading.set()
        self._abandoned = False
        for target in (self._read_audio, self._read_log):
            threading.Thread(target=target, daemon=True).start()

    def _read_audio(self) -> None:
        stream = self._process.stdout
        while True:
            self._reading.wait()
            try:
                chunk = stream.read1(1 << 16)
            except (OSError, ValueError):
                chunk = b""
            if not chunk:
                break
            while not self._abandoned:
                try:
                    self.audio.put(chunk, timeout=0.2)
                    break
                except queue.Full:
                    continue
        self.audio.put(None)

    def _read_log(self) -> None:
        for raw in self._process.stderr:
            self.log.put(raw.decode("utf-8", "replace"))

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._reading.clear()
        else:
            self._reading.set()

    def stop(self) -> None:
        try:
            self._process.stdin.close()
        except OSError:
            pass
        self._reading.set()

    def kill(self) -> None:
        self._abandoned = True
        self._reading.set()
        try:
            self._process.kill()
        except OSError:
            pass

    def exit_code(self) -> Optional[int]:
        return self._process.poll()


class WavStream:
    """Takes a WAV stream in pieces and gives back its samples."""

    def __init__(self):
        self._header = bytearray()
        self.sample_rate = 0
        self.frame_bytes = 0
        self.in_data = False

    def feed(self, chunk: bytes) -> bytes:
        if self.in_data:
            return chunk
        self._header += chunk
        header = self._header
        if len(header) < 12:
            return b""
        if header[8:12] != b"WAVE":
            raise ValueError("the decoder's audio stream is not WAV")
        position = 12
        while len(header) >= position + 8:
            tag = bytes(header[position:position + 4])
            size = struct.unpack_from("<I", header, position + 4)[0]
            body = position + 8
            if tag == b"data":
                self.in_data = True
                rest = bytes(header[body:])
                self._header = bytearray()
                return rest
            if len(header) < body + size:
                break
            if tag == b"fmt ":
                channels, self.sample_rate = struct.unpack_from("<HI", header, body + 2)
                bits = struct.unpack_from("<H", header, body + 14)[0]
                self.frame_bytes = channels * bits // 8
            position = body + size + (size & 1)
        return b""


class PreviewSpool:
    """Audio decoded and not yet played, in the order it was decoded. It
    waits in memory, or in a temporary file of `directory` when a whole
    decode may wait."""

    def __init__(self, directory: Optional[str] = None):
        self._file = None
        if directory is not None:
            try:
                self._file = tempfile.TemporaryFile(prefix="hifi_preview_", suffix=".tmp", dir=directory)
            except OSError:
                self._file = tempfile.TemporaryFile(prefix="hifi_preview_", suffix=".tmp")
        self._chunks: deque = deque()
        self._written = 0
        self._taken = 0

    def waiting(self) -> int:
        """Bytes written and not yet read."""
        return self._written - self._taken

    def write(self, data: bytes) -> None:
        if self._file is not None:
            self._file.seek(self._written)
            self._file.write(data)
        else:
            self._chunks.append(data)
        self._written += len(data)

    def read(self, size: int) -> bytes:
        """The next `size` bytes, or all that wait when they are fewer."""
        size = min(size, self.waiting())
        if size <= 0:
            return b""
        if self._file is not None:
            self._file.seek(self._taken)
            data = self._file.read(size)
        else:
            parts = []
            needed = size
            while needed:
                head = self._chunks[0]
                if len(head) <= needed:
                    parts.append(self._chunks.popleft())
                    needed -= len(head)
                else:
                    parts.append(head[:needed])
                    self._chunks[0] = head[needed:]
                    needed = 0
            data = b"".join(parts)
        self._taken += len(data)
        return data

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
        self._file = None
        self._chunks.clear()


def preview_speed(decoder_speed: float) -> float:
    """The fastest of PREVIEW_SPEEDS that is not faster than `decoder_speed`."""
    return max((speed for speed in PREVIEW_SPEEDS if speed <= decoder_speed), default=PREVIEW_SPEEDS[0])


class SpeedUp:
    """16-bit stereo audio played `speed` times as fast, its pitch raised as
    much: each frame put out is the mean of the frames it stands for. A speed
    of p/q takes p frames for every q put out; frames short of p wait for the
    next call."""

    def __init__(self) -> None:
        self._rest = b""

    def clear(self) -> None:
        self._rest = b""

    def convert(self, data: bytes, speed: float) -> bytes:
        data = self._rest + data
        if speed == 1.0:
            self._rest = b""
            return data
        ratio = Fraction(speed).limit_denominator(8)
        taken, put = ratio.numerator, ratio.denominator
        whole = len(data) // (4 * taken) * (4 * taken)
        self._rest = data[whole:]
        if not whole:
            return b""
        samples = array("h")
        samples.frombytes(data[:whole])
        if sys.byteorder == "big":
            samples.byteswap()
        blocks = whole // (4 * taken)
        out = array("h", bytes(4 * put * blocks))
        bounds = [index * taken // put for index in range(put + 1)]
        for channel in (0, 1):
            frames = samples[channel::2]
            for index in range(put):
                first, length = bounds[index], bounds[index + 1] - bounds[index]
                sums = map(sum, zip(*(frames[first + offset::taken] for offset in range(length))))
                out[2 * index + channel::2 * put] = array("h", [int(total / length) for total in sums])
        if sys.byteorder == "big":
            out.byteswap()
        return out.tobytes()


class AudioOutput:
    """The default audio output device, taking 16-bit stereo. `error` says
    why nothing plays when it could not be opened."""

    def __init__(self, sample_rate: int, parent):
        self.error = ""
        self._sink = None
        self._device = None
        if QAudioSink is None:
            self.error = f"PyQt6's QtMultimedia module could not be loaded ({AUDIO_IMPORT_ERROR})"
            return
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            self.error = "no audio output device was found"
            return
        audio_format = QAudioFormat()
        audio_format.setSampleRate(sample_rate)
        audio_format.setChannelCount(2)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        sink = QAudioSink(device, audio_format, parent)
        stream = sink.start()
        if stream is None or sink.error() != QAudio.Error.NoError:
            self.error = f"{device.description()} could not be opened"
            sink.stop()
            return
        self._sink = sink
        self._device = stream

    @staticmethod
    def unavailable_reason() -> str:
        """Why no output could be opened at all, or "" when one may be."""
        if QAudioSink is None:
            return f"PyQt6's QtMultimedia module could not be loaded ({AUDIO_IMPORT_ERROR})"
        if QMediaDevices.defaultAudioOutput().isNull():
            return "no audio output device was found"
        return ""

    def free_bytes(self) -> int:
        return self._sink.bytesFree() if self._sink is not None else 0

    def write(self, data: bytes) -> int:
        return max(0, self._device.write(data)) if self._device is not None else 0

    def playing(self) -> bool:
        """Whether audio written is still to be heard."""
        return self._sink is not None and self._sink.state() == QAudio.State.ActiveState

    def set_paused(self, paused: bool) -> None:
        if self._sink is None:
            return
        if paused:
            self._sink.suspend()
        else:
            self._sink.resume()

    def close(self) -> None:
        if self._sink is not None:
            self._sink.stop()
            self._sink.deleteLater()
        self._sink = None
        self._device = None


# ------------------------------------------------------------------ widgets


_arrow_directory: Optional[tempfile.TemporaryDirectory] = None


def _spinbox_arrow_path(direction: str, color: str = "#eeeeee") -> str:
    """An image of a spin box arrow for the style sheet, which cannot draw
    one. Needs a QApplication."""
    global _arrow_directory
    if _arrow_directory is None:
        _arrow_directory = tempfile.TemporaryDirectory(prefix="hifi_decode_")
    path = Path(_arrow_directory.name) / f"{direction}.png"
    if not path.is_file():
        width, height = 8, 5
        pixmap = QPixmap(width, height)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        if direction == "up":
            points = [QPoint(0, height), QPoint(width, height), QPoint(width // 2, 0)]
        else:
            points = [QPoint(0, 0), QPoint(width, 0), QPoint(width // 2, height)]
        painter.drawPolygon(QPolygon(points))
        painter.end()
        pixmap.save(str(path), "PNG")
    return path.as_posix()


_transport_icons: dict[tuple[str, str], QIcon] = {}


def _transport_icon(shape: str, color: str) -> QIcon:
    """The mark of "play", "pause" or "stop", drawn: a font's glyphs for
    them are of no common size. Needs a QApplication."""
    icon = _transport_icons.get((shape, color))
    if icon is None:
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        if shape == "play":
            painter.drawPolygon(QPolygon([QPoint(10, 4), QPoint(58, 32), QPoint(10, 60)]))
        elif shape == "pause":
            painter.drawRect(9, 6, 17, 52)
            painter.drawRect(38, 6, 17, 52)
        else:
            painter.drawRect(8, 8, 48, 48)
        painter.end()
        icon = _transport_icons[(shape, color)] = QIcon(pixmap)
    return icon


# The window's own ground. A panel shows the ground of the window it is in.
WINDOW_GROUND_STYLE = """
    QMainWindow {
        background-color: #333;
        color: #eee;
    }
"""
SECTION_TITLE_STYLE = "padding: 1px 0px;"

WINDOW_STYLE = """
    QMessageBox, QInputDialog {
        background-color: #333;
        color: #eee;
    }
    QDial, QLineEdit, QComboBox, QPushButton, QSpinBox {
        background-color: #555;
        color: #eee;
        border: 1px solid #777;
    }
    QLineEdit:disabled, QComboBox:disabled, QPushButton:disabled, QSpinBox:disabled {
        color: #999;
        border: 1px solid #5a5a5a;
    }
    QMessageBox QPushButton, QInputDialog QPushButton {
        min-width: 64px;
        min-height: 18px;
        padding: 2px 10px;
    }
    QCheckBox {
        color: #eee;
    }
    QCheckBox:disabled {
        color: #999;
    }
    QDial {
        min-width: 50px;
        max-width: 50px;
        min-height: 50px;
        max-height: 50px;
    }
    QComboBox::drop-down {
        border: none;
    }
    QComboBox::item {
        background-color: #555;
        color: #eee;
    }
    QSpinBox::up-button, QSpinBox::down-button {
        background-color: #666;
        border: 1px solid #777;
        width: 14px;
    }
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {
        background-color: #777;
    }
    QSpinBox::up-arrow {
        image: url(__UP_ARROW__);
        width: 8px;
        height: 5px;
    }
    QSpinBox::down-arrow {
        image: url(__DOWN_ARROW__);
        width: 8px;
        height: 5px;
    }
    QLabel {
        color: #eee;
    }
    QLabel:disabled {
        color: #999;
    }
"""


class DialControl(QWidget):
    """A dial beside its label and a text box holding the exact value."""

    valueChanged = pyqtSignal(float)

    def __init__(
        self,
        label_text: str,
        scale: float = 1.0,
        min_value: float = 0.0,
        max_value: float = 1.0,
        scroll_step: int = 1,
        width: Optional[int] = None,
    ):
        super().__init__()
        self.label_text = label_text
        self.scale = scale

        self.label = QLabel(label_text)
        self.textbox = QLineEdit()
        validator = QDoubleValidator(self.textbox)
        validator.setLocale(QLocale.c())
        self.textbox.setValidator(validator)
        characters = max(int(math.log10(scale)) + 1, 3) if width is None else width
        self.textbox.setFixedWidth(QFontMetrics(self.textbox.font()).horizontalAdvance("M" * characters) + 16)

        self.dial = QDial()
        self.dial.setRange(round(min_value * scale), round(max_value * scale))
        self.dial.setPageStep(1)
        self.dial.setSingleStep(scroll_step)

        label_and_textbox = QVBoxLayout()
        label_and_textbox.addWidget(self.label)
        label_and_textbox.addWidget(self.textbox)
        layout = QHBoxLayout(self)
        layout.addWidget(self.dial)
        layout.addLayout(label_and_textbox)

        self.dial.valueChanged.connect(self._on_dial_change)
        self.textbox.editingFinished.connect(self._on_textbox_change)

    def setValue(self, value: float) -> None:  # noqa: N802 (Qt naming)
        self.dial.blockSignals(True)
        self.dial.setValue(round(value * self.scale))
        self.dial.blockSignals(False)
        self.textbox.setText(f"{value:g}")
        self.valueChanged.emit(float(value))

    def value(self) -> float:
        """The text box's number. Raises ValueError naming the control when
        it holds none."""
        text = self.textbox.text().strip()
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"{self.label_text}: '{text}' is not a number.") from None
        if not math.isfinite(value):
            raise ValueError(f"{self.label_text}: '{text}' is not a number.")
        return value

    def setToolTip(self, text: str) -> None:  # noqa: N802 (Qt naming)
        self.dial.setToolTip(text)
        self.textbox.setToolTip(text)

    def _on_dial_change(self, position: int) -> None:
        value = position / self.scale
        self.textbox.setText(f"{value:g}")
        self.valueChanged.emit(value)

    def _on_textbox_change(self) -> None:
        try:
            value = self.value()
        except ValueError:
            return
        self.dial.blockSignals(True)
        self.dial.setValue(round(value * self.scale))
        self.dial.blockSignals(False)
        self.valueChanged.emit(value)


class CollapsibleSection(QWidget):
    """A titled group of controls that a click on its title folds away."""

    toggled = pyqtSignal()

    def __init__(self, label_text: str, default_collapsed: bool = False):
        super().__init__()
        self.default_collapsed = default_collapsed
        self._collapsed = False

        self.arrow = QLabel()
        self.arrow.setStyleSheet("border: none;")
        arrow_font = self.arrow.font()
        arrow_font.setBold(True)
        arrow_font.setPointSize(10)
        arrow_font.setStyleHint(QFont.StyleHint.Monospace)
        self.arrow.setFont(arrow_font)
        side = QFontMetrics(arrow_font).horizontalAdvance("▼") + 6
        self.arrow.setFixedSize(side, side)

        self.title = QLabel(label_text)
        self.title.setStyleSheet(SECTION_TITLE_STYLE)
        title_font = self.title.font()
        title_font.setItalic(True)
        self.title.setFont(title_font)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        line.setStyleSheet("color: #666;")
        line.setFixedHeight(2)

        self.header = QWidget()
        header_layout = QGridLayout(self.header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(0)
        centred = Qt.AlignmentFlag.AlignVCenter
        header_layout.addWidget(self.arrow, 0, 0, alignment=centred)
        header_layout.addWidget(self.title, 0, 1, alignment=centred)
        header_layout.addWidget(line, 0, 2, alignment=centred)
        header_layout.setColumnStretch(2, 1)
        self.header.mousePressEvent = lambda _event: self.set_collapsed(not self._collapsed)

        self.body = QFrame()
        self.body.setFrameShape(QFrame.Shape.NoFrame)
        self.body.setObjectName("LabeledFrame")
        self.body.setStyleSheet("QFrame#LabeledFrame { border: 1px solid #aaa; border-radius: 15px; }")
        self.inner_layout = QVBoxLayout(self.body)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        layout.addWidget(self.header)
        layout.addWidget(self.body)
        self.arrow.setText("▼")

    def collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self.body.setVisible(not collapsed)
        self.arrow.setText("▶" if collapsed else "▼")
        self.updateGeometry()
        self.toggled.emit()


def _labelled_row(label_text: str, widget: QWidget) -> tuple[QHBoxLayout, QLabel]:
    row = QHBoxLayout()
    label = QLabel(label_text)
    row.addWidget(label)
    row.addWidget(widget)
    return row, label


# --------------------------------------------------------------------- plot


def _shelf_response(n1: float, n0: float, d1: float, d0: float, rate_hz: float, hz: float) -> float:
    """Gain in dB at `hz` of the bilinear transform of
    `(n1 s + n0) / (d1 s + d0)` at `rate_hz`."""
    k = 2.0 * rate_hz
    scale = k * d1 + d0
    b0, b1, a1 = (k * n1 + n0) / scale, (n0 - k * n1) / scale, (d0 - k * d1) / scale
    delay = cmath.exp(-2j * math.pi * hz / rate_hz)
    magnitude = abs((b0 + b1 * delay) / (1.0 + a1 * delay))
    return 20.0 * math.log10(max(magnitude, 1e-12))


def low_shelf_db(low_tau: float, high_tau: float, rate_hz: float, hz: float) -> float:
    """The de-emphasis shape: unity gain at DC falling to `high_tau / low_tau`."""
    return _shelf_response(high_tau, 1.0, low_tau, 1.0, rate_hz, hz)


def high_shelf_db(low_tau: float, high_tau: float, rate_hz: float, hz: float) -> float:
    """The expander's weighting shape: unity gain at high frequencies falling
    to `high_tau / low_tau` below."""
    return _shelf_response(high_tau, high_tau / low_tau, high_tau, 1.0, rate_hz, hz)


class PlotWindow(QWidget):
    """The responses of the expander's weighting filter and the two
    de-emphasis filters, as the controls set them."""

    DB_RANGE = (-20.0, 3.0)
    MIN_HZ = 1.0
    POINTS = 400

    def __init__(self, title: str, settings: Callable[[], HifiSettings]):
        super().__init__()
        self.setWindowTitle(title)
        self.resize(760, 480)
        self._settings = settings
        self._curves: list = []
        self._max_hz = DEFAULT_AUDIO_RATE / 2
        self._message = ""

    def update_plot(self) -> None:
        self._curves = []
        self._message = ""
        try:
            values = self._settings()
        except ValueError as error:
            self._message = str(error)
            self.update()
            return
        rate = float(values.audio_rate)
        self._max_hz = rate / 2
        for label, color, shape, low_tau, high_tau in (
            ("Sideband", "#44cc44", high_shelf_db, values.expander_weighting_low_tau, values.expander_weighting_high_tau),
            ("Deemphasis", "#ff5555", low_shelf_db, values.deemphasis_low_tau, values.deemphasis_high_tau),
            ("NR Deemphasis", "#66aaff", low_shelf_db, values.nr_deemphasis_low_tau, values.nr_deemphasis_high_tau),
        ):
            if low_tau <= 0.0 or high_tau <= 0.0:
                self._message = f"{label}: the time constants must be above 0."
                continue
            span = math.log10(self._max_hz / self.MIN_HZ)
            points = []
            for index in range(self.POINTS):
                hz = self.MIN_HZ * 10 ** (span * index / (self.POINTS - 1))
                points.append((hz, shape(low_tau, high_tau, rate, min(hz, self._max_hz * 0.9999))))
            corners = [1.0 / (2.0 * math.pi * tau) for tau in (low_tau, high_tau)]
            centre = math.sqrt(corners[0] * corners[1])
            marks = [(hz, shape(low_tau, high_tau, rate, hz)) for hz in (corners[0], centre, corners[1]) if hz < self._max_hz]
            self._curves.append((label, QColor(color), points, marks, (corners[0], centre, corners[1])))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#222"))
        metrics = painter.fontMetrics()
        left, right, top, bottom = 56, 16, 14, 40
        area = QRectF(left, top, max(10, self.width() - left - right), max(10, self.height() - top - bottom))
        low_db, high_db = self.DB_RANGE
        span = math.log10(self._max_hz / self.MIN_HZ)

        def x_of(hz: float) -> float:
            return area.left() + area.width() * math.log10(max(hz, self.MIN_HZ) / self.MIN_HZ) / span

        def y_of(db: float) -> float:
            clamped = min(max(db, low_db), high_db)
            return area.bottom() - area.height() * (clamped - low_db) / (high_db - low_db)

        decade = self.MIN_HZ
        while decade <= self._max_hz:
            for step in range(1, 10):
                hz = decade * step
                if hz > self._max_hz:
                    break
                painter.setPen(QPen(QColor("#555" if step == 1 else "#383838"), 1))
                painter.drawLine(QPointF(x_of(hz), area.top()), QPointF(x_of(hz), area.bottom()))
                if step == 1:
                    text = f"{hz / 1000:g}k" if hz >= 1000 else f"{hz:g}"
                    painter.setPen(QColor("#ccc"))
                    painter.drawText(
                        QRectF(x_of(hz) - 30, area.bottom() + 4, 60, metrics.height()),
                        Qt.AlignmentFlag.AlignHCenter,
                        text,
                    )
            decade *= 10
        db = math.ceil(low_db / 5) * 5
        while db <= high_db:
            painter.setPen(QPen(QColor("#777" if db == 0 else "#444"), 1))
            painter.drawLine(QPointF(area.left(), y_of(db)), QPointF(area.right(), y_of(db)))
            painter.setPen(QColor("#ccc"))
            painter.drawText(
                QRectF(0, y_of(db) - metrics.height() / 2, left - 6, metrics.height()),
                Qt.AlignmentFlag.AlignRight,
                f"{db:g}",
            )
            db += 5
        painter.setPen(QPen(QColor("#888"), 1))
        painter.drawRect(area)
        painter.setPen(QColor("#ccc"))
        painter.drawText(
            QRectF(area.left(), self.height() - metrics.height() - 4, area.width(), metrics.height()),
            Qt.AlignmentFlag.AlignHCenter,
            "Frequency [Hz]",
        )
        painter.save()
        painter.translate(12, area.center().y())
        painter.rotate(-90)
        painter.drawText(
            QRectF(-area.height() / 2, -metrics.height() / 2, area.height(), metrics.height()),
            Qt.AlignmentFlag.AlignHCenter,
            "Amplitude [dB]",
        )
        painter.restore()

        painter.setClipRect(area)
        for _label, color, points, marks, _corners in self._curves:
            path = QPainterPath()
            for index, (hz, db) in enumerate(points):
                point = QPointF(x_of(hz), y_of(db))
                if index == 0:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            for index, (hz, db) in enumerate(marks):
                centre = QPointF(x_of(hz), y_of(db))
                if len(marks) == 3 and index == 1:
                    painter.setBrush(color)
                    painter.drawEllipse(centre, 3.5, 3.5)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                else:
                    painter.drawLine(QPointF(centre.x(), centre.y() - 8), QPointF(centre.x(), centre.y() + 8))
        painter.setClipping(False)

        lines = [
            (color, f"{label}  ({corners[0]:.0f} Hz, {corners[1]:.0f} Hz, {corners[2]:.0f} Hz)")
            for label, color, _points, _marks, corners in self._curves
        ]
        if self._message:
            lines.append((QColor("#ffcc66"), self._message))
        if lines:
            row = metrics.height() + 4
            width = max(metrics.horizontalAdvance(text) for _color, text in lines) + 44
            box = QRectF(area.left() + 10, area.bottom() - 10 - row * len(lines) - 8, width, row * len(lines) + 8)
            painter.setPen(QPen(QColor("#666"), 1))
            painter.setBrush(QColor(34, 34, 34, 230))
            painter.drawRect(box)
            for index, (color, text) in enumerate(lines):
                y = box.top() + 4 + row * index
                painter.setPen(QPen(color, 2))
                painter.drawLine(QPointF(box.left() + 8, y + row / 2), QPointF(box.left() + 30, y + row / 2))
                painter.setPen(QColor("#eee"))
                painter.drawText(QRectF(box.left() + 36, y, width - 40, row), Qt.AlignmentFlag.AlignVCenter, text)
        painter.end()


# ------------------------------------------------------------------- window


class HifiDecodeWindow(QMainWindow):
    """The HiFi-Decode window. `level` gives the build of tape-decode to run.

    `embedded` makes it a panel of another window, which names the capture
    and has the buttons that start, pause and stop the decode: the panel has
    no input file row, no transport buttons and no preview, takes the size it
    is given, scrolls its sections between the output file and the status
    line, and reports how a decode ended instead of showing a notice."""

    # The transport state: what the buttons show.
    transportChanged = pyqtSignal(int)
    # The command of a decode that started.
    decodeStarted = pyqtSignal(list)
    # A line of the decoder's log: its level ("" when it states none) and text.
    logLine = pyqtSignal(str, str)
    # The status line changed.
    statusChanged = pyqtSignal(str)
    # A decode ended: whether as asked (finished or stopped), and the failure's reason.
    decodeEnded = pyqtSignal(bool, str)

    def __init__(
        self,
        input_file: str = "",
        level: Callable[[], str] = lambda: MICROARCH_AUTO,
        title: str = "HiFi Decode",
        embedded: bool = False,
    ):
        super().__init__()
        self._level = level
        self._embedded = embedded
        self._transport_state = STOP_STATE
        self._sections: list[CollapsibleSection] = []
        self._standard_carriers: dict = {}
        self._input_rate_mhz = 40.0
        self._last_input_path = ""
        self._input_formats: dict = {}
        # Whether the output file was named by hand since the capture was set.
        self.output_chosen = False

        # The decode in progress.
        self._process: Optional[DecodeProcess] = None
        self._run_preview = False
        self._run_to_file = True
        # Whether the preview holds the decoder to what has been heard
        # (Preview only).
        self._run_held = False
        # Whether the preview plays as fast as the decoder (Preview real-time),
        # at what speed, the decoder's latest speed, and (time, seconds
        # decoded) at each arrival of audio.
        self._run_fast = False
        self._play_speed = 1.0
        self._decoder_speed = 0.0
        self._speed_up = SpeedUp()
        self._decoded_history: deque = deque()
        self._run_input = ""
        self._run_output = ""
        self._stop_requested = False
        self._stop_deadline = 0.0
        self._paused = False
        self._audio_ended = False
        # Set once the decoder has ended by itself: its speed over the decode.
        self._decode_speed: Optional[float] = None
        self._wav = WavStream()
        self._audio_bytes = 0
        self._frames = 0
        self._total_seconds: Optional[float] = None
        self._started = 0.0
        self._paused_seconds = 0.0
        self._pause_started = 0.0
        self._log_lines: list[tuple[str, str]] = []
        self._phase = ""
        self._output: Optional[AudioOutput] = None
        self._output_note = ""
        self._spool: Optional[PreviewSpool] = None
        self._unplayed = b""
        self._played_bytes = 0
        self._buffering = False
        self._played_deadline = 0.0
        self._last_status = 0.0

        self.setWindowTitle(title)
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.central_widget = QWidget(self)
        self.setCentralWidget(self.central_widget)
        self.central_widget.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        self.main_layout = QVBoxLayout(self.central_widget)
        self.main_layout.setContentsMargins(4, 4, 4, 4)
        self.main_layout.setSpacing(2)

        self._build_file_rows()
        sections_layout = self.main_layout
        if embedded:
            holder = QWidget()
            sections_layout = QVBoxLayout(holder)
            sections_layout.setContentsMargins(0, 0, 0, 0)
            sections_layout.setSpacing(2)
            self.sections_area = QScrollArea(self)
            self.sections_area.setWidgetResizable(True)
            self.sections_area.setFrameShape(QFrame.Shape.NoFrame)
            self.sections_area.setWidget(holder)
            # Set after the holder is the area's widget, which fills it by default.
            holder.setAutoFillBackground(False)
            self.sections_area.viewport().setAutoFillBackground(False)
            self.main_layout.addWidget(self.sections_area, 1)
        for build in (
            self._build_input_options_section,
            self._build_format_options_section,
            self._build_expander_deemphasis_section,
            self._build_noise_reduction_section,
            self._build_audio_options_section,
        ):
            for section in build():
                self._sections.append(section)
                sections_layout.addWidget(section)
                section.toggled.connect(lambda: self.resize_window("v"))
        # The buttons by the state they stand for, with their lit colour and mark.
        self._transport_buttons: dict = {}
        if embedded:
            sections_layout.addStretch(1)
        else:
            # The transport row stands clear of the section above it.
            self.main_layout.addSpacing(TRANSPORT_GAP)
            self.main_layout.addLayout(self._build_transport_controls())
        self.main_layout.addSpacing(2)
        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.status_label.setFixedHeight(self.status_label.fontMetrics().height() + 4)
        self.main_layout.addWidget(self.status_label)
        self._build_plot_window()

        self.setStyleSheet(
            ("" if embedded else WINDOW_GROUND_STYLE)
            + WINDOW_STYLE.replace("__UP_ARROW__", _spinbox_arrow_path("up")).replace(
                "__DOWN_ARROW__", _spinbox_arrow_path("down")
            )
        )
        self._show_transport(STOP_STATE)
        if not embedded:
            self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowMaximizeButtonHint)
            self.setAcceptDrops(True)

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MILLISECONDS)
        self._timer.timeout.connect(self._poll)

        self._set_defaults()
        # The width is fixed with every section open, then the sections that
        # start folded are folded.
        self.resize_window()
        for section in self._sections:
            section.set_collapsed(section.default_collapsed)
        if embedded:
            # The sections as they start are shown whole; opening more scrolls.
            self.sections_area.setMinimumHeight(self.sections_area.widget().sizeHint().height())
        if input_file:
            self.set_input_file(input_file)
        self._set_status(
            "Start decodes the capture's audio to the output file."
            if embedded
            else "Select a capture, then Play to decode it or Preview to listen while it decodes."
        )

    # -------------------------------------------------------------- layout

    def resize_window(self, axis: str = "hv") -> None:
        """Fix the window at the size its contents need. A panel takes the
        size its place gives it."""
        if self._embedded:
            return
        self.main_layout.activate()
        self.layout().invalidate()
        if "h" in axis:
            self.setFixedWidth(max(320, self.minimumSizeHint().width()))
        if "v" in axis:
            self.setFixedHeight(self.minimumSizeHint().height())

    def _build_file_rows(self) -> None:
        self.file_input_label = QLabel("Input file")
        self.file_input_textbox = QLineEdit(self)
        self.file_input_textbox.setPlaceholderText("Select, type or drag & drop the RF capture file here")
        self.file_input_textbox.setToolTip(
            "The RF capture. Its sample format is found by itself: FLAC by its content, else by the\n"
            "extension (.u8 .r8 .s8 .s16 .u16 .r16 .f32), else unsigned 8-bit."
        )
        # A drop anywhere on the window sets the capture, also on this box.
        self.file_input_textbox.setAcceptDrops(False)
        self.file_input_textbox.editingFinished.connect(self._on_input_editing_finished)
        self.file_input_button = QPushButton("Browse", self)
        self.file_input_button.clicked.connect(self._on_file_input_button_clicked)

        self.file_output_label = QLabel("Output file")
        self.file_output_textbox = QLineEdit(self)
        self.file_output_textbox.setToolTip(
            "The audio file: FLAC 24-bit, or WAV 16-bit when the name ends in .wav.\n"
            "The dual mono modes write _channel_1 and _channel_2 files."
        )
        self.file_output_textbox.textEdited.connect(self._on_output_chosen)
        self.file_output_button = QPushButton("Browse", self)
        self.file_output_button.clicked.connect(self._on_file_output_button_clicked)

        row_height = max(20, self.file_input_textbox.sizeHint().height() - 2)
        button_width = self.file_input_button.sizeHint().width()
        label_width = max(self.file_input_label.sizeHint().width(), self.file_output_label.sizeHint().width())
        for label, textbox, button in (
            (self.file_input_label, self.file_input_textbox, self.file_input_button),
            (self.file_output_label, self.file_output_textbox, self.file_output_button),
        ):
            label.setFixedWidth(label_width)
            textbox.setFixedHeight(row_height)
            button.setFixedSize(button_width, row_height)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            row.addWidget(label)
            row.addWidget(textbox, 1)
            row.addWidget(button)
            self.main_layout.addLayout(row)
        if self._embedded:
            for widget in (self.file_input_label, self.file_input_textbox, self.file_input_button):
                widget.hide()

    def _on_output_chosen(self) -> None:
        self.output_chosen = True

    def _build_transport_controls(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.preview_button = QPushButton("Preview", self)
        self.play_button = QPushButton(self)
        self.pause_button = QPushButton(self)
        self.stop_button = QPushButton(self)
        self.play_button.setAccessibleName("Play")
        self.pause_button.setAccessibleName("Pause")
        self.stop_button.setAccessibleName("Stop")
        self.preview_button.setToolTip("Decode and play the audio as it decodes, as Preview Mode sets.")
        self.play_button.setToolTip("Play: decode to the output file.")
        self.pause_button.setToolTip("Pause: hold the decode. Play or Preview carries on.")
        self.stop_button.setToolTip("Stop: end the decode. The output file keeps the audio decoded so far.")
        buttons = (self.preview_button, self.play_button, self.pause_button, self.stop_button)
        height = max(21, min(self.preview_button.sizeHint().height(), self.fontMetrics().height() + 9))
        mark = height - 10
        for button in buttons:
            button.setFixedHeight(height)
            button.setIconSize(QSize(mark, mark))
            layout.addWidget(button)
        self.preview_button.clicked.connect(self.on_preview_clicked)
        self.play_button.clicked.connect(self.on_play_clicked)
        self.pause_button.clicked.connect(self.on_pause_clicked)
        self.stop_button.clicked.connect(self.on_stop_clicked)
        self._transport_buttons = {
            PREVIEW_STATE: (self.preview_button, "#0f0", ""),
            PLAY_STATE: (self.play_button, "#0f0", "play"),
            PAUSE_STATE: (self.pause_button, "#eee", "pause"),
            STOP_STATE: (self.stop_button, "#eee", "stop"),
        }
        return layout

    def _build_input_options_section(self) -> list[CollapsibleSection]:
        section = CollapsibleSection("Input Options")

        self.input_samplerate_combo = QComboBox(self)
        self.input_samplerate_combo.addItems([label for label, _rate in INPUT_RATES] + [INPUT_RATE_OTHER])
        self.input_samplerate_combo.setCurrentIndex(-1)
        self.input_samplerate_combo.setToolTip(
            "The capture's RF sample rate. A FLAC capture's own rate is taken from its header."
        )
        self.input_samplerate_combo.activated.connect(self._on_input_samplerate_activated)
        row, _label = _labelled_row("Input Sample Rate (MHz)", self.input_samplerate_combo)
        section.inner_layout.addLayout(row)

        cpus = os.cpu_count() or 1
        self.threads_spinbox = QSpinBox(self)
        self.threads_spinbox.setRange(1, 256)
        self.threads_spinbox.setValue(cpus)
        self.threads_spinbox.setToolTip(
            f"Number of CPU threads to use for decoding ({cpus} available on this machine)"
        )
        row, _label = _labelled_row("Decode Threads", self.threads_spinbox)
        section.inner_layout.addLayout(row)
        return [section]

    def _build_format_options_section(self) -> list[CollapsibleSection]:
        section = CollapsibleSection("Format Options")

        self.standard_combo = QComboBox(self)
        self.standard_combo.addItems(STANDARDS)
        self.standard_combo.currentIndexChanged.connect(self._on_standard_change)
        row, _label = _labelled_row("Standard", self.standard_combo)
        section.inner_layout.addLayout(row)

        self.format_combo = QComboBox(self)
        self.format_combo.addItems(list(FORMATS))
        self.format_combo.setToolTip(FORMAT_TIP)
        self.format_combo.currentIndexChanged.connect(self._on_format_change)
        row, _label = _labelled_row("Format", self.format_combo)
        section.inner_layout.addLayout(row)

        advanced = CollapsibleSection("Advanced Format Options", default_collapsed=True)
        self.automatic_fine_tuning_checkbox = QCheckBox("Automatic fine tuning")
        advanced.inner_layout.addWidget(self.automatic_fine_tuning_checkbox)
        self.bias_guess_checkbox = QCheckBox("Bias Guess")
        advanced.inner_layout.addWidget(self.bias_guess_checkbox)

        def carrier_spinbox(label_text: str, low: int, high: int, step: int) -> tuple[QSpinBox, QLabel]:
            spinbox = QSpinBox(self)
            spinbox.setGroupSeparatorShown(True)
            spinbox.setRange(low, high)
            spinbox.setSingleStep(step)
            row, label = _labelled_row(label_text, spinbox)
            advanced.inner_layout.addLayout(row)
            return spinbox, label

        self.afe_left_carrier_spinbox, self.afe_left_carrier_label = carrier_spinbox(
            "Left Carrier (Hz)", 1_000_000, 10_000_000, 100
        )
        self.afe_left_carrier_deviation_spinbox, _label = carrier_spinbox(
            "Left Carrier Deviation (Hz)", 10_000, 1_000_000, 10
        )
        self.afe_right_carrier_spinbox, self.afe_right_carrier_label = carrier_spinbox(
            "Right Carrier (Hz)", 1_000_000, 10_000_000, 100
        )
        self.afe_right_carrier_deviation_spinbox, _label = carrier_spinbox(
            "Right Carrier Deviation (Hz)", 10_000, 1_000_000, 10
        )
        for spinbox in (self.afe_left_carrier_deviation_spinbox, self.afe_right_carrier_deviation_spinbox):
            spinbox.setToolTip("Maximum frequency offset + or - from the center frequency")
        return [section, advanced]

    def _build_expander_deemphasis_section(self) -> list[CollapsibleSection]:
        expander = CollapsibleSection("Expander Controls", default_collapsed=True)
        self.enable_expander_checkbox = QCheckBox("Enabled")
        self.enable_expander_checkbox.setToolTip("Unticked leaves the audio compressed (--no-expander).")
        expander.inner_layout.addWidget(self.enable_expander_checkbox)

        self.expander_env_detection_combo = QComboBox(self)
        self.expander_env_detection_combo.addItems([label for label, _value in ENVELOPE_DETECTIONS])
        row, self.expander_env_detection_label = _labelled_row(
            "Envelope Detection Method", self.expander_env_detection_combo
        )
        expander.inner_layout.addLayout(row)

        dials = QHBoxLayout()
        self.expander_gain_dial_control = DialControl("Gain (db)", 1, 0, 60, width=2)
        self.expander_ratio_dial_control = DialControl("Ratio", 10, 1, 10, width=2)
        self.expander_attack_tau_dial_control = DialControl("Attack (τ)", 1e4, 1e-3, 1e-2, width=4)
        self.expander_hold_tau_dial_control = DialControl("Hold (τ)", 1e4, 0, 2e-2, width=4)
        self.expander_release_tau_dial_control = DialControl("Release (τ)", 1e3, 1e-2, 1e-1, width=4)
        self._expander_dials = (
            self.expander_gain_dial_control,
            self.expander_ratio_dial_control,
            self.expander_attack_tau_dial_control,
            self.expander_hold_tau_dial_control,
            self.expander_release_tau_dial_control,
        )
        for control in self._expander_dials:
            dials.addWidget(control)
        expander.inner_layout.addLayout(dials)

        sideband = CollapsibleSection("Expander Sideband Input (High-Pass Shelf Filter)", default_collapsed=True)
        weighting = QHBoxLayout()
        self.expander_weighting_low_tau_dial_control = DialControl("Low Shelf (τ)", 1e6, 24e-6, 1e-3, width=5)
        self.expander_weighting_high_tau_dial_control = DialControl("High Shelf (τ)", 1e6, 1e-6, 240e-6, width=5)
        weighting.addWidget(self.expander_weighting_low_tau_dial_control)
        weighting.addWidget(self.expander_weighting_high_tau_dial_control)
        weighting.addStretch(1)
        plot_button = QPushButton("Plot")
        plot_button.clicked.connect(self.show_plot)
        weighting.addWidget(plot_button)
        sideband.inner_layout.addLayout(weighting)

        deemphasis = CollapsibleSection("Deemphasis (Low-Pass Shelf Filter)", default_collapsed=True)
        self.enable_deemphasis_checkbox = QCheckBox("Enabled")
        self.enable_deemphasis_checkbox.setToolTip("Unticked leaves the audio emphasised (--no-deemphasis).")
        deemphasis.inner_layout.addWidget(self.enable_deemphasis_checkbox)
        shelves = QHBoxLayout()
        self.deemphasis_low_tau_dial_control = DialControl("Low Shelf (τ)", 1e6, 20e-6, 1e-3, width=5)
        self.deemphasis_high_tau_dial_control = DialControl("High Shelf (τ)", 1e6, 1e-6, 56e-6, width=5)
        self.nr_deemphasis_low_tau_dial_control = DialControl("NR Low Shelf (τ)", 1e6, 56e-6, 1e-3, width=5)
        self.nr_deemphasis_high_tau_dial_control = DialControl("NR High Shelf (τ)", 1e6, 1e-6, 240e-6, width=5)
        self._shelf_dials = (
            self.expander_weighting_low_tau_dial_control,
            self.expander_weighting_high_tau_dial_control,
            self.deemphasis_low_tau_dial_control,
            self.deemphasis_high_tau_dial_control,
            self.nr_deemphasis_low_tau_dial_control,
            self.nr_deemphasis_high_tau_dial_control,
        )
        for control in self._shelf_dials[2:]:
            shelves.addWidget(control)
        plot_button = QPushButton("Plot")
        plot_button.clicked.connect(self.show_plot)
        shelves.addWidget(plot_button)
        deemphasis.inner_layout.addLayout(shelves)
        return [expander, sideband, deemphasis]

    def _build_noise_reduction_section(self) -> list[CollapsibleSection]:
        section = CollapsibleSection("Noise Reduction Options", default_collapsed=True)
        layout = QHBoxLayout()
        self.spectral_nr_amount_dial_control = DialControl("Spectral NR", 100, 0, 1)
        if not self._embedded:
            self.spectral_nr_amount_dial_control.setToolTip('Uses "0" in Preview Mode')

        checkboxes = QVBoxLayout()
        self.head_switching_interpolation_checkbox = QCheckBox("Head Switching Interpolation")
        checkboxes.addWidget(self.head_switching_interpolation_checkbox)
        self.doc_combo = QComboBox(self)
        self.doc_combo.addItems([label for label, _value in DROPOUT_MODES])
        self.doc_combo.setToolTip(
            "Full fills a dropout from the other channel, or mutes it where both are lost.\n"
            f"{FORMAT_8MM} dropouts are muted: a lost difference carrier leaves mono."
        )
        row, _label = _labelled_row("Dropout Compensation", self.doc_combo)
        checkboxes.addLayout(row)

        layout.addWidget(self.spectral_nr_amount_dial_control, 1)
        layout.addLayout(checkboxes, 1)
        section.inner_layout.addLayout(layout)
        return [section]

    def _build_audio_options_section(self) -> list[CollapsibleSection]:
        section = CollapsibleSection("Audio Options")
        gain_layout = QHBoxLayout()
        self.volume_dial_control = DialControl("Output Gain", 100, 0, 2)
        gain_layout.addWidget(self.volume_dial_control, 1)
        self.normalize_checkbox = QCheckBox("Normalize")
        self.normalize_checkbox.setToolTip("Raise the finished audio so its peak sits at full scale.")
        gain_layout.addWidget(self.normalize_checkbox, 1)
        section.inner_layout.addLayout(gain_layout)

        self.audio_mode_combo = QComboBox(self)
        self.audio_mode_combo.addItems([label for label, _value in AUDIO_MODES])
        row, _label = _labelled_row("Output Channel Mode", self.audio_mode_combo)
        section.inner_layout.addLayout(row)

        self.sample_rate_combo = QComboBox(self)
        self.sample_rate_combo.addItems(AUDIO_RATES)
        row, _label = _labelled_row("Output Sample Rate (Hz)", self.sample_rate_combo)
        section.inner_layout.addLayout(row)

        # A panel has no preview.
        self.preview_mode_combo: Optional[QComboBox] = None
        if self._embedded:
            return [section]
        self.preview_mode_combo = QComboBox(self)
        self.preview_mode_combo.addItems(PREVIEW_MODES)
        self.preview_mode_combo.setToolTip(
            "Every mode plays all of the audio.\n"
            "Preview with decode: decode to file at full speed + play at 1x from the start behind it\n"
            "  (the audio waits in a temporary file beside the output, about 10 MB a minute)\n"
            "Preview real-time: decode to file at full speed + play as fast as the decoder,\n"
            f"  {', '.join(f'{speed:g}' for speed in PREVIEW_SPEEDS)}x, the pitch rising with it\n"
            f"Preview only: play at 1x, the decoder held up to {PREVIEW_AHEAD_SECONDS:g} s ahead, no file output"
        )
        row, _label = _labelled_row("Preview Mode", self.preview_mode_combo)
        section.inner_layout.addLayout(row)
        return [section]

    def _build_plot_window(self) -> None:
        self.weighting_deemphasis_plot: Optional[PlotWindow] = None
        self._plot_update_timer = QTimer(self)
        self._plot_update_timer.setSingleShot(True)
        self._plot_update_timer.timeout.connect(self._update_visible_plot)
        for control in self._shelf_dials:
            control.valueChanged.connect(self._schedule_plot_update)
        self.sample_rate_combo.currentIndexChanged.connect(self._schedule_plot_update)

    def _schedule_plot_update(self) -> None:
        if self.weighting_deemphasis_plot is not None and self.weighting_deemphasis_plot.isVisible():
            self._plot_update_timer.start(50)

    def _update_visible_plot(self) -> None:
        if self.weighting_deemphasis_plot is not None and self.weighting_deemphasis_plot.isVisible():
            self.weighting_deemphasis_plot.update_plot()

    def show_plot(self) -> None:
        if self.weighting_deemphasis_plot is None:
            self.weighting_deemphasis_plot = PlotWindow("Weighting / Deemphasis", self.get_values)
            self.weighting_deemphasis_plot.setWindowIcon(self.windowIcon())
        geometry = self.geometry()
        self.weighting_deemphasis_plot.move(geometry.x() + geometry.width() + 20, geometry.y())
        self.weighting_deemphasis_plot.update_plot()
        self.weighting_deemphasis_plot.show()
        self.weighting_deemphasis_plot.raise_()

    # -------------------------------------------------------------- values

    @property
    def transport_state(self) -> int:
        return self._transport_state

    def _format(self) -> FormatStandard:
        return FORMATS[self.format_combo.currentText()]

    def _carriers(self, profile: Optional[str]) -> Optional[tuple]:
        """The two carriers of a profile in Hz, asked of tape-decode once."""
        if profile is None:
            return None
        if profile not in self._standard_carriers:
            carriers = None
            data = flattened_profile(profile, level=self._level())
            if data is not None:
                channels = data["decoder_params"].get("fm_audio_channels") or {}
                pair = (channels.get("channel_0_freq"), channels.get("channel_1_freq"))
                if all(isinstance(value, (int, float)) for value in pair):
                    carriers = pair
            self._standard_carriers[profile] = carriers
        return self._standard_carriers[profile]

    def _current_carriers(self) -> Optional[tuple]:
        return self._carriers(self._format().profiles.get(self.standard_combo.currentText()))

    def _set_defaults(self) -> None:
        """What the controls hold when the window opens: tape-decode's defaults."""
        self.set_input_sample_rate_mhz(40.0)
        self.enable_expander_checkbox.setChecked(True)
        self.enable_deemphasis_checkbox.setChecked(True)
        self.spectral_nr_amount_dial_control.setValue(0.0)
        self.head_switching_interpolation_checkbox.setChecked(True)
        self.volume_dial_control.setValue(1.0)
        self.sample_rate_combo.setCurrentText(str(DEFAULT_AUDIO_RATE))
        self._apply_format_standard(self.format_combo.currentText())

    def get_values(self) -> HifiSettings:
        """The controls' settings. Raises ValueError naming a control whose
        text box holds no number."""
        return HifiSettings(
            input_file=self.file_input_textbox.text().strip(),
            output_file=self.file_output_textbox.text().strip(),
            input_rate_mhz=self._input_rate_mhz,
            input_format=self._input_format(self.file_input_textbox.text().strip()),
            threads=self.threads_spinbox.value(),
            standard=self.standard_combo.currentText(),
            format=self.format_combo.currentText(),
            automatic_fine_tuning=self.automatic_fine_tuning_checkbox.isChecked(),
            bias_guess=self.bias_guess_checkbox.isChecked(),
            left_carrier_hz=self.afe_left_carrier_spinbox.value(),
            left_deviation_hz=self.afe_left_carrier_deviation_spinbox.value(),
            right_carrier_hz=self.afe_right_carrier_spinbox.value(),
            right_deviation_hz=self.afe_right_carrier_deviation_spinbox.value(),
            enable_expander=self.enable_expander_checkbox.isChecked(),
            expander_detection=ENVELOPE_DETECTIONS[self.expander_env_detection_combo.currentIndex()][1],
            expander_gain=self.expander_gain_dial_control.value(),
            expander_ratio=self.expander_ratio_dial_control.value(),
            expander_attack_tau=self.expander_attack_tau_dial_control.value(),
            expander_hold_tau=self.expander_hold_tau_dial_control.value(),
            expander_release_tau=self.expander_release_tau_dial_control.value(),
            expander_weighting_low_tau=self.expander_weighting_low_tau_dial_control.value(),
            expander_weighting_high_tau=self.expander_weighting_high_tau_dial_control.value(),
            enable_deemphasis=self.enable_deemphasis_checkbox.isChecked(),
            deemphasis_low_tau=self.deemphasis_low_tau_dial_control.value(),
            deemphasis_high_tau=self.deemphasis_high_tau_dial_control.value(),
            nr_deemphasis_low_tau=self.nr_deemphasis_low_tau_dial_control.value(),
            nr_deemphasis_high_tau=self.nr_deemphasis_high_tau_dial_control.value(),
            spectral_nr=self.spectral_nr_amount_dial_control.value(),
            head_switch_interpolation=self.head_switching_interpolation_checkbox.isChecked(),
            dropout=DROPOUT_MODES[self.doc_combo.currentIndex()][1],
            gain=self.volume_dial_control.value(),
            normalize=self.normalize_checkbox.isChecked(),
            audio_mode=AUDIO_MODES[self.audio_mode_combo.currentIndex()][1],
            audio_rate=int(self.sample_rate_combo.currentText()),
            preview_mode=(
                PREVIEW_WITH_DECODE if self.preview_mode_combo is None else self.preview_mode_combo.currentIndex()
            ),
        )

    def set_values(self, settings: HifiSettings) -> None:
        """Set the controls to `settings`: the format and standard first, as
        they set the controls after them to their own values."""
        self.file_input_textbox.setText(settings.input_file)
        self._last_input_path = settings.input_file
        self._input_formats.clear()
        self.file_output_textbox.setText(settings.output_file)
        self.output_chosen = True
        self.set_input_sample_rate_mhz(settings.input_rate_mhz)
        self.threads_spinbox.setValue(settings.threads)
        self.format_combo.setCurrentText(settings.format)
        self.standard_combo.setCurrentText(settings.standard)
        self.automatic_fine_tuning_checkbox.setChecked(settings.automatic_fine_tuning)
        self.bias_guess_checkbox.setChecked(settings.bias_guess)
        self.afe_left_carrier_spinbox.setValue(settings.left_carrier_hz)
        self.afe_left_carrier_deviation_spinbox.setValue(settings.left_deviation_hz)
        self.afe_right_carrier_spinbox.setValue(settings.right_carrier_hz)
        self.afe_right_carrier_deviation_spinbox.setValue(settings.right_deviation_hz)
        self.enable_expander_checkbox.setChecked(settings.enable_expander)
        self.expander_env_detection_combo.setCurrentIndex(
            [value for _label, value in ENVELOPE_DETECTIONS].index(settings.expander_detection)
        )
        for control, value in (
            (self.expander_gain_dial_control, settings.expander_gain),
            (self.expander_ratio_dial_control, settings.expander_ratio),
            (self.expander_attack_tau_dial_control, settings.expander_attack_tau),
            (self.expander_hold_tau_dial_control, settings.expander_hold_tau),
            (self.expander_release_tau_dial_control, settings.expander_release_tau),
            (self.expander_weighting_low_tau_dial_control, settings.expander_weighting_low_tau),
            (self.expander_weighting_high_tau_dial_control, settings.expander_weighting_high_tau),
            (self.deemphasis_low_tau_dial_control, settings.deemphasis_low_tau),
            (self.deemphasis_high_tau_dial_control, settings.deemphasis_high_tau),
            (self.nr_deemphasis_low_tau_dial_control, settings.nr_deemphasis_low_tau),
            (self.nr_deemphasis_high_tau_dial_control, settings.nr_deemphasis_high_tau),
            (self.spectral_nr_amount_dial_control, settings.spectral_nr),
            (self.volume_dial_control, settings.gain),
        ):
            control.setValue(value)
        self.enable_deemphasis_checkbox.setChecked(settings.enable_deemphasis)
        self.head_switching_interpolation_checkbox.setChecked(settings.head_switch_interpolation)
        self.doc_combo.setCurrentIndex([value for _label, value in DROPOUT_MODES].index(settings.dropout))
        self.normalize_checkbox.setChecked(settings.normalize)
        self.audio_mode_combo.setCurrentIndex([value for _label, value in AUDIO_MODES].index(settings.audio_mode))
        self.sample_rate_combo.setCurrentText(str(settings.audio_rate))

    def _input_format(self, path: str) -> str:
        """The capture's sample format, looked up once for a path."""
        if path not in self._input_formats:
            self._input_formats[path] = capture_input_format(path)
        return self._input_formats[path]

    def _apply_carriers(self) -> None:
        """Show the carriers and deviations of the format and standard."""
        fmt = self._format()
        carriers = self._current_carriers()
        if carriers is not None:
            self.afe_left_carrier_spinbox.setValue(round(carriers[0]))
            self.afe_right_carrier_spinbox.setValue(round(carriers[1]))
        self.afe_left_carrier_deviation_spinbox.setValue(fmt.deviations_hz[0])
        self.afe_right_carrier_deviation_spinbox.setValue(fmt.deviations_hz[1])
        self._apply_format_state()

    def _apply_format_standard(self, format_name: str) -> None:
        """Set the expander, de-emphasis and channel mode a format's standard gives."""
        fmt = FORMATS[format_name]
        self.expander_gain_dial_control.setValue(fmt.expander_gain)
        self.expander_ratio_dial_control.setValue(fmt.expander_ratio)
        self.expander_attack_tau_dial_control.setValue(fmt.expander_attack_tau)
        self.expander_hold_tau_dial_control.setValue(fmt.expander_hold_tau)
        self.expander_release_tau_dial_control.setValue(fmt.expander_release_tau)
        self.expander_weighting_low_tau_dial_control.setValue(fmt.expander_weighting_low_tau)
        self.expander_weighting_high_tau_dial_control.setValue(fmt.expander_weighting_high_tau)
        self.deemphasis_low_tau_dial_control.setValue(fmt.deemphasis_low_tau)
        self.deemphasis_high_tau_dial_control.setValue(fmt.deemphasis_high_tau)
        self.nr_deemphasis_low_tau_dial_control.setValue(fmt.nr_deemphasis_low_tau)
        self.nr_deemphasis_high_tau_dial_control.setValue(fmt.nr_deemphasis_high_tau)
        self.expander_env_detection_combo.setCurrentIndex(0)
        self.audio_mode_combo.setCurrentIndex([value for _label, value in AUDIO_MODES].index(fmt.audio_mode))
        self._apply_carriers()

    def _apply_format_state(self) -> None:
        """Enable what the format lets be set, and explain what it does not."""
        per_head = self._format().carriers_per_head
        carriers_known = self._current_carriers() is not None

        self.automatic_fine_tuning_checkbox.setEnabled(not per_head)
        self.bias_guess_checkbox.setEnabled(not per_head)
        if per_head:
            carrier_tip = f"{FORMAT_BETAMAX} HiFi has a carrier per head for each channel, set by the profile."
            self.automatic_fine_tuning_checkbox.setToolTip(carrier_tip)
            self.bias_guess_checkbox.setToolTip(carrier_tip)
        else:
            carrier_tip = "" if carriers_known else "tape-decode was not found, so the profile's carrier is not known."
            self.automatic_fine_tuning_checkbox.setToolTip(
                "Centre each half second's carrier filters on the carriers measured in it."
                + ("" if self._embedded else " Not used in Preview Mode.")
            )
            self.bias_guess_checkbox.setToolTip(
                "Measure the carrier frequencies over the capture's first ten seconds and decode around them."
            )
        for spinbox, label, side in (
            (self.afe_left_carrier_spinbox, self.afe_left_carrier_label, "Left"),
            (self.afe_right_carrier_spinbox, self.afe_right_carrier_label, "Right"),
        ):
            spinbox.setEnabled(not per_head and carriers_known)
            label.setEnabled(not per_head and carriers_known)
            spinbox.setToolTip(carrier_tip or f"{side} carrier center frequency")

        for control in (*self._expander_dials, *self._shelf_dials):
            control.setEnabled(not per_head)
            control.setToolTip(BETAMAX_FIXED_TIP if per_head else "")
        self.expander_env_detection_combo.setEnabled(not per_head)
        self.expander_env_detection_label.setEnabled(not per_head)
        self.expander_env_detection_combo.setToolTip(
            BETAMAX_FIXED_TIP
            if per_head
            else "Select the expander envelope detection method.\n"
            " Peak detection (JVC standard, IEC 60774-2),\n"
            " RMS detection (Some Panasonic and early VCRs)"
        )

        if per_head:
            self.sample_rate_combo.setCurrentText(str(BETAMAX_AUDIO_RATE))
            self.sample_rate_combo.setToolTip(f"{FORMAT_BETAMAX} HiFi decodes at {BETAMAX_AUDIO_RATE} Hz only.")
        else:
            self.sample_rate_combo.setToolTip(
                "" if self._embedded else f'Uses "{PREVIEW_AUDIO_RATE}" in Preview Mode'
            )
        self.sample_rate_combo.setEnabled(not per_head)

    def _on_standard_change(self) -> None:
        self._apply_carriers()

    def _on_format_change(self) -> None:
        fmt = self._format()
        if self.standard_combo.currentText() not in fmt.profiles:
            self.standard_combo.setCurrentText(next(iter(fmt.profiles)))
        self._apply_format_standard(self.format_combo.currentText())

    def set_input_sample_rate_mhz(self, mhz: float) -> None:
        """Set the RF sample rate, selecting its entry when it has one."""
        for index, (_label, rate) in enumerate(INPUT_RATES):
            if abs(rate - mhz) * 1e6 < 5000:
                self._input_rate_mhz = rate
                self.input_samplerate_combo.setCurrentIndex(index)
                return
        self._input_rate_mhz = mhz
        self.input_samplerate_combo.setPlaceholderText(f"{INPUT_RATE_OTHER} ({mhz:g})")
        self.input_samplerate_combo.setCurrentIndex(-1)

    def _on_input_samplerate_activated(self, index: int) -> None:
        if index < len(INPUT_RATES):
            self._input_rate_mhz = INPUT_RATES[index][1]
            return
        mhz, accepted = QInputDialog.getDouble(
            self, "Input Sample Rate", "MHz", self._input_rate_mhz, 0.1, 1000.0, 4
        )
        self.set_input_sample_rate_mhz(mhz if accepted else self._input_rate_mhz)

    # --------------------------------------------------------------- files

    def set_input_file(self, file_name: str) -> None:
        """Take a capture: name the output after it and set what its name and
        header state."""
        self.file_input_textbox.setText(file_name)
        self._last_input_path = file_name
        self._input_formats.clear()
        if not file_name:
            return
        root, _extension = os.path.splitext(file_name)
        self.file_output_textbox.setText(f"{root}{OUTPUT_FILE_SUFFIX}")
        self.output_chosen = False

        found = detect(file_name, [])
        header = flac_streaminfo(file_name) if self._input_format(file_name) == "flac" else None
        if header is not None and round(header[0] * 1000) in (44100, 48000):
            # RF FLAC states its rate in kHz; these two are audio rates.
            if self.isVisible():
                self.generic_message_box(
                    "Warning",
                    "WARNING: Current loaded file could be audio, not FM RF data!",
                    QMessageBox.Icon.Warning,
                )
        elif header is not None:
            self.set_input_sample_rate_mhz(header[0])
        elif found.frequency_mhz:
            try:
                self.set_input_sample_rate_mhz(float(found.frequency_mhz))
            except ValueError:
                pass

        fmt, standard = detect_format_and_standard(os.path.basename(file_name))
        if fmt is not None:
            self.format_combo.setCurrentText(fmt)
        if standard is not None and standard in self._format().profiles:
            self.standard_combo.setCurrentText(standard)

    def _on_input_editing_finished(self) -> None:
        text = self.file_input_textbox.text().strip()
        if text and text != self._last_input_path:
            self.set_input_file(text)

    @staticmethod
    def _dropped_file(mime_data) -> Optional[str]:
        if mime_data is None or not mime_data.hasUrls():
            return None
        for url in mime_data.urls():
            if url.isLocalFile() and os.path.isfile(url.toLocalFile()):
                return url.toLocalFile()
        return None

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._dropped_file(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    # Without this macOS stops offering the drop while the pointer moves.
    def dragMoveEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._dropped_file(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt override)
        path = self._dropped_file(event.mimeData())
        if path:
            self.set_input_file(path)
            event.acceptProposedAction()
        else:
            event.ignore()

    def _on_file_input_button_clicked(self) -> None:
        start = os.path.dirname(self.file_input_textbox.text())
        file_name, _filter = QFileDialog.getOpenFileName(
            self,
            "Open File",
            start if os.path.isdir(start) else "",
            "All Files (*);;FLAC (*.flac *.ldf)",
        )
        if file_name and os.path.exists(file_name):
            self.set_input_file(file_name)

    def _on_file_output_button_clicked(self) -> None:
        start = self.file_output_textbox.text()
        file_name, _filter = QFileDialog.getSaveFileName(
            self,
            "Save File",
            start if os.path.isdir(os.path.dirname(start)) else "",
            "All Files (*);;FLAC (*.flac);;WAV (*.wav)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if file_name and os.path.isdir(os.path.dirname(file_name)):
            self.file_output_textbox.setText(file_name)
            self.output_chosen = True

    # ----------------------------------------------------------- transport

    def _show_transport(self, state: int) -> None:
        """Take `state`, and light its button."""
        self._transport_state = state
        for of_state, (button, colour, mark) in self._transport_buttons.items():
            on = of_state == state
            if on:
                button.setStyleSheet(f"QPushButton {{ background-color: {colour}; color: #000; }}")
            else:
                button.setStyleSheet("QPushButton { background-color: #555; color: #eee; }")
            if mark:
                button.setIcon(_transport_icon(mark, "#000000" if on else "#eeeeee"))
        self.transportChanged.emit(state)

    def busy(self) -> bool:
        """Whether a decode is running, held or being ended."""
        return self._process is not None

    def paused(self) -> bool:
        return self._process is not None and self._paused

    def start_decode(self, confirm_overwrite: bool = True) -> bool:
        """Decode to the output file as Play does. False when nothing started."""
        if self._process is not None:
            return False
        self._start(preview=False, confirm_overwrite=confirm_overwrite)
        return self._process is not None

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)
        self.statusChanged.emit(text)

    def generic_message_box(
        self,
        title: str,
        message: str,
        icon: QMessageBox.Icon = QMessageBox.Icon.Information,
        details: str = "",
    ) -> None:
        box = QMessageBox(icon, title, message, parent=self)
        box.setDefaultButton(QMessageBox.StandardButton.Ok)
        if details:
            box.setDetailedText(details)
        box.exec()

    def _overwrite_box(self, existing: list[str]) -> QMessageBox:
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            "File Exists",
            "Overwrite existing file?" if len(existing) == 1 else "Overwrite existing files?",
            buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            parent=self,
        )
        # A name and its folder each on a line of their own: a path wrapped
        # as a sentence breaks inside the name.
        box.setInformativeText(
            "\n\n".join(f"{os.path.basename(path)}\nin {os.path.dirname(path)}" for path in existing)
        )
        for label in box.findChildren(QLabel):
            label.setWordWrap(False)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box

    def _confirm_overwrite(self, targets: list[str]) -> bool:
        existing = [target for target in targets if os.path.exists(target)]
        if not existing:
            return True
        return self._overwrite_box(existing).exec() == QMessageBox.StandardButton.Yes

    def on_play_clicked(self) -> None:
        self._start_or_resume(preview=False)

    def on_preview_clicked(self) -> None:
        self._start_or_resume(preview=True)

    def on_pause_clicked(self) -> None:
        if self._process is None or self._paused or self._stop_requested:
            return
        self._paused = True
        self._pause_started = time.monotonic()
        self._process.set_paused(True)
        if self._output is not None:
            self._output.set_paused(True)
        self._show_transport(PAUSE_STATE)
        self._update_status(force=True)

    def on_stop_clicked(self) -> None:
        if self._process is None:
            self._show_transport(STOP_STATE)
            return
        if self._stop_requested:
            return
        self._resume()
        self._stop_requested = True
        self._stop_deadline = time.monotonic() + STOP_GRACE_SECONDS
        self._process.stop()
        self._close_output()
        self._show_transport(STOP_STATE)
        self._set_status("Stopping: finishing the output file…" if self._run_to_file else "Stopping…")

    def _resume(self) -> None:
        if not self._paused:
            return
        self._paused = False
        self._paused_seconds += time.monotonic() - self._pause_started
        self._decoded_history.clear()
        self._process.set_paused(False)
        if self._output is not None:
            self._output.set_paused(False)

    def resume_decode(self) -> None:
        """Let a paused decode go on."""
        if self._process is not None and self._paused and not self._stop_requested:
            self._resume()
            self._show_transport(PREVIEW_STATE if self._run_preview else PLAY_STATE)
            self._update_status(force=True)

    def _start_or_resume(self, preview: bool) -> None:
        if self._process is not None:
            self.resume_decode()
            return
        self._start(preview)

    def _start(self, preview: bool, confirm_overwrite: bool = True) -> None:
        try:
            settings = self.get_values()
        except ValueError as error:
            self.generic_message_box("Invalid Value", str(error), QMessageBox.Icon.Critical)
            return
        to_file = writes_file(settings, preview)
        if settings.input_file:
            settings.input_file = os.path.abspath(os.path.expanduser(settings.input_file))
        if settings.output_file:
            settings.output_file = os.path.abspath(os.path.expanduser(settings.output_file))

        message = ""
        if not os.path.isfile(settings.input_file):
            message = f"Input file '{settings.input_file}' not found"
        elif to_file:
            directory = os.path.dirname(settings.output_file)
            if (
                not settings.output_file
                or os.path.isdir(settings.output_file)
                or not os.path.isdir(directory)
                or not os.access(directory, os.W_OK)
            ):
                message = f"Output file '{settings.output_file}' cannot be created nor overwritten"
            elif os.path.normcase(settings.output_file) == os.path.normcase(settings.input_file):
                message = "The output file is the input file"
        if message:
            self.generic_message_box("I/O Error", message, QMessageBox.Icon.Critical)
            return

        try:
            arguments = hifi_arguments(settings, self._current_carriers(), preview=preview)
        except ValueError as error:
            self.generic_message_box("Not Decoded", str(error), QMessageBox.Icon.Critical)
            return
        if not to_file:
            reason = AudioOutput.unavailable_reason()
            if reason:
                self.generic_message_box(
                    "Preview",
                    f"Preview playback is not available: {reason}.",
                    QMessageBox.Icon.Critical,
                )
                return
        elif confirm_overwrite and not self._confirm_overwrite(output_targets(settings)):
            return

        working_directory = os.path.dirname(settings.output_file if to_file else settings.input_file)
        try:
            command = build_tape_decode_command(arguments, level=self._level())
            process = DecodeProcess(command, working_directory)
        except (OSError, FileNotFoundError) as error:
            self.generic_message_box("Launch Failed", str(error), QMessageBox.Icon.Critical)
            return

        self._process = process
        self._run_preview = preview
        self._run_to_file = to_file
        self._run_held = preview and settings.preview_mode == PREVIEW_ONLY
        self._run_fast = preview and settings.preview_mode == PREVIEW_REAL_TIME
        self._play_speed = 1.0
        self._decoder_speed = 0.0
        self._speed_up.clear()
        self._decoded_history.clear()
        self._run_input = settings.input_file
        self._run_output = settings.output_file if to_file else ""
        self._stop_requested = False
        self._paused = False
        self._audio_ended = False
        self._decode_speed = None
        self._wav = WavStream()
        self._audio_bytes = 0
        self._frames = 0
        self._started = time.monotonic()
        self._paused_seconds = 0.0
        self._log_lines = []
        self._phase = ""
        self._output = None
        self._output_note = ""
        self._spool = None
        self._unplayed = b""
        self._played_bytes = 0
        self._buffering = True
        self._played_deadline = 0.0
        samples = input_sample_count(settings.input_file, settings.input_format)
        self._total_seconds = samples / (settings.input_rate_mhz * 1e6) if samples else None

        self.decodeStarted.emit(command)
        self._show_transport(PREVIEW_STATE if preview else PLAY_STATE)
        self._update_status(force=True)
        self._timer.start()

    # ------------------------------------------------------------ decoding

    def _elapsed(self) -> float:
        now = self._pause_started if self._paused else time.monotonic()
        return max(1e-9, now - self._started - self._paused_seconds)

    def _decoded_seconds(self) -> float:
        return self._frames / self._wav.sample_rate if self._wav.sample_rate else 0.0

    def _open_output(self, sample_rate: int) -> AudioOutput:
        return AudioOutput(sample_rate, self)

    def _close_output(self) -> None:
        if self._output is not None:
            self._output.close()
        self._output = None
        if self._spool is not None:
            self._spool.close()
        self._spool = None
        self._unplayed = b""

    def _audio_byte_rate(self) -> int:
        return self._wav.sample_rate * self._wav.frame_bytes

    def _played_seconds(self) -> float:
        rate = self._audio_byte_rate()
        return self._played_bytes / rate if rate else 0.0

    def _take_audio(self, chunk: bytes) -> None:
        samples = self._wav.feed(chunk)
        if not self._wav.in_data:
            return
        frame_bytes = self._wav.frame_bytes
        if frame_bytes == 0:
            raise ValueError("the decoder's audio stream states no sample format")
        self._audio_bytes += len(samples)
        self._frames = self._audio_bytes // frame_bytes
        if not self._run_preview or self._stop_requested:
            return
        if self._output is None and not self._output_note:
            output = self._open_output(self._wav.sample_rate)
            if output.error:
                self._output_note = f"Preview playback is not available: {output.error}."
            else:
                self._output = output
                # Audio a decode at full speed leaves unheard waits beside
                # the file it writes.
                self._spool = PreviewSpool(None if self._run_held else os.path.dirname(self._run_output))
        if self._spool is None:
            return
        try:
            self._spool.write(samples)
        except OSError as error:
            self._close_output()
            self._output_note = f"Preview playback stopped: {error}."

    def _decoder_held(self) -> bool:
        """Whether the preview has as much audio waiting as it decodes ahead."""
        return (
            self._run_held
            and self._spool is not None
            and self._spool.waiting() >= int(PREVIEW_AHEAD_SECONDS * self._audio_byte_rate())
        )

    def _feed_output(self) -> None:
        """Hand the audio device what it has room for. Playing waits for a
        start of audio, and again after the decoder fell behind."""
        output, spool = self._output, self._spool
        if output is None or spool is None or self._paused:
            return
        frame_bytes = self._wav.frame_bytes
        if self._buffering:
            wanted = PREVIEW_REFILL_SECONDS if self._played_bytes else PREVIEW_START_SECONDS
            short = spool.waiting() < int(wanted * self._play_speed * self._audio_byte_rate())
            # A held decoder sends no more: what waits is all there will be.
            if short and not self._audio_ended and not self._decoder_held():
                return
            self._buffering = False
        while True:
            if not self._unplayed:
                room = output.free_bytes() // frame_bytes
                taken = min(spool.waiting() // frame_bytes, math.ceil(room * self._play_speed)) * frame_bytes
                if room <= 0 or taken <= 0:
                    break
                data = spool.read(taken)
                self._played_bytes += len(data)
                self._unplayed = self._speed_up.convert(data, self._play_speed) if self._run_fast else data
                continue
            written = output.write(self._unplayed)
            if written <= 0:
                break
            self._unplayed = self._unplayed[written:]
        if not self._unplayed and spool.waiting() < frame_bytes and not self._audio_ended:
            self._buffering = True

    def _follow_decoder(self) -> None:
        """Preview real-time's playing speed: the decoder's latest speed,
        rounded down to one of PREVIEW_SPEEDS. It rises once the decoder is a
        margin faster and enough audio waits to play at the faster speed; it
        falls as soon as the decoder is slower or little audio waits."""
        now = time.monotonic()
        decoded = self._decoded_seconds()
        arrivals = self._decoded_history
        if not arrivals or decoded > arrivals[-1][1]:
            arrivals.append((now, decoded))
        while len(arrivals) > 2 and now - arrivals[1][0] > PREVIEW_SPEED_WINDOW_SECONDS:
            arrivals.popleft()
        span = arrivals[-1][0] - arrivals[0][0]
        rate = self._audio_byte_rate()
        if self._audio_ended or span < PREVIEW_SPEED_WINDOW_SECONDS / 4 or not rate or self._spool is None:
            return
        self._decoder_speed = (arrivals[-1][1] - arrivals[0][1]) / span
        waiting = self._spool.waiting() / rate
        faster = preview_speed(self._decoder_speed / PREVIEW_SPEED_MARGIN)
        if faster > self._play_speed and waiting >= PREVIEW_SPEED_LEAD_SECONDS * faster:
            self._play_speed = faster
        elif self._decoder_speed < self._play_speed:
            self._play_speed = preview_speed(self._decoder_speed)
        elif waiting < PREVIEW_SPEED_LOW_SECONDS * self._play_speed and not self._buffering:
            self._play_speed = preview_speed(self._play_speed - 0.01)

    def _poll(self) -> None:
        process = self._process
        if process is None:
            self._timer.stop()
            return
        while True:
            try:
                level, message = clean_log_line(process.log.get_nowait())
            except queue.Empty:
                break
            if message:
                self._log_lines.append((level, message))
                self.logLine.emit(level, message)
                if "normalizing" in message:
                    self._phase = "Normalizing…"

        if not self._paused:
            # Audio left in the decoder's pipe holds the decoder.
            while not self._audio_ended and not self._decoder_held():
                try:
                    chunk = process.audio.get_nowait()
                except queue.Empty:
                    break
                if chunk is None:
                    self._audio_ended = True
                    break
                try:
                    self._take_audio(chunk)
                except ValueError as error:
                    self._log_lines.append(("ERROR", str(error)))
                    self.logLine.emit("ERROR", str(error))
                    process.kill()
            if self._run_fast:
                self._follow_decoder()
            self._feed_output()

        if self._stop_requested and time.monotonic() > self._stop_deadline:
            process.kill()
        if self._audio_ended and process.exit_code() is not None:
            if self._decode_speed is None and not self._stop_requested:
                self._decode_speed = self._decoded_seconds() / self._elapsed()
            # A preview ends once its last audio has been heard.
            queued = self._spool is not None and (
                bool(self._unplayed) or self._spool.waiting() >= max(1, self._wav.frame_bytes)
            )
            if not queued and self._played_deadline == 0.0:
                self._played_deadline = time.monotonic() + PREVIEW_TAIL_SECONDS
            heard = not queued and (
                self._output is None or not self._output.playing() or time.monotonic() > self._played_deadline
            )
            if heard or self._stop_requested or process.exit_code() != 0:
                self._finish()
                return
        self._update_status()

    def _update_status(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_status < 0.2:
            return
        self._last_status = now
        if self._stop_requested:
            return
        decoded = self._decoded_seconds()
        playing = self._run_preview and self._spool is not None
        position = self._played_seconds() if playing else decoded
        if self._paused:
            text = "Paused at"
        elif playing:
            text = "Buffering at" if self._buffering else "Previewing"
        else:
            text = "Previewing" if self._run_preview else "Decoding"
        if self._phase and self._audio_ended and not playing:
            text = self._phase
        else:
            text += f" {clock_text(position)}"
            if self._total_seconds:
                text += f" of {clock_text(self._total_seconds)} ({min(100.0, 100.0 * position / self._total_seconds):.0f} %)"
            if playing and self._run_fast:
                text += f" at {self._play_speed:g}×"
            if playing and not self._run_held:
                if self._decode_speed is not None:
                    text += "  ·  the file is decoded"
                elif self._audio_ended:
                    text += f"  ·  {self._phase or 'finishing the file'}"
                else:
                    text += f"  ·  decoded to {clock_text(decoded)}"
            elif playing and self._buffering and self._played_bytes and not self._paused:
                text += "  ·  the decode runs slower than real time"
            elif not playing and decoded > 0.0 and not self._paused:
                text += f"  ·  {decoded / self._elapsed():.1f}× real time"
        if self._output_note:
            text += f"  ·  {self._output_note}"
        self._set_status(text)

    def _finish(self) -> None:
        process, self._process = self._process, None
        self._timer.stop()
        played = self._played_seconds()
        heard = self._run_preview and self._spool is not None
        self._close_output()
        code = process.exit_code()
        # A preview stopped after its decode ended has its whole file.
        stopped = self._stop_requested and self._decode_speed is None
        cut_short = self._stop_requested and not stopped
        was_preview = self._run_preview
        position = self._decoded_seconds()
        speed = self._decode_speed if self._decode_speed is not None else position / self._elapsed()
        self._paused = False
        self._stop_requested = False
        self._show_transport(STOP_STATE)

        log = "\n".join(f"{level + ' ' if level else ''}{message}" for level, message in self._log_lines)
        warnings = [message for level, message in self._log_lines if level == "WARN"]
        kept = f" The audio decoded so far is in {os.path.basename(self._run_output)}." if self._run_to_file else ""
        if code == 0 and stopped:
            self._set_status(f"Stopped at {clock_text(position)}.{kept}")
        elif stopped:
            self._set_status(f"Stopped at {clock_text(position)}.")
        elif code == 0:
            text = f"Finished: {clock_text(position)} of audio decoded at {speed:.1f}× real time."
            if cut_short:
                text += f" Preview stopped at {clock_text(played)}."
            elif heard and self._run_held:
                text = f"Finished: {clock_text(position)} of audio previewed."
            self._set_status(text)
            if not was_preview and not self._embedded:
                message = f"Decode of {os.path.basename(self._run_input)} finished."
                if warnings:
                    message += "\n\n" + "\n\n".join(warnings)
                self.generic_message_box("Decode Finished", message, details=log)
        else:
            errors = [message for level, message in self._log_lines if level in ("", "ERROR")]
            reason = "\n".join(errors[-6:]) or f"tape-decode ended with exit code {code}."
            self._set_status("The decode failed.")
            if not self._embedded:
                self.generic_message_box("Decode Failed", reason, QMessageBox.Icon.Critical, details=log)
            self.decodeEnded.emit(False, f"tape-decode ended with exit code {code}")
            return
        self.decodeEnded.emit(True, "")

    def shutdown(self) -> None:
        """End a decode in progress with its file finished."""
        process = self._process
        if process is None:
            return
        self._timer.stop()
        self._close_output()
        process.stop()
        deadline = time.monotonic() + 5.0
        while process.exit_code() is None and time.monotonic() < deadline:
            try:
                process.audio.get(timeout=0.05)
            except queue.Empty:
                pass
        process.kill()
        self._process = None
        self._show_transport(STOP_STATE)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.shutdown()
        if self.weighting_deemphasis_plot is not None:
            self.weighting_deemphasis_plot.close()
        super().closeEvent(event)


def main(argv: Optional[list[str]] = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    app = QApplication(sys.argv[:1])
    window = HifiDecodeWindow(input_file=arguments[0] if arguments else "")
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
