#!/usr/bin/env python3
"""The launcher's Log tab: runs a command and shows what it writes."""
from __future__ import annotations

import codecs
import ctypes
import os
import re
import signal
import time
from collections import deque
from pathlib import Path
from typing import Mapping, NamedTuple, Optional

from PyQt6.QtCore import QProcess, QProcessEnvironment, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from decode_runtime import host_dll_search_path


class Style(NamedTuple):
    """How a run of text is drawn: its colour ("" for the default), bold, dim."""

    color: str = ""
    bold: bool = False
    dim: bool = False


PLAIN = Style()
NOTICE = Style(color="#61afef", bold=True)
FAILURE = Style(color="#ff6b6b", bold=True)
WARNING = Style(color="#e5c07b")

# The eight terminal colours and their bright forms, for the dark theme.
ANSI_COLORS = (
    "#8a8a8a", "#ff6b6b", "#6bd66b", "#e5c07b", "#61afef", "#c678dd", "#56b6c2", "#e1e1e1",
    "#a8a8a8", "#ff8a8a", "#8fe88f", "#f0d490", "#82c4ff", "#d899ea", "#7fd4de", "#ffffff",
)
DIM_COLOR = "#9a9a9a"

# A complete escape sequence: CSI with its parameters, OSC up to its
# terminator, or a two-character escape.
_ESCAPE_RE = re.compile(r"\x1b(?:\[([0-?]*)[ -/]*([@-~])|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\^_])")
# The start of a sequence the text ends inside of.
_OPEN_ESCAPE_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*\x1b?)?\Z")
_LINE_END_RE = re.compile(r"(\r\n|\n|\r)")

# Lines the view keeps; the oldest go first.
MAX_LINES = 50000
# The longest unfinished sequence held back for the next piece of output.
MAX_HELD = 256

# What the panel's command is doing.
IDLE = "idle"
RUNNING = "running"
PAUSED = "paused"


class AnsiText:
    """Splits a program's output into runs of text and their style, taking the
    colour sequences out. Output arrives in pieces, so a sequence cut by the
    end of one piece is finished by the next."""

    def __init__(self) -> None:
        self._style = PLAIN
        self._held = ""

    def feed(self, text: str) -> list[tuple[str, Style]]:
        text = self._held + text
        self._held = ""
        cut = _OPEN_ESCAPE_RE.search(text)
        if cut and len(text) - cut.start() <= MAX_HELD:
            self._held = text[cut.start():]
            text = text[: cut.start()]

        runs: list[tuple[str, Style]] = []
        position = 0
        for match in _ESCAPE_RE.finditer(text):
            if match.start() > position:
                runs.append((text[position: match.start()], self._style))
            if match.group(2) == "m":
                self._style = _restyled(self._style, match.group(1))
            position = match.end()
        if position < len(text):
            runs.append((text[position:], self._style))
        return [(run.replace("\x1b", ""), style) for run, style in runs]


def _restyled(style: Style, parameters: str) -> Style:
    """`style` after a colour sequence with these parameters."""
    try:
        codes = [int(code) if code else 0 for code in parameters.split(";")]
    except ValueError:
        return style
    index = 0
    while index < len(codes):
        code = codes[index]
        index += 1
        if code == 0:
            style = PLAIN
        elif code == 1:
            style = style._replace(bold=True)
        elif code == 2:
            style = style._replace(dim=True)
        elif code == 22:
            style = style._replace(bold=False, dim=False)
        elif 30 <= code <= 37:
            style = style._replace(color=ANSI_COLORS[code - 30])
        elif 90 <= code <= 97:
            style = style._replace(color=ANSI_COLORS[code - 90 + 8])
        elif code == 39:
            style = style._replace(color="")
        elif code in (38, 48):
            # An extended colour carries its own parameters: 5;n or 2;r;g;b.
            kind = codes[index] if index < len(codes) else 0
            values = codes[index + 1: index + (2 if kind == 5 else 4)]
            index += 1 + len(values)
            if code == 38 and kind == 5 and values and values[0] < 16:
                style = style._replace(color=ANSI_COLORS[values[0]])
            elif code == 38 and kind == 2 and len(values) == 3 and max(values) < 256:
                style = style._replace(color="#{:02x}{:02x}{:02x}".format(*values))
    return style


def duration_text(seconds: float) -> str:
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes:02d} min {secs:02d} s"
    if minutes:
        return f"{minutes} min {secs:02d} s"
    return f"{seconds:.1f} s"


def clock_text(seconds: float) -> str:
    """Whole seconds as h:mm:ss, for a time that is shown while it runs."""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


_VIDEO_PROGRESS_RE = re.compile(r"Decoded (\d+) fields so far in [\d.]+s \(([\d.]+) FPS\)")
_VIDEO_END_RE = re.compile(r"Decode finished: (\d+) fields in [\d.]+s \(([\d.]+) FPS\)")
_AUDIO_PROGRESS_RE = re.compile(r"Decoded (\d+:\d\d:\d\d)(?:\.\d+)? of audio, ([\d.]+) times real time")
_AUDIO_END_RE = re.compile(
    r"Decoded \d+ RF samples to \d+ frames \((\d+:\d\d:\d\d)(?:\.\d+)?\) in [\d.]+ s, ([\d.]+) times real time"
)
_FIELD_COUNT_RE = re.compile(rb'"numberOfSequentialFields"\s*:\s*(\d+)')

# The stretch of running time a live field rate is taken over, in seconds,
# and the shortest it is taken over.
RATE_WINDOW = 6.0
RATE_SHORTEST = 2.0
# The end of the metadata file the field count is looked for in, in bytes.
METADATA_TAIL = 8192


class DecodeProgress:
    """How far a running decode is, for the status label.

    The decoder's log gives it: every 500 fields of a video decode, every ten
    seconds of audio of an FM audio decode, and the totals at the end. Between
    those lines a video decode's field count is read from its metadata file,
    which the decoder keeps complete after every field, and the rate is taken
    from how that count grows."""

    def __init__(self, metadata_file: Optional[Path] = None) -> None:
        self._metadata_file = metadata_file
        self._fields: Optional[int] = None
        self._rate = ""
        self._audio = ""
        self._ended = False
        # (running time, fields) as polled, the newest last.
        self._polled: deque[tuple[float, int]] = deque()

    def line(self, text: str) -> bool:
        """Take a line of the log. True when it told of the progress."""
        match = _VIDEO_END_RE.search(text)
        if match:
            self._fields, self._rate, self._ended = int(match.group(1)), match.group(2), True
            return True
        match = _VIDEO_PROGRESS_RE.search(text)
        if match:
            self._fields = max(int(match.group(1)), self._fields or 0)
            if not self._polled:
                self._rate = match.group(2)
            return True
        match = _AUDIO_END_RE.search(text) or _AUDIO_PROGRESS_RE.search(text)
        if match:
            self._audio = f"{match.group(1)} of audio, {match.group(2)} times real time"
            return True
        return False

    def poll(self, running_time: float) -> None:
        """Read the field count the metadata file states, `running_time`
        seconds into the decode (time it was paused not counted)."""
        if self._metadata_file is None or self._ended:
            return
        try:
            with open(self._metadata_file, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - METADATA_TAIL))
                found = _FIELD_COUNT_RE.findall(handle.read())
        except OSError:
            return
        if not found:
            return
        fields = int(found[-1])
        self._fields = max(fields, self._fields or 0)
        polled = self._polled
        polled.append((running_time, fields))
        while len(polled) > 2 and running_time - polled[1][0] >= RATE_WINDOW:
            polled.popleft()
        span = running_time - polled[0][0]
        if span >= RATE_SHORTEST:
            self._rate = f"{(fields - polled[0][1]) / span:.1f}"

    def text(self) -> str:
        """The progress in words, "" while nothing is known of it."""
        if self._audio:
            return self._audio
        if self._fields is None:
            return ""
        return f"{self._fields} fields, {self._rate} FPS" if self._rate else f"{self._fields} fields"


PROCESS_SUSPEND_RESUME = 0x0800


def _hold_process(process_id: int, hold: bool) -> None:
    """Suspend every thread of a process, or let them go on. Raises OSError
    when the system refuses."""
    if os.name != "nt":
        os.kill(process_id, signal.SIGSTOP if hold else signal.SIGCONT)
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, process_id)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        call = ntdll.NtSuspendProcess if hold else ntdll.NtResumeProcess
        call.restype = ctypes.c_int32
        call.argtypes = (ctypes.c_void_p,)
        status = call(handle)
    finally:
        kernel32.CloseHandle(handle)
    if status < 0:
        raise OSError(f"the system refused (status {status & 0xFFFFFFFF:#010x})")


class LogPanel(QWidget):
    """Runs one command at a time and shows its standard output and error as
    they are written, colours kept. The command can be paused, let go on and
    stopped. The text stays until it is cleared, so one run can be read
    against the last."""

    # A command started, was paused, went on or ended.
    stateChanged = pyqtSignal()
    # A whole line the command wrote, colour sequences taken out.
    lineWritten = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self._process: Optional[QProcess] = None
        self._ansi = AnsiText()
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        # A carriage return was written: the next text replaces the line.
        self._line_returned = False
        # The line being written, for `lineWritten`.
        self._line = ""
        # Lines of another program held until that line ends.
        self._waiting: list[tuple[str, str, Style]] = []
        self._stopping = False
        self._started_at = 0.0
        self._ended_at: Optional[float] = None
        self._paused_at: Optional[float] = None
        self._paused_for = 0.0
        self._formats: dict[Style, QTextCharFormat] = {}
        self._folder = Path.home()
        # How the last command ended, "" before any has: "finished with exit
        # code 0", "stopped", "ended abnormally", "did not start".
        self.outcome = ""

        self.copy_button = QPushButton("Copy all")
        self.save_button = QPushButton("Save log…")
        self.clear_button = QPushButton("Clear")

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setMaximumBlockCount(MAX_LINES)
        self.view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.view.setPlaceholderText("The output of the started command appears here.")

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.clear_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addLayout(buttons)
        layout.addWidget(self.view, 1)

        self.copy_button.clicked.connect(self._copy_all)
        self.save_button.clicked.connect(self._save)
        self.clear_button.clicked.connect(self.view.clear)

    def state(self) -> str:
        if self._process is None:
            return IDLE
        return RUNNING if self._paused_at is None else PAUSED

    def busy(self) -> bool:
        return self._process is not None

    def failed(self) -> bool:
        """Whether the last command did not start, ended abnormally or ended
        with an exit code other than 0."""
        return self.outcome not in ("", "stopped", "finished with exit code 0")

    def running_time(self) -> float:
        """Seconds the command has run, or ran: the time it was paused is not
        counted."""
        if self._paused_at is not None:
            end = self._paused_at
        elif self._ended_at is not None:
            end = self._ended_at
        else:
            end = time.monotonic()
        return end - self._started_at - self._paused_for

    def text(self) -> str:
        return self.view.toPlainText()

    def start(
        self,
        command: list[str],
        working_directory: Path,
        environment: Mapping[str, str],
        shown_command: str,
    ) -> None:
        """Run `command` and show its output under `shown_command`. Raises
        RuntimeError when it does not start; one command runs at a time."""
        if self.busy():
            raise RuntimeError("A command is still running on the Log tab.")

        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        # Nothing answers a question the command asks: it reads end of file.
        process.setStandardInputFile(QProcess.nullDevice())
        process.setWorkingDirectory(str(working_directory))
        variables = QProcessEnvironment()
        for name, value in environment.items():
            variables.insert(name, value)
        process.setProcessEnvironment(variables)
        process.setProgram(command[0])
        process.setArguments(command[1:])

        self._process = process
        self._ansi = AnsiText()
        self._decoder.reset()
        self._line_returned = False
        self._line = ""
        self._stopping = False
        self._started_at = time.monotonic()
        self._ended_at = None
        self._paused_at = None
        self._paused_for = 0.0
        self._folder = Path(working_directory)
        if self.view.document().characterCount() > 1:
            self._write("\n", PLAIN)
        self._write(f"$ {shown_command}\n", NOTICE)
        self._write(f"[decode-launcher] working directory: {working_directory}\n", NOTICE)
        # Connected before it starts: a short command may end while its start
        # is waited for.
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._on_finished)
        self.stateChanged.emit()

        with host_dll_search_path():
            process.start()
            started = process.waitForStarted(15000)
        if not started:
            reason = process.errorString()
            process.finished.disconnect(self._on_finished)
            process.kill()
            process.deleteLater()
            self._process = None
            self._ended_at = time.monotonic()
            self.outcome = "did not start"
            self._write(f"[decode-launcher] did not start: {reason}\n", FAILURE)
            self.stateChanged.emit()
            raise RuntimeError(f"{command[0]} did not start: {reason}")

    def pause(self) -> None:
        """Hold the running command where it is. Raises OSError when the
        system refuses."""
        if self.state() != RUNNING:
            return
        _hold_process(self._process.processId(), True)
        self._paused_at = time.monotonic()
        self.note("paused", NOTICE)
        self.stateChanged.emit()

    def resume(self) -> None:
        """Let a paused command go on. Raises OSError when the system refuses."""
        if self.state() != PAUSED:
            return
        _hold_process(self._process.processId(), False)
        self._paused_for += time.monotonic() - self._paused_at
        self._paused_at = None
        self.note("resumed", NOTICE)
        self.stateChanged.emit()

    def stop(self) -> None:
        """End the command at once, running or paused."""
        if self._process is None:
            return
        self._stopping = True
        self._process.kill()

    def shutdown(self) -> None:
        """End the command and wait for it, as the window closes."""
        process = self._process
        if process is None:
            return
        self.stop()
        process.waitForFinished(5000)

    def _read(self) -> None:
        if self._process is None:
            return
        data = bytes(self._process.readAllStandardOutput())
        if data:
            self._show(self._decoder.decode(data))

    def _show(self, text: str) -> None:
        for run, style in self._ansi.feed(text):
            self._write(run, style)
            *whole, self._line = (self._line + run).split("\n")
            for line in whole:
                # What the line reads once its returns have replaced it.
                self.lineWritten.emit(line.rstrip("\r").rsplit("\r", 1)[-1])
        if not self._line:
            self._write_waiting()

    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._read()
        self._show(self._decoder.decode(b"", final=True))
        if self._line:
            self.lineWritten.emit(self._line)
            self._line = ""
        self._write_waiting()
        process = self._process
        self._process = None
        process.deleteLater()
        self._ended_at = time.monotonic()
        if self._paused_at is not None:
            # Stopped while it was paused: the pause ends with it.
            self._paused_for += self._ended_at - self._paused_at
            self._paused_at = None

        if self._stopping:
            self.outcome, style = "stopped", FAILURE
        elif exit_status == QProcess.ExitStatus.CrashExit:
            self.outcome, style = "ended abnormally", FAILURE
        else:
            self.outcome = f"finished with exit code {exit_code}"
            style = NOTICE if exit_code == 0 else FAILURE
        self.note(f"process {self.outcome} after {duration_text(self.running_time())}", style)
        self.stateChanged.emit()

    def note(self, text: str, style: Style = NOTICE, source: str = "decode-launcher") -> None:
        """A line that is not the command's output, on a line of its own and
        marked with where it is from."""
        if self.view.document().lastBlock().length() > 1:
            self._write("\n", PLAIN)
        self._write(f"[{source}] {text}\n", style)

    def write_line(self, source: str, text: str, style: Style = PLAIN) -> None:
        """A line of another program's output, marked with that program. It
        waits for the end of a line the command is in the middle of."""
        if self._line:
            self._waiting.append((source, text, style))
        else:
            self.note(text, style, source)

    def _write_waiting(self) -> None:
        waiting, self._waiting = self._waiting, []
        for source, text, style in waiting:
            self.note(text, style, source)

    def _format(self, style: Style) -> QTextCharFormat:
        made = self._formats.get(style)
        if made is None:
            made = QTextCharFormat()
            color = style.color or (DIM_COLOR if style.dim else "")
            if color:
                made.setForeground(QColor(color))
            if style.bold:
                made.setFontWeight(QFont.Weight.Bold)
            self._formats[style] = made
        return made

    def _write(self, text: str, style: Style) -> None:
        """Add text at the end. The view follows it while it shows the end."""
        bar = self.view.verticalScrollBar()
        follows = bar.value() >= bar.maximum() - 4
        cursor = QTextCursor(self.view.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        made = self._format(style)
        for part in _LINE_END_RE.split(text):
            if part in ("\n", "\r\n"):
                cursor.insertBlock()
                self._line_returned = False
            elif part == "\r":
                self._line_returned = True
            elif part:
                if self._line_returned:
                    cursor.movePosition(
                        QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor
                    )
                    cursor.removeSelectedText()
                    self._line_returned = False
                cursor.insertText(part, made)
        if follows:
            bar.setValue(bar.maximum())

    def _copy_all(self) -> None:
        QGuiApplication.clipboard().setText(self.text())

    def _save(self) -> None:
        name = time.strftime("decode-launcher-log_%Y%m%d_%H%M%S.txt")
        selected, _ = QFileDialog.getSaveFileName(
            self, "Save log", str(self._folder / name), "Text files (*.txt);;All files (*)"
        )
        if not selected:
            return
        try:
            Path(selected).write_text(self.text(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Save log failed", str(exc))
