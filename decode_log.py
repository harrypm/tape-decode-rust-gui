#!/usr/bin/env python3
"""The launcher's Log tab: runs a command and shows what it writes."""
from __future__ import annotations

import codecs
import re
import time
from pathlib import Path
from typing import Mapping, NamedTuple, Optional

from PyQt6.QtCore import QProcess, QProcessEnvironment, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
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


class LogPanel(QWidget):
    """Runs one command at a time and shows its standard output and error as
    they are written, colours kept. The text stays until it is cleared, so
    one run can be read against the last."""

    # True when a command starts, False when it has ended.
    runningChanged = pyqtSignal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._process: Optional[QProcess] = None
        self._ansi = AnsiText()
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        # A carriage return was written: the next text replaces the line.
        self._line_returned = False
        self._stopping = False
        self._started_at = 0.0
        self._title = ""
        self._formats: dict[Style, QTextCharFormat] = {}
        self._folder = Path.home()

        self.status_label = QLabel("No command has run yet.")
        self.stop_button = QPushButton("Stop")
        self.stop_button.setToolTip(
            "End the running command now. The files it was writing are left unfinished."
        )
        self.stop_button.setEnabled(False)
        self.copy_button = QPushButton("Copy all")
        self.save_button = QPushButton("Save log…")
        self.clear_button = QPushButton("Clear")

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setMaximumBlockCount(MAX_LINES)
        self.view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.view.setPlaceholderText("The output of the launched command appears here.")

        buttons = QHBoxLayout()
        buttons.addWidget(self.status_label, 1)
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.copy_button)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.clear_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 0)
        layout.addLayout(buttons)
        layout.addWidget(self.view, 1)

        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._show_running)

        self.stop_button.clicked.connect(self.stop)
        self.copy_button.clicked.connect(self._copy_all)
        self.save_button.clicked.connect(self._save)
        self.clear_button.clicked.connect(self.view.clear)

    def busy(self) -> bool:
        return self._process is not None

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
        self._stopping = False
        self._started_at = time.monotonic()
        self._title = Path(command[0]).name
        self._folder = Path(working_directory)
        if self.view.document().characterCount() > 1:
            self._write("\n", PLAIN)
        self._write(f"$ {shown_command}\n", NOTICE)
        self._write(f"[decode-launcher] working directory: {working_directory}\n", NOTICE)
        # Connected before it starts: a short command may end while its start
        # is waited for.
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._on_finished)
        self.stop_button.setEnabled(True)
        self._clock.start()
        self._show_running()
        self.runningChanged.emit(True)

        with host_dll_search_path():
            process.start()
            started = process.waitForStarted(15000)
        if not started:
            reason = process.errorString()
            process.finished.disconnect(self._on_finished)
            process.kill()
            process.deleteLater()
            self._process = None
            self._clock.stop()
            self.stop_button.setEnabled(False)
            self._write(f"[decode-launcher] did not start: {reason}\n", FAILURE)
            self.status_label.setText(f"{self._title} did not start")
            self.runningChanged.emit(False)
            raise RuntimeError(f"{command[0]} did not start: {reason}")

    def stop(self) -> None:
        """End the running command."""
        if self._process is None:
            return
        self._stopping = True
        self.stop_button.setEnabled(False)
        self._process.kill()

    def shutdown(self) -> None:
        """End the running command and wait for it, as the window closes."""
        process = self._process
        if process is None:
            return
        self.stop()
        process.waitForFinished(5000)

    def _show_running(self) -> None:
        elapsed = duration_text(time.monotonic() - self._started_at)
        self.status_label.setText(f"Running {self._title} for {elapsed}")

    def _read(self) -> None:
        if self._process is None:
            return
        data = bytes(self._process.readAllStandardOutput())
        if data:
            self._show(self._decoder.decode(data))

    def _show(self, text: str) -> None:
        for run, style in self._ansi.feed(text):
            self._write(run, style)

    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._read()
        self._show(self._decoder.decode(b"", final=True))
        process = self._process
        self._process = None
        process.deleteLater()
        self._clock.stop()
        self.stop_button.setEnabled(False)

        elapsed = duration_text(time.monotonic() - self._started_at)
        if self._stopping:
            outcome, style = f"stopped after {elapsed}", FAILURE
        elif exit_status == QProcess.ExitStatus.CrashExit:
            outcome, style = f"ended abnormally after {elapsed}", FAILURE
        else:
            outcome = f"finished with exit code {exit_code} after {elapsed}"
            style = NOTICE if exit_code == 0 else FAILURE
        if self.view.document().lastBlock().length() > 1:
            self._write("\n", PLAIN)
        self._write(f"[decode-launcher] process {outcome}\n", style)
        self.status_label.setText(f"{self._title} {outcome}")
        self.runningChanged.emit(False)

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
