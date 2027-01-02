#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ctypes
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import decode_detect
import decode_update
from decode_log import (
    FAILURE,
    IDLE,
    NOTICE,
    PAUSED,
    PLAIN,
    RUNNING,
    WARNING,
    DecodeProgress,
    LogPanel,
    clock_text,
    duration_text,
)
from decode_version import VERSION
from decode_runtime import (
    MICROARCH_AUTO,
    MICROARCH_LEVELS,
    auto_mt_distance_size,
    available_memory_bytes,
    flac_streaminfo,
    input_sample_count,
    params_field_rate_hz,
    physical_core_count,
    mt_peak_bytes,
    build_tape_decode_command,
    child_environment,
    host_dll_search_path,
    isolate_qt_environment,
    load_profiles,
    microarch_target_cpu,
    microarch_target_dir,
    host_microarch_level,
    native_host_arch,
    normalize_microarch_level,
    flattened_fm_audio_system,
    flattened_is_baseband,
    flattened_is_composite,
    flattened_profile,
    resolve_tape_decode_prefix,
    tape_decode_commands,
    tape_decode_help,
)

# Before any PyQt6 import: Qt reads its search paths when it is loaded.
isolate_qt_environment()

try:
    from PyQt6.QtCore import QEvent, QFileInfo, QSettings, Qt, QTimer, QUrl, pyqtSignal
    from PyQt6.QtGui import (
        QAction,
        QColor,
        QDesktopServices,
        QFontDatabase,
        QGuiApplication,
        QIcon,
        QKeySequence,
        QPalette,
    )
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDoubleSpinBox,
        QFileDialog,
        QFileIconProvider,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QMenuBar,
        QMessageBox,
        QPlainTextEdit,
        QProxyStyle,
        QPushButton,
        QSizePolicy,
        QSpinBox,
        QSplitter,
        QStackedWidget,
        QStyle,
        QStyleFactory,
        QStyleOptionTab,
        QTabBar,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:
    raise SystemExit("PyQt6 is required for Decode Launcher.") from exc


@dataclass(frozen=True)
class ToolSpec:
    label: str
    subcommand: str
    notes: str = ""
    # The one format of the profiles a decode tool offers; "" offers them all.
    format: str = ""

    @property
    def decodes_video(self) -> bool:
        """Whether the tool decodes a capture to video from the form's fields."""
        return self.subcommand in ("decode", "cvbs-decode")


# The tool that opens a window of the launcher instead of running a command.
HIFI_WINDOW_TOOL = "hifi-window"
# The format part of the profiles of composite video (CVBS) captures.
CVBS_FORMAT = "CVBS"


TOOLS = [
    ToolSpec(
        label="tape-decode decode (guided)",
        subcommand="decode",
        notes="Builds a decode command from the form fields; Start runs it, with its output on the Log tab.",
    ),
    ToolSpec(
        label="tape-decode cvbs-decode (guided)",
        subcommand="cvbs-decode",
        notes=(
            "Decodes a capture of the composite video signal itself (CVBS), not of a tape's RF:\n"
            "builds a cvbs-decode command from the form fields, with the Composite Video (CVBS)\n"
            "profile of the chosen system and the CVBS options (clamp + AGC, fixed levels,\n"
            "right-hand hsync). Start runs it, with its output on the Log tab."
        ),
        format=CVBS_FORMAT,
    ),
    ToolSpec(
        label="tape-decode hifi-decode (HiFi-Decode window)",
        subcommand=HIFI_WINDOW_TOOL,
        notes=(
            "Opens the HiFi-Decode window: the FM audio decoder with its own controls, dials for the\n"
            "expander and de-emphasis, a preview that plays while it decodes, pause and stop.\n"
            "It takes the input file of the form."
        ),
    ),
    ToolSpec(
        label="tape-decode list-profiles",
        subcommand="list-profiles",
        notes="Runs list-profiles, with its output on the Log tab; optional flags can be added in Extra arguments.",
    ),
    ToolSpec(
        label="tape-decode compare",
        subcommand="compare",
        notes="Runs compare, with its output on the Log tab; provide required compare arguments in Extra arguments.",
    ),
    ToolSpec(
        label="tape-decode write-profile",
        subcommand="write-profile",
        notes="Runs write-profile, with its output on the Log tab; provide required arguments in Extra arguments.",
    ),
]

# The name of the tab with the started command's output.
FORM_TAB = "Video Decode"
HIFI_TAB = "HiFi Decoder"
LOG_TAB = "Log"
# The Help menu: its entries and the page each opens in the browser.
HELP_LINKS = (
    ("Tape Decode wiki", f"https://github.com/{decode_update.REPO}/wiki"),
    ("tbc-tools wiki", "https://github.com/harrypm/tbc-tools/wiki"),
    ("README", f"https://github.com/{decode_update.REPO}#readme"),
)
# What marks the lines of the HiFi decoder tab's decode in the Log.
HIFI_LOG_SOURCE = "hifi-decode"
# The widest text the status label shows; the label keeps this width.
STATUS_WIDEST = "Finished with exit code 0 after 99 h 59 min 59 s, 9999999 fields, 999.99 FPS"

INPUT_FORMATS = ["u8", "s8", "s16le", "u16le", "f32le", "flac"]
DEFAULT_PROFILE = "PAL_VHS"

# The View menu's themes, kept in QSettings. System takes the OS colour
# scheme, and dark where the OS does not say; Dark is the stock theme.
THEME_SETTING_KEY = "view/theme"
THEME_SYSTEM = "system"
THEME_LIGHT = "light"
THEME_DARK = "dark"
THEME_CHOICES = (THEME_SYSTEM, THEME_LIGHT, THEME_DARK)
THEME_DEFAULT = THEME_DARK


def stock_dark_palette() -> QPalette:
    """The stock dark Fusion palette: neutral greys, blue selection."""
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(53, 53, 53))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.Base, QColor(25, 25, 25))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(64, 64, 64))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(53, 53, 53))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.Text, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.Button, QColor(53, 53, 53))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(0xFF, 0x55, 0x55))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(160, 160, 160))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(160, 160, 160))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(160, 160, 160))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor(80, 80, 80))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    return palette


def stock_light_palette() -> QPalette:
    """The stock light Fusion palette, with the roles of the dark one."""
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(239, 239, 239))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(0, 0, 0))
    palette.setColor(QPalette.ColorRole.Base, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(245, 245, 245))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(0, 0, 0))
    palette.setColor(QPalette.ColorRole.Text, QColor(0, 0, 0))
    palette.setColor(QPalette.ColorRole.Button, QColor(239, 239, 239))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(0, 0, 0))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(0xFF, 0x55, 0x55))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(120, 120, 120))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(120, 120, 120))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(120, 120, 120))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor(200, 200, 200))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.HighlightedText, QColor(0, 0, 0))
    return palette


def system_prefers_dark_theme() -> bool:
    """Whether the OS colour scheme is dark; one it does not report counts as dark."""
    return QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light


# UI labels for the microarchitecture selector. Keep the first entry as the
# empty "Auto" choice so the QComboBox `currentIndex` 0 stays the safe default.
MICROARCH_UI_OPTIONS: tuple[tuple[str, str], ...] = (
    ("Auto (use host default)", MICROARCH_AUTO),
) + tuple((label, label) for label in MICROARCH_LEVELS)

WINDOWS_APP_USER_MODEL_ID = "harrypm.tape_decode_rust_gui.decode_launcher"

# Linux taskbar identity: must equal the AppImage's decode-rust-gui.desktop
# basename / Icon and its StartupWMClass (resources/appimage/).
LINUX_APP_IDENTITY = "decode-rust-gui"

def _split_user_args(extra_args: str, *, strict: bool = True) -> list[str]:
    if not extra_args.strip():
        return []
    try:
        parsed = shlex.split(extra_args, posix=os.name != "nt")
        if os.name == "nt":
            return [
                arg[1:-1]
                if len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in {'"', "'"}
                else arg
                for arg in parsed
            ]
        return parsed
    except ValueError:
        if strict:
            raise
        return [extra_args]


def _arg_writes_raw_output_to_stdout(args: list[str]) -> bool:
    output_flags = {"--luma-out", "--chroma-out"}
    i = 0
    while i < len(args):
        token = args[i]
        if token in output_flags:
            if i + 1 < len(args) and args[i + 1] == "-":
                return True
            i += 2
            continue
        if any(token == f"{flag}=-" for flag in output_flags):
            return True
        i += 1
    return False


def _extract_dropped_file_path(mime_data, *, suffix_filter: Optional[set[str]] = None) -> Optional[str]:
    if mime_data is None:
        return None

    paths: list[str] = []
    if mime_data.hasUrls():
        for url in mime_data.urls():
            if not url.isLocalFile():
                continue
            local = url.toLocalFile().strip()
            if local:
                paths.append(local)
    elif mime_data.hasText():
        text = mime_data.text().strip()
        if text:
            local = QUrl(text).toLocalFile() if text.startswith("file:") else text
            if local:
                paths.append(local)

    for raw in paths:
        expanded = str(Path(raw).expanduser())
        if suffix_filter:
            suffix = Path(expanded).suffix.lower()
            if suffix not in suffix_filter:
                continue
        if Path(expanded).is_dir():
            continue
        return expanded
    return None


def _shell_join(parts: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in parts)


def _quote_windows(part: str) -> str:
    quoted = subprocess.list2cmdline([part])
    if quoted == part and any(ch in part for ch in "&|<>^()%!"):
        # cmd.exe operators are literal only inside quotes; a trailing
        # backslash run is doubled so it does not escape the closing quote.
        trailing_backslashes = part[len(part.rstrip("\\")) :]
        return f'"{part}{trailing_backslashes}"'
    return quoted


def _shell_join_windows(parts: list[str]) -> str:
    return " ".join(_quote_windows(part) for part in parts)


def _shell_join_platform(parts: list[str]) -> str:
    return _shell_join_windows(parts) if os.name == "nt" else _shell_join(parts)

def _set_windows_app_user_model_id() -> None:
    """Set a stable Windows AppUserModelID so taskbar/titlebar icon binding is reliable."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            WINDOWS_APP_USER_MODEL_ID
        )
    except Exception:
        pass

def _apply_linux_app_identity() -> None:
    """Pin the Qt window identity to ``decode-rust-gui`` on Linux.

    Desktop environments (Cinnamon/Mint, GNOME, KDE) tie a running window to
    its launcher/pinned icon through the X11 ``WM_CLASS`` or the Wayland
    ``app_id`` (desktop file name). Qt derives both from argv[0], which inside
    the AppImage is ``/tmp/.mount_XXXX/usr/bin/decode-rust-gui``, so the window
    matched no .desktop file: placeholder taskbar icon plus a stray
    ``Decode-Rust-Gui.cinnamon-generated.desktop``.

    Must run after the QApplication exists and before any window is shown
    (Qt reads the name when the native window is created). Never raises.
    """
    if not sys.platform.startswith("linux"):
        return
    try:
        from PyQt6.QtCore import QCoreApplication
        from PyQt6.QtGui import QGuiApplication

        # X11 WM_CLASS instance name; the class comes from applicationName.
        os.environ.setdefault("RESOURCE_NAME", LINUX_APP_IDENTITY)
        QCoreApplication.setApplicationName(LINUX_APP_IDENTITY)
        # Wayland app_id and the freedesktop desktop-file association.
        QGuiApplication.setDesktopFileName(LINUX_APP_IDENTITY)
    except Exception as exc:  # cosmetic only - never stop the GUI starting
        print(f"WARN: could not set application identity: {exc}", file=sys.stderr)


def _resolve_icon_path() -> Optional[Path]:
    """Find a suitable icon file for the window/taskbar icon.

    Works in source tree, PyInstaller bundles (_MEIPASS), next to the
    executable, and inside AppImages (checks typical hicolor locations).
    """
    candidates: list[Path] = []

    # PyInstaller bundle
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        if os.name == "nt":
            candidates.append(mp / "resources" / "icon" / "tape-decode-rust.ico")
        candidates.append(mp / "resources" / "icon" / "tape-decode-rust-256.png")

    # Next to the frozen executable (an AppImage's mount, or a folder it was copied to)
    if getattr(sys, "frozen", False) or meipass:
        try:
            exe_dir = Path(sys.executable).resolve().parent
            if os.name == "nt":
                candidates.extend([
                    exe_dir / "resources" / "icon" / "tape-decode-rust.ico",
                    exe_dir / "tape-decode-rust.ico",
                    exe_dir / "decode-rust-gui.ico",
                ])
            candidates.extend([
                exe_dir / "resources" / "icon" / "tape-decode-rust-256.png",
                exe_dir / "tape-decode-rust-256.png",
                exe_dir / "decode-rust-gui.png",
            ])
            # AppImage mount layout: exe at <mount>/usr/bin/decode-rust-gui
            # hicolor and .DirIcon live at <mount>/usr/share/... and <mount>/.DirIcon
            mount_root = exe_dir.parent  # <mount>/usr
            candidates.append(mount_root / "share" / "icons" / "hicolor" / "256x256" / "apps" / "decode-rust-gui.png")
            candidates.append(mount_root.parent / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "decode-rust-gui.png")
            # Walk up a few levels to find AppDir root or mount root (robustness)
            p = exe_dir
            for _ in range(6):
                candidates.append(p / "usr" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "decode-rust-gui.png")
                candidates.append(p / ".DirIcon")
                candidates.append(p / "decode-rust-gui.png")
                if (p / ".DirIcon").exists() or (p / "usr" / "share").exists():
                    break
                p = p.parent
        except Exception:
            pass

    # Source tree (development)
    try:
        here = Path(__file__).resolve().parent
        if os.name == "nt":
            candidates.extend([
                here / "resources" / "icon" / "tape-decode-rust.ico",
                here.parent / "resources" / "icon" / "tape-decode-rust.ico",
                Path.cwd() / "resources" / "icon" / "tape-decode-rust.ico",
            ])
        candidates.extend([
            here / "resources" / "icon" / "tape-decode-rust-256.png",
            here.parent / "resources" / "icon" / "tape-decode-rust-256.png",
            Path.cwd() / "resources" / "icon" / "tape-decode-rust-256.png",
        ])
    except Exception:
        pass

    for c in candidates:
        try:
            if c and c.is_file():
                return c.resolve()
        except Exception:
            continue
    return None


class FileDropLineEdit(QLineEdit):
    fileDropped = pyqtSignal(str)

    def __init__(self, *, suffix_filter: Optional[set[str]] = None):
        super().__init__()
        self._suffix_filter = suffix_filter
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:
        dropped = _extract_dropped_file_path(
            event.mimeData(), suffix_filter=self._suffix_filter
        )
        if dropped:
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        dropped = _extract_dropped_file_path(
            event.mimeData(), suffix_filter=self._suffix_filter
        )
        if dropped:
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        dropped = _extract_dropped_file_path(
            event.mimeData(), suffix_filter=self._suffix_filter
        )
        if dropped:
            self.setText(dropped)
            self.fileDropped.emit(dropped)
            event.acceptProposedAction()
            return
        super().dropEvent(event)


# (label, --ire0-adjust value or "" for off). Stock: back porch + H-sync.
IRE0_ADJUST_OPTIONS = [
    ("Off", ""),
    ("Back porch", "backporch"),
    ("H-sync", "hsync"),
    ("Back porch + H-sync", "backporch,hsync"),
]
IRE0_ADJUST_DEFAULT_INDEX = 3

# (label, --fm-audio-notch Q or None to leave to the profile). Stock: the profile's.
FM_AUDIO_NOTCH_OPTIONS = [
    ("Profile default", None),
    ("Off (0)", "0"),
    ("1 (wide)", "1"),
    ("2", "2"),
    ("4", "4"),
    ("8 (narrow)", "8"),
]
FM_AUDIO_NOTCH_DEFAULT_INDEX = 0

# What the name of an audio file ends in.
HIFI_AUDIO_SUFFIXES = (".flac", ".wav")
DECODE_HIFI_TIP = (
    "Video8 and Hi8 captures, and those of NTSC Betamax and SuperBeta tapes recorded\n"
    "with HiFi, hold the FM audio with the video. Ticked, a HiFi Decoder tab decodes\n"
    "it from this capture: together with the video decode, or by itself when Start\n"
    "is pressed on that tab with Decode with the video unticked.\n"
    "VHS HiFi is a capture of its own: decode it in the HiFi-Decode window."
)


PARAMS_FILE_TIP = (
    "Override the selected profile's parameters with a vhs-decode params JSON\n"
    "(--params-file): {\"sys_params\": {...}, \"rf_params\": {...}} keyed by\n"
    "vhs-decode parameter names, e.g. {\"rf_params\": {\"deemph_gain\": 12.0}}."
)

DETECT_FROM_NAME_TIP = (
    "Pick the profile (system, format, speed), input format and sample rate\n"
    "from the input file name, e.g. VHS_NTSC_LP_Tape_02.flac -> NTSC_VHS_LP."
)


class ProfileSelector(QWidget):
    """System / Format / Speed dropdowns over the embedded profile names.

    Each dropdown offers only what exists for the choices to its left, so
    every combination it can show is a real profile."""

    profileChanged = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._profiles: list[str] = []
        self._parts: dict[str, tuple[str, str, str]] = {}
        self._only_format = ""
        self._current = ""
        self._updating = False

        self.system_combo = QComboBox()
        self.format_combo = QComboBox()
        self.speed_combo = QComboBox()
        # Size from a fixed character count, not the current items, so the row
        # does not reflow as the choices change.
        for combo in (self.system_combo, self.format_combo, self.speed_combo):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        # Format is as wide as its longest full tape format name.
        metrics = self.format_combo.fontMetrics()
        frame = self.format_combo.minimumSizeHint().width() - 8 * metrics.horizontalAdvance("x")
        self.format_combo.setMinimumWidth(
            frame + max(metrics.horizontalAdvance(label) for label in decode_detect.FORMAT_LABELS.values())
        )
        self.system_combo.setToolTip("Broadcast system / line standard")
        self.format_combo.setToolTip("Tape format")
        self.speed_combo.setToolTip("Recording speed or format variant")
        self.name_label = QLabel("")
        self.name_label.setToolTip("Profile passed to tape-decode (--profile)")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.system_combo)
        layout.addWidget(self.format_combo, 1)
        layout.addWidget(self.speed_combo)
        layout.addWidget(self.name_label)

        self.system_combo.currentIndexChanged.connect(lambda _i: self._on_part_changed(0))
        self.format_combo.currentIndexChanged.connect(lambda _i: self._on_part_changed(1))
        self.speed_combo.currentIndexChanged.connect(lambda _i: self._on_part_changed(2))

    def profiles(self) -> list[str]:
        """The profiles on offer."""
        return [name for name in self._profiles if self._parts[name] in self._offered()]

    def set_only_format(self, fmt: str) -> None:
        """Offer the profiles of one format alone, or with "" those of every
        format. The system stays where that format has it."""
        if fmt == self._only_format:
            return
        self._only_format = fmt
        system, current, speed = self._parts.get(self._current, ("", "", ""))
        self._select(system, fmt or current, speed)

    def _offered(self) -> list[tuple[str, str, str]]:
        parts = list(self._parts.values())
        only = [part for part in parts if part[1] == self._only_format]
        # A binary without profiles of that format leaves every profile on offer.
        return only or parts

    def profile(self) -> str:
        return self._current

    def set_profiles(self, profiles: list[str], preferred: str) -> None:
        self._profiles = sorted(set(profiles))
        self._parts = {p: decode_detect.split_profile_name(p) for p in self._profiles}
        metrics = self.name_label.fontMetrics()
        self.name_label.setFixedWidth(
            max((metrics.horizontalAdvance(p) for p in self._profiles), default=0) + 8
        )
        target = preferred if preferred in self._parts else (self._profiles[0] if self._profiles else "")
        self._select(*(self._parts.get(target) or ("", "", "")))

    def set_profile(self, name: str) -> bool:
        if name not in self._parts:
            return False
        self._select(*self._parts[name])
        return True

    def _on_part_changed(self, level: int) -> None:
        if self._updating:
            return
        system = self.system_combo.currentData() or ""
        fmt = self.format_combo.currentData() if level >= 1 else self._part(1)
        speed = self.speed_combo.currentData() if level >= 2 else self._part(2)
        self._select(system, fmt or "", speed or "")

    def _part(self, index: int) -> str:
        return self._parts.get(self._current, ("", "", ""))[index]

    @staticmethod
    def _fill(combo: QComboBox, keys: list[str], label, wanted: str) -> str:
        combo.clear()
        for key in keys:
            combo.addItem(label(key), key)
        index = keys.index(wanted) if wanted in keys else 0
        combo.setCurrentIndex(index)
        return keys[index] if keys else ""

    def _select(self, system: str, fmt: str, speed: str) -> None:
        """Fill the three dropdowns for (system, fmt, speed), falling back to
        the first format/speed that exists when a choice is not available."""
        self._updating = True
        try:
            parts = self._offered()
            systems = decode_detect.ordered([p[0] for p in parts], decode_detect.SYSTEM_LABELS)
            system = self._fill(
                self.system_combo, systems,
                lambda k: decode_detect.SYSTEM_LABELS.get(k, k), system,
            )
            formats = decode_detect.ordered(
                [p[1] for p in parts if p[0] == system], decode_detect.FORMAT_LABELS
            )
            fmt = self._fill(
                self.format_combo, formats,
                lambda k: decode_detect.FORMAT_LABELS.get(k, k), fmt,
            )
            speeds = decode_detect.ordered(
                [p[2] for p in parts if p[0] == system and p[1] == fmt],
                decode_detect.SPEED_LABELS,
            )
            if speed not in speeds:
                speed = decode_detect.EQUIVALENT_SPEEDS.get(speed, speed)
            speed = self._fill(
                self.speed_combo, speeds,
                lambda k: decode_detect.speed_label(fmt, k), speed,
            )
            self.format_combo.setEnabled(self.isEnabled() and len(formats) > 1)
            self.speed_combo.setEnabled(self.isEnabled() and len(speeds) > 1)
        finally:
            self._updating = False
        name = decode_detect.join_profile_name(system, fmt, speed) if system else ""
        self.name_label.setText(name)
        if name != self._current:
            self._current = name
            self.profileChanged.emit(name)

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.format_combo.setEnabled(self.isEnabled() and self.format_combo.count() > 1)
            self.speed_combo.setEnabled(self.isEnabled() and self.speed_combo.count() > 1)


class CommandReferenceWindow(QWidget):
    """The help of tape-decode and of each of its commands, as the binary the
    launcher runs prints it: every build shows its own commands and options."""

    def __init__(self, parent: QWidget):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("tape-decode command reference")
        self.resize(1000, 680)
        # The help read so far, by command; "" is tape-decode's own.
        self._texts: dict[str, str] = {}
        self._commands: list[tuple[str, str]] = []

        self.command_list = QListWidget()
        self.text_view = QPlainTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text_view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.binary_label = QLabel("")
        self.binary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        copy_button = QPushButton("Copy")
        copy_button.setToolTip("Copy the help shown.")
        copy_all_button = QPushButton("Copy all")
        copy_all_button.setToolTip(
            "Copy the help of tape-decode and of every command,\n"
            "each under the command line that prints it."
        )

        splitter = QSplitter()
        splitter.addWidget(self.command_list)
        splitter.addWidget(self.text_view)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([190, 810])
        bottom = QHBoxLayout()
        bottom.addWidget(self.binary_label, 1)
        bottom.addWidget(copy_button)
        bottom.addWidget(copy_all_button)
        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        layout.addLayout(bottom)

        self.command_list.currentRowChanged.connect(self._show_row)
        copy_button.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(self.text_view.toPlainText())
        )
        copy_all_button.clicked.connect(self._copy_all)

    def commands(self) -> list[tuple[str, str]]:
        """tape-decode's (command, summary) pairs, read from its help the
        first time they are asked for."""
        if "" not in self._texts:
            text = tape_decode_help()
            self._commands = tape_decode_commands(text)
            self._texts[""] = text
            self.command_list.clear()
            overview = QListWidgetItem("tape-decode")
            overview.setData(Qt.ItemDataRole.UserRole, "")
            overview.setToolTip("tape-decode --help: the commands")
            self.command_list.addItem(overview)
            for name, summary in self._commands:
                item = QListWidgetItem(name)
                item.setData(Qt.ItemDataRole.UserRole, name)
                item.setToolTip(summary)
                self.command_list.addItem(item)
            self.binary_label.setText(f"From {resolve_tape_decode_prefix()[0]}")
        return self._commands

    def show_command(self, command: str) -> None:
        """Bring the window up on a command's help, "" for tape-decode's own."""
        try:
            self.commands()
        except Exception as exc:
            QMessageBox.critical(
                self.parentWidget(), "tape-decode command reference", f"tape-decode's help could not be read:\n{exc}"
            )
            return
        names = [""] + [name for name, _summary in self._commands]
        self.command_list.setCurrentRow(names.index(command) if command in names else 0)
        self.show()
        self.raise_()
        self.activateWindow()

    def _help(self, command: str) -> str:
        if command not in self._texts:
            self._texts[command] = tape_decode_help(command)
        return self._texts[command]

    def _show_row(self, row: int) -> None:
        item = self.command_list.item(row)
        if item is None:
            return
        command = item.data(Qt.ItemDataRole.UserRole)
        try:
            self.text_view.setPlainText(self._help(command))
        except Exception as exc:
            self.text_view.setPlainText(f"tape-decode {command} --help could not be read:\n{exc}")

    def _copy_all(self) -> None:
        parts = []
        for command in [""] + [name for name, _summary in self._commands]:
            line = " ".join(part for part in ("tape-decode", command, "--help") if part)
            try:
                text = self._help(command)
            except Exception as exc:
                text = f"(could not be read: {exc})"
            parts.append(f"$ {line}\n\n{text.rstrip()}\n")
        QGuiApplication.clipboard().setText("\n".join(parts))


class DecodeLauncherWindow(QWidget):
    _update_result = pyqtSignal(bool, object, str)

    def __init__(self):
        super().__init__()
        self._tools = TOOLS
        self._hifi_window = None
        # The tape-decode command reference, made the first time it is asked for.
        self._command_reference: Optional[CommandReferenceWindow] = None
        self._commands_menu_filled = False
        self._settings = QSettings("decode-rust-gui", "decode-rust-gui")
        self._theme = self._settings.value(THEME_SETTING_KEY, THEME_DEFAULT, type=str)
        if self._theme not in THEME_CHOICES:
            self._theme = THEME_DEFAULT
        # System follows the OS colour scheme while the launcher runs.
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_color_scheme_changed)
        self._update_result.connect(self._on_update_result)
        self.resize(860, 360)

        self.tool_combo = QComboBox()
        for tool in self._tools:
            self.tool_combo.addItem(tool.label)
        self.tool_combo.setCurrentIndex(0)

        self.input_edit = FileDropLineEdit()
        self.input_edit.setPlaceholderText("Drop RF input file here")
        self.input_browse_button = QPushButton("Input…")

        self.output_edit = QLineEdit("")
        self.output_browse_button = QPushButton("Output…")

        self.profile_selector = ProfileSelector()
        self.profile_selector.set_profiles([DEFAULT_PROFILE], DEFAULT_PROFILE)
        self.refresh_profiles_button = QPushButton("Refresh profiles")

        self.use_params_file_check = QCheckBox("Use params JSON file")
        self.use_params_file_check.setToolTip(PARAMS_FILE_TIP)
        self.detect_from_name_check = QCheckBox("Detect profile/format from file name")
        self.detect_from_name_check.setChecked(True)
        self.detect_from_name_check.setToolTip(DETECT_FROM_NAME_TIP)
        self.params_file_edit = FileDropLineEdit(suffix_filter={".json"})
        self.params_file_edit.setPlaceholderText("Drop params .json file here")
        self.params_file_edit.setToolTip(PARAMS_FILE_TIP)
        self.params_file_browse_button = QPushButton("Params JSON…")

        self.frequency_edit = QLineEdit("")
        self.frequency_edit.setPlaceholderText("auto: FLAC header, else 40 (MHz)")
        self.input_format_combo = QComboBox()
        self.input_format_combo.addItems(INPUT_FORMATS)
        self.input_format_combo.setCurrentText("flac")

        self.microarch_combo = QComboBox()
        for ui_label, _value in MICROARCH_UI_OPTIONS:
            self.microarch_combo.addItem(ui_label)
        self.microarch_combo.setCurrentIndex(0)
        self.microarch_locate_button = QPushButton("Locate binary")
        self.microarch_locate_button.setToolTip(
            "Show the on-disk path of the tape-decode binary that will be used\n"
            "for the selected x86-64 microarchitecture level."
        )
        non_x86 = native_host_arch() != "x86_64"
        host_level = None if non_x86 else host_microarch_level()
        if host_level:
            self._apply_host_level(host_level)
        elif not non_x86:
            self.microarch_combo.setToolTip(
                "This CPU's x86-64 level could not be read (no tape-decode build\n"
                "answers cpu-level): Auto uses the highest build that starts."
            )
        if non_x86:
            self.microarch_combo.setEnabled(False)
            self.microarch_locate_button.setEnabled(False)
            self.microarch_combo.setToolTip(
                "x86-64 microarchitecture selection is only relevant on x86_64 hosts.\n"
                "On this host, compile from source with RUSTFLAGS=\"-C target-cpu=native\"."
            )

        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(0, max(64, os.cpu_count() or 1))
        self.threads_spin.setValue(physical_core_count())
        self.mt_distance_size_spin = QSpinBox()
        self.mt_distance_size_spin.setRange(1, 1000000)
        self.mt_distance_size_spin.setValue(80)
        self.mt_distance_auto_check = QCheckBox("Auto")
        self.mt_distance_auto_check.setChecked(True)
        self.mt_distance_auto_check.setToolTip(
            "Size --mt-distance-size from available memory, the thread count,\n"
            "the RF sample rate, the system's field rate and the input length."
        )

        self.include_chroma_check = QCheckBox("Write chroma output (_chroma.tbc)")
        self.include_chroma_check.setChecked(True)
        self.include_metadata_check = QCheckBox("Write metadata output (.tbc.json)")
        self.include_metadata_check.setChecked(True)
        self.ire0_adjust_combo = QComboBox()
        for ui_label, _value in IRE0_ADJUST_OPTIONS:
            self.ire0_adjust_combo.addItem(ui_label)
        self.ire0_adjust_combo.setCurrentIndex(IRE0_ADJUST_DEFAULT_INDEX)
        self.ire0_adjust_combo.setToolTip("RF IRE0 level adjustment (--ire0-adjust).")
        self.fm_notch_combo = QComboBox()
        for ui_label, _value in FM_AUDIO_NOTCH_OPTIONS:
            self.fm_notch_combo.addItem(ui_label)
        self.fm_notch_combo.setCurrentIndex(FM_AUDIO_NOTCH_DEFAULT_INDEX)
        self.fm_notch_combo.setToolTip(
            "Notch the FM audio carriers out of the video RF (--fm-audio-notch Q).\n"
            "Higher Q = narrower notch. Needs a profile with FM audio channels.\n"
            "Profile default: Q 1 for Video8, Hi8 and NTSC Betamax Hi-Fi, off for the rest."
        )
        self.chroma_track_phase_check = QCheckBox("Detect chroma track phase (--detect-chroma-track-phase)")
        self.chroma_track_phase_check.setChecked(True)
        self.subdeemp_check = QCheckBox("Enable sub-deemphasis (--subdeemp)")
        self.subdeemp_check.setChecked(True)

        # Composite Video (CVBS) capture options; a baseband profile shows
        # them in the places of the FM recording options above.
        self.clamp_agc_check = QCheckBox("Clamp + AGC (--clamp-agc)")
        self.clamp_agc_check.setChecked(True)
        self.clamp_agc_check.setToolTip(
            "Clamp every line to its blanking level and set the gain from the\n"
            "sync pulses, which takes the level drift of an AC-coupled capture\n"
            "and hum out of the picture. On by default; unticked, the lines stay\n"
            "as captured (--no-clamp-agc). CVBS profiles only."
        )
        self.agc_gain_factor_spin = QDoubleSpinBox()
        self.agc_gain_factor_spin.setRange(0.10, 4.00)
        self.agc_gain_factor_spin.setDecimals(2)
        self.agc_gain_factor_spin.setSingleStep(0.05)
        self.agc_gain_factor_spin.setValue(1.00)
        self.agc_gain_factor_spin.setToolTip(
            "Factor on the gain the clamp + AGC sets (--agc-gain-factor);\n"
            "above 1 lowers the white level. 1 leaves it as measured."
        )
        self.no_auto_sync_check = QCheckBox("Fixed levels (--no-auto-sync)")
        self.no_auto_sync_check.setToolTip(
            "Take the capture's levels as recorded, with the sync tip at negative\n"
            "full scale, instead of measuring them from each field's sync.\n"
            "Not used with the clamp + AGC, which measures the levels itself."
        )
        self.right_hand_hsync_check = QCheckBox("Right-hand hsync (--right-hand-hsync)")
        self.right_hand_hsync_check.setToolTip(
            "Also time each line from the rising edge of its sync pulse.\n"
            "Helps on captures of tape playback; off for clean sources."
        )

        self.decode_hifi_check = QCheckBox("Decode HiFi")
        self.decode_hifi_check.setToolTip(DECODE_HIFI_TIP)
        self.hifi_with_video_check = QCheckBox("Decode with the video")
        self.hifi_with_video_check.setChecked(True)
        self.hifi_with_video_check.setToolTip(
            "Ticked, Start runs this HiFi decode together with the video decode.\n"
            "Unticked, Start on this tab runs the HiFi decode alone, and on the other tabs\n"
            "the video decode alone."
        )
        self.hifi_window_button = QPushButton("Open in HiFi-Decode window")
        self.hifi_window_button.setToolTip(
            "Open the HiFi-Decode window with this tab's capture and settings.\n"
            "The window has its own Play, Pause and Stop, and the audio preview."
        )
        # The HiFi decoder tab: its page, the HiFi-Decode panel on it, and what
        # of the form the panel was last given.
        self._hifi_page: Optional[QWidget] = None
        self._hifi_panel = None
        self._hifi_given: dict = {}
        # Whether the HiFi decoder tab's decode was the last to say how it stands.
        self._hifi_status_last = False

        self.overwrite_check = QCheckBox("Allow overwrite (--overwrite)")
        self.debug_check = QCheckBox("Enable debug logging (--debug)")

        self.extra_args_edit = QLineEdit("")
        self.command_preview = QLineEdit("")
        self.command_preview.setReadOnly(True)

        self.start_button = QPushButton("Start")
        self.start_button.setToolTip(
            "Run the selected tool. Its output is shown on the Log tab.\n"
            "With a HiFi Decoder tab: its decode too, or alone, as Decode with the video on that tab sets."
        )
        self.pause_button = QPushButton("Pause")
        self.pause_button.setToolTip(
            "Hold what is running where it is, then let it go on.\n"
            "The memory it uses stays in use while it is held."
        )
        self.stop_button = QPushButton("Stop")
        self.stop_button.setToolTip(
            "End what is running.\n"
            "A video decode ends at once and its files keep the fields written up to then.\n"
            "A HiFi decode finishes its audio file with what it has decoded."
        )
        # What the started command is doing, at the right of the tab bar.
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._progress: Optional[DecodeProgress] = None
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(1000)
        self._status_timer.timeout.connect(self._on_status_tick)
        self.launch_tbc_tools_button = QPushButton("Launch tbc-analyse")
        self.close_button = QPushButton("Close")

        self._output_manually_set = False
        # Frequency text last filled in from a file name, so a later input can
        # replace it without overwriting a value the user typed.
        self._auto_frequency = ""
        # What the last file-name detection set: the profile and the other
        # fields it filled in.
        self._detected_profile = ""
        self._detected_fields: list[str] = []

        # Composite (CVBS) profile detection state: whether the currently
        # selected profile decodes the whole composite into the luma output
        # (single combined .tbc), the user's remembered chroma-checkbox choice
        # while a composite profile forces it off, and a debounce timer so
        # profile typing / profile-file edits do not run a subprocess per
        # keystroke.
        self._profile_composite: Optional[bool] = None
        # Whether the selected profile decodes a baseband CVBS capture, which
        # takes the CVBS options and none of the FM recording ones.
        self._profile_baseband: Optional[bool] = None
        # The standard of the selected profile's FM audio, "" when it has none
        # that hifi-decode decodes, None while it is not known.
        self._profile_fm_audio: Optional[str] = None
        self._chroma_user_checked: Optional[bool] = None
        self._composite_query_cache: dict[tuple[str, str], tuple[bool, bool, str]] = {}
        self._composite_check_timer = QTimer(self)
        self._composite_check_timer.setSingleShot(True)
        self._composite_check_timer.setInterval(250)
        self._composite_check_timer.timeout.connect(self._run_composite_check)

        self._build_layout()
        self._wire_events()
        self._refresh_tool_state()
        self._refresh_status()

        QTimer.singleShot(0, self._refresh_profiles)

    def _build_layout(self) -> None:
        root = QVBoxLayout()

        launch_form = QWidget()
        launch_layout = QGridLayout(launch_form)

        launch_layout.addWidget(QLabel("Tool"), 0, 0)
        launch_layout.addWidget(self.tool_combo, 0, 1, 1, 3)

        launch_layout.addWidget(QLabel("Input file"), 1, 0)
        launch_layout.addWidget(self.input_edit, 1, 1, 1, 2)
        launch_layout.addWidget(self.input_browse_button, 1, 3)

        launch_layout.addWidget(QLabel("Output base"), 2, 0)
        launch_layout.addWidget(self.output_edit, 2, 1, 1, 2)
        launch_layout.addWidget(self.output_browse_button, 2, 3)

        launch_layout.addWidget(QLabel("Profile"), 3, 0)
        launch_layout.addWidget(self.profile_selector, 3, 1, 1, 2)
        launch_layout.addWidget(self.refresh_profiles_button, 3, 3)

        # The params path shows beside its checkbox only while it is ticked;
        # an empty page holds its place otherwise, so nothing moves.
        self.params_stack = QStackedWidget()
        self.params_stack.addWidget(QWidget())
        self.params_stack.addWidget(self.params_file_edit)
        self.params_button_stack = QStackedWidget()
        self.params_button_stack.addWidget(QWidget())
        self.params_button_stack.addWidget(self.params_file_browse_button)
        for stack in (self.params_stack, self.params_button_stack):
            stack.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        launch_layout.addWidget(self.use_params_file_check, 4, 0)
        launch_layout.addWidget(self.params_stack, 4, 1, 1, 2)
        launch_layout.addWidget(self.params_button_stack, 4, 3)

        launch_layout.addWidget(QLabel("Frequency (MHz)"), 5, 0)
        launch_layout.addWidget(self.frequency_edit, 5, 1)
        launch_layout.addWidget(QLabel("Input format"), 5, 2)
        launch_layout.addWidget(self.input_format_combo, 5, 3)

        launch_layout.addWidget(QLabel("Threads (0 = serial)"), 6, 0)
        launch_layout.addWidget(self.threads_spin, 6, 1)
        launch_layout.addWidget(QLabel("MT distance size"), 6, 2)
        distance_row = QHBoxLayout()
        distance_row.setContentsMargins(0, 0, 0, 0)
        distance_row.addWidget(self.mt_distance_size_spin, 1)
        distance_row.addWidget(self.mt_distance_auto_check)
        launch_layout.addLayout(distance_row, 6, 3)

        launch_layout.addWidget(QLabel("x86-64 microarch level"), 7, 0)
        launch_layout.addWidget(self.microarch_combo, 7, 1, 1, 2)
        launch_layout.addWidget(self.microarch_locate_button, 7, 3)

        def labelled(*parts) -> QWidget:
            """A row of captions and fields; the fields share its spare width."""
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            for part in parts:
                if isinstance(part, str):
                    row_layout.addWidget(QLabel(part))
                else:
                    row_layout.addWidget(part, 1)
            return row

        # Four places hold an option of a tape profile and, in its stead for
        # a CVBS profile, one of a CVBS capture. Both sit in the place at once,
        # so it keeps its size and nothing moves when the profile changes.
        self.agc_gain_factor_row = labelled("AGC gain factor", self.agc_gain_factor_spin)
        self.option_stacks = []
        for row, column, tape_option, cvbs_option in (
            (9, 2, labelled("IRE0 adjust", self.ire0_adjust_combo), self.no_auto_sync_check),
            (10, 2, self.subdeemp_check, self.right_hand_hsync_check),
            (11, 0, self.chroma_track_phase_check, self.clamp_agc_check),
            (11, 2, labelled("FM audio notch Q", self.fm_notch_combo), self.agc_gain_factor_row),
        ):
            stack = QStackedWidget()
            stack.addWidget(tape_option)
            stack.addWidget(cvbs_option)
            stack.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            launch_layout.addWidget(stack, row, column, 1, 2)
            self.option_stacks.append(stack)

        launch_layout.addWidget(self.include_chroma_check, 8, 0, 1, 2)
        launch_layout.addWidget(self.include_metadata_check, 8, 2, 1, 2)
        launch_layout.addWidget(self.decode_hifi_check, 12, 2, 1, 2)
        launch_layout.addWidget(self.overwrite_check, 9, 0, 1, 2)
        launch_layout.addWidget(self.debug_check, 10, 0, 1, 2)
        launch_layout.addWidget(self.detect_from_name_check, 12, 0, 1, 2)

        launch_layout.addWidget(QLabel("Extra arguments"), 13, 0)
        launch_layout.addWidget(self.extra_args_edit, 13, 1, 1, 3)

        launch_layout.addWidget(QLabel("Command preview"), 14, 0)
        launch_layout.addWidget(self.command_preview, 14, 1, 1, 3)

        action_row = QHBoxLayout()
        action_row.addWidget(self.start_button)
        action_row.addWidget(self.pause_button)
        action_row.addWidget(self.stop_button)
        action_row.addWidget(self.launch_tbc_tools_button)
        action_row.addWidget(self.close_button)

        # The form is the first tab and the Log, with the output of the
        # started command, the last; Decode HiFi adds the HiFi decoder tab
        # between them. The tabs' pane is the one frame around a page.
        # The form keeps its height at the top of its page; the other tabs
        # take whatever height the window is given.
        form_page = QWidget()
        form_layout = QVBoxLayout(form_page)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.addWidget(launch_form)
        form_layout.addStretch(1)
        self.log_panel = LogPanel()
        self.tabs = QTabWidget()
        self.tabs.addTab(form_page, FORM_TAB)
        self.tabs.addTab(self.log_panel, LOG_TAB)
        self.log_panel.stateChanged.connect(self._on_log_state)
        self.log_panel.lineWritten.connect(self._on_log_line)

        # The status label is the right end of the tab bar, its text level
        # with the tabs' and clear of the pane's corner.
        self.status_label.setContentsMargins(0, 0, 6, 5)
        self.status_label.setFixedWidth(
            self.status_label.fontMetrics().horizontalAdvance(STATUS_WIDEST) + 18
        )
        self.tabs.setCornerWidget(self.status_label, Qt.Corner.TopRightCorner)

        root.setMenuBar(self._build_menu_bar())
        root.addWidget(self.tabs, 1)
        root.addLayout(action_row)
        self.setLayout(root)

    def _build_menu_bar(self) -> QMenuBar:
        bar = QMenuBar(self)

        file_menu = bar.addMenu("&File")
        open_input = QAction("Open input…", self)
        open_input.setShortcut(QKeySequence.StandardKey.Open)
        open_input.triggered.connect(self._browse_input_file)
        file_menu.addAction(open_input)
        choose_output = QAction("Choose output…", self)
        choose_output.triggered.connect(self._browse_output_path)
        file_menu.addAction(choose_output)
        open_params = QAction("Open params JSON…", self)
        open_params.triggered.connect(self._open_params_json)
        file_menu.addAction(open_params)
        file_menu.addSeparator()
        launch_analyse = QAction("Launch tbc-analyse", self)
        launch_analyse.triggered.connect(self._launch_tbc_tools)
        file_menu.addAction(launch_analyse)
        open_hifi = QAction("Open HiFi-Decode window", self)
        open_hifi.triggered.connect(self._open_hifi_window)
        file_menu.addAction(open_hifi)
        file_menu.addSeparator()
        quit_action = QAction("Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        update_menu = bar.addMenu("&Update")
        version_action = QAction(f"Version {VERSION}", self)
        version_action.setEnabled(False)
        update_menu.addAction(version_action)
        update_menu.addSeparator()
        self.check_updates_action = QAction("Check for updates…", self)
        self.check_updates_action.triggered.connect(lambda: self._check_updates(interactive=True))
        update_menu.addAction(self.check_updates_action)
        self.check_on_startup_action = QAction("Check at startup", self)
        self.check_on_startup_action.setCheckable(True)
        self.check_on_startup_action.setChecked(self._settings.value(
            "update/check_on_startup", True, type=bool
        ))
        self.check_on_startup_action.toggled.connect(
            lambda on: self._settings.setValue("update/check_on_startup", on)
        )
        update_menu.addAction(self.check_on_startup_action)
        releases = QAction("Open releases page", self)
        releases.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(decode_update.RELEASES_PAGE)))
        update_menu.addAction(releases)

        view_menu = bar.addMenu("&View")
        self._theme_group_actions = []
        for label, theme_value in (
            ("System", THEME_SYSTEM),
            ("Light", THEME_LIGHT),
            ("Dark", THEME_DARK),
        ):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(theme_value == self._theme)
            action.triggered.connect(lambda _checked=False, tv=theme_value: self._set_theme(tv))
            view_menu.addAction(action)
            self._theme_group_actions.append((action, theme_value))
        # Only one theme action checked at a time; sync on change.
        view_menu.aboutToShow.connect(self._sync_theme_actions)

        help_menu = bar.addMenu("&Help")
        for label, url in HELP_LINKS:
            link = QAction(label, self)
            link.setStatusTip(url)
            link.setToolTip(url)
            link.triggered.connect(lambda _checked=False, url=url: QDesktopServices.openUrl(QUrl(url)))
            help_menu.addAction(link)
        help_menu.setToolTipsVisible(True)
        help_menu.addSeparator()
        # tape-decode's commands, from the help of the binary the launcher
        # runs, so each build lists its own: filled when the Help menu opens.
        self.commands_menu = help_menu.addMenu("tape-decode commands")
        self.commands_menu.setToolTipsVisible(True)
        help_menu.aboutToShow.connect(self._fill_commands_menu)
        return bar

    def _reference(self) -> CommandReferenceWindow:
        if self._command_reference is None:
            self._command_reference = CommandReferenceWindow(self)
        return self._command_reference

    def _fill_commands_menu(self) -> None:
        """Fill the tape-decode commands submenu once. A binary that cannot be
        run leaves an entry saying why, and is asked again at the next opening."""
        if self._commands_menu_filled:
            return
        menu = self.commands_menu
        menu.clear()
        try:
            commands = self._reference().commands()
        except Exception as exc:
            failed = menu.addAction("tape-decode could not be run…")
            failed.triggered.connect(
                lambda _checked=False, why=str(exc): QMessageBox.critical(self, "tape-decode commands", why)
            )
            return
        overview = menu.addAction("Command reference…")
        overview.setToolTip("tape-decode --help and the help of every command")
        overview.triggered.connect(lambda: self._reference().show_command(""))
        menu.addSeparator()
        for name, summary in commands:
            action = menu.addAction(name)
            action.setToolTip(summary)
            action.triggered.connect(lambda _checked=False, name=name: self._reference().show_command(name))
        self._commands_menu_filled = True

    def _sync_theme_actions(self) -> None:
        """Tick the View menu entry of the theme in use, and only that one."""
        for action, theme_value in self._theme_group_actions:
            action.setChecked(theme_value == self._theme)

    def _set_theme(self, theme: str) -> None:
        """Switch to a View menu theme and keep the choice for the next start."""
        self._theme = theme
        self._settings.setValue(THEME_SETTING_KEY, theme)
        apply_theme(QApplication.instance(), theme)
        self._sync_theme_actions()

    def _on_color_scheme_changed(self, _scheme) -> None:
        if self._theme == THEME_SYSTEM:
            apply_theme(QApplication.instance(), THEME_SYSTEM)

    def _open_params_json(self) -> None:
        self.use_params_file_check.setChecked(True)
        self._browse_params_file()

    def _wire_events(self) -> None:
        self.tool_combo.currentIndexChanged.connect(self._refresh_tool_state)
        self.input_edit.textChanged.connect(self._on_input_changed)
        self.output_edit.textChanged.connect(self._refresh_tool_state)
        self.output_edit.textEdited.connect(self._on_output_edited)
        self.profile_selector.profileChanged.connect(self._refresh_tool_state)
        self.use_params_file_check.toggled.connect(self._refresh_tool_state)
        self.params_file_edit.textChanged.connect(self._refresh_tool_state)
        # Composite (CVBS) profile detection: re-check whenever the profile
        # selection or profile-file path may have changed (debounced).
        self.profile_selector.profileChanged.connect(self._schedule_composite_check)
        self.use_params_file_check.toggled.connect(self._schedule_composite_check)
        self.params_file_edit.textChanged.connect(self._schedule_composite_check)
        self.frequency_edit.textChanged.connect(self._refresh_tool_state)
        self.input_format_combo.currentIndexChanged.connect(self._refresh_tool_state)
        self.threads_spin.valueChanged.connect(self._refresh_tool_state)
        self.mt_distance_size_spin.valueChanged.connect(self._refresh_tool_state)
        self.mt_distance_auto_check.toggled.connect(self._refresh_tool_state)
        self.include_chroma_check.toggled.connect(self._refresh_tool_state)
        self.include_metadata_check.toggled.connect(self._refresh_tool_state)
        self.ire0_adjust_combo.currentIndexChanged.connect(self._refresh_tool_state)
        self.fm_notch_combo.currentIndexChanged.connect(self._refresh_tool_state)
        self.chroma_track_phase_check.toggled.connect(self._refresh_tool_state)
        self.detect_from_name_check.toggled.connect(
            lambda _checked: self._on_input_changed(self.input_edit.text())
        )
        self.overwrite_check.toggled.connect(self._refresh_tool_state)
        self.debug_check.toggled.connect(self._refresh_tool_state)
        self.decode_hifi_check.toggled.connect(self._refresh_tool_state)
        self.hifi_with_video_check.toggled.connect(self._refresh_tool_state)
        self.subdeemp_check.toggled.connect(self._refresh_tool_state)
        self.clamp_agc_check.toggled.connect(self._refresh_tool_state)
        self.agc_gain_factor_spin.valueChanged.connect(self._refresh_tool_state)
        self.no_auto_sync_check.toggled.connect(self._refresh_tool_state)
        self.right_hand_hsync_check.toggled.connect(self._refresh_tool_state)
        self.extra_args_edit.textChanged.connect(self._refresh_tool_state)

        self.refresh_profiles_button.clicked.connect(self._refresh_profiles)
        self.input_browse_button.clicked.connect(self._browse_input_file)
        self.output_browse_button.clicked.connect(self._browse_output_path)
        self.params_file_browse_button.clicked.connect(self._browse_params_file)
        self.microarch_combo.currentIndexChanged.connect(self._refresh_tool_state)
        self.microarch_locate_button.clicked.connect(self._locate_level_binary)
        self.start_button.clicked.connect(self._start_selected_tool)
        self.pause_button.clicked.connect(self._pause_or_resume)
        self.stop_button.clicked.connect(self._stop)
        self.hifi_window_button.clicked.connect(self._open_hifi_window_from_tab)
        self.launch_tbc_tools_button.clicked.connect(self._launch_tbc_tools)
        self.close_button.clicked.connect(self.close)
        self.setWindowTitle(f"Decode Launcher {VERSION}")
        if self.check_on_startup_action.isChecked() and not os.environ.get(
            "DECODE_RUST_GUI_NO_UPDATE_CHECK"
        ):
            QTimer.singleShot(1500, lambda: self._check_updates(interactive=False))

    def _selected_tool(self) -> ToolSpec:
        return self._tools[self.tool_combo.currentIndex()]

    def _is_decode_tool(self) -> bool:
        return self._selected_tool().decodes_video

    def _refresh_profiles(self) -> None:
        current = self.profile_selector.profile() or DEFAULT_PROFILE
        profiles = load_profiles() or [DEFAULT_PROFILE]
        self.profile_selector.set_profiles(profiles, current)
        self._schedule_composite_check()
        self._refresh_tool_state()

    def _check_updates(self, *, interactive: bool) -> None:
        """Query the latest GitHub release off the UI thread. Interactive
        checks report every outcome; the startup check only reports a newer
        release."""
        import threading

        def work() -> None:
            try:
                result = decode_update.update_available()
                error = ""
            except Exception as exc:  # network failure must never disturb the UI
                result, error = None, str(exc)
            self._update_result.emit(interactive, result, error)

        self.check_updates_action.setEnabled(False)
        threading.Thread(target=work, daemon=True).start()

    def _on_update_result(self, interactive: bool, result: object, error: str) -> None:
        self.check_updates_action.setEnabled(True)
        if result:
            tag, url = result
            box = QMessageBox.question(
                self,
                "Update available",
                f"{tag} is available (you have {VERSION}).\n\nOpen the download page?",
            )
            if box == QMessageBox.StandardButton.Yes:
                QDesktopServices.openUrl(QUrl(url))
        elif interactive:
            if error:
                QMessageBox.warning(self, "Update check failed", error)
            else:
                QMessageBox.information(self, "Up to date", f"Version {VERSION} is the latest release.")

    def _refresh_tool_state(self) -> None:
        tool = self._selected_tool()
        decode_selected = tool.decodes_video
        self.profile_selector.set_only_format(tool.format)
        params_selected = decode_selected and self.use_params_file_check.isChecked()
        composite = decode_selected and self._profile_composite is True
        baseband = decode_selected and self._profile_baseband is True

        for widget in (
            self.input_edit,
            self.input_browse_button,
            self.output_edit,
            self.output_browse_button,
            self.frequency_edit,
            self.input_format_combo,
            self.threads_spin,
            self.overwrite_check,
            self.debug_check,
            self.profile_selector,
            self.refresh_profiles_button,
            self.use_params_file_check,
            self.detect_from_name_check,
        ):
            widget.setEnabled(decode_selected)
        if tool.subcommand == HIFI_WINDOW_TOOL:
            # The window takes the capture and sets everything else itself.
            self.input_edit.setEnabled(True)
            self.input_browse_button.setEnabled(True)
        self.include_metadata_check.setEnabled(decode_selected)
        audio_with_video = decode_selected and bool(self._fm_audio_with_video())
        self.decode_hifi_check.setEnabled(audio_with_video)
        self._refresh_hifi_tab(audio_with_video and self.decode_hifi_check.isChecked())

        # A baseband CVBS capture is no FM recording: the level adjustment is
        # its auto sync, and it has no FM audio carriers, colour-under track
        # phase or emphasis. The CVBS options take those options' places.
        for stack in self.option_stacks:
            stack.setCurrentIndex(1 if baseband else 0)
        for widget in (
            self.ire0_adjust_combo,
            self.fm_notch_combo,
            self.chroma_track_phase_check,
            self.subdeemp_check,
        ):
            widget.setEnabled(decode_selected and not baseband)
        # The clamp + AGC measures the levels itself, so the fixed levels do
        # not go with it.
        gain_on = baseband and self.clamp_agc_check.isChecked()
        self.clamp_agc_check.setEnabled(baseband)
        self.right_hand_hsync_check.setEnabled(baseband)
        self.no_auto_sync_check.setEnabled(baseband and not gain_on)
        self.agc_gain_factor_row.setEnabled(gain_on)

        # The chroma checkbox is handled separately: composite (CVBS) profiles
        # such as SMPTE Type C and Quadruplex decode the whole composite into
        # the luma output (single combined .tbc), so a separate chroma output
        # does not apply to them.
        self._apply_chroma_check_state(decode_selected, composite)

        page = 1 if self.use_params_file_check.isChecked() else 0
        self.params_stack.setCurrentIndex(page)
        self.params_button_stack.setCurrentIndex(page)
        self.params_file_edit.setEnabled(params_selected)
        self.params_file_browse_button.setEnabled(params_selected)
        mt_on = decode_selected and self.threads_spin.value() > 0
        self.mt_distance_auto_check.setEnabled(mt_on)
        self.mt_distance_size_spin.setEnabled(mt_on and not self.mt_distance_auto_check.isChecked())
        if mt_on and self.mt_distance_auto_check.isChecked():
            self._apply_auto_mt_distance()

        self.command_preview.setText(self._preview_command(tool))
        self.tool_combo.setToolTip(tool.notes)
        self._refresh_transport()
        detected = list(self._detected_fields)
        if self._detected_profile:
            detected.insert(0, f"profile {self._detected_profile}")
        tip = DETECT_FROM_NAME_TIP
        if detected:
            tip += "\n\nDetected from the current file name: " + ", ".join(detected) + "."
        self.detect_from_name_check.setToolTip(tip)

    def _input_rate_mhz(self) -> float:
        """The RF rate the decode will use: the typed frequency, else the FLAC
        header, else tape-decode's 40 MHz default."""
        typed = self.frequency_edit.text().strip()
        try:
            return float(typed) if typed else self._header_rate_mhz() or 40.0
        except ValueError:
            return self._header_rate_mhz() or 40.0

    def _header_rate_mhz(self) -> Optional[float]:
        if self.input_format_combo.currentText() != "flac":
            return None
        info = flac_streaminfo(self.input_edit.text().strip())
        return info[0] if info else None

    def _params_file(self) -> str:
        if not self.use_params_file_check.isChecked():
            return ""
        return self.params_file_edit.text().strip()

    def _params_field_rate_hz(self) -> Optional[float]:
        """Twice the params file's FPS, when it overrides the profile's."""
        path = self._params_file()
        return params_field_rate_hz(path) if path else None

    def _apply_auto_mt_distance(self) -> None:
        threads = self.threads_spin.value()
        rate_mhz = self._input_rate_mhz()
        system = decode_detect.split_profile_name(self.profile_selector.profile())[0]
        field_rate = self._params_field_rate_hz() or decode_detect.field_rate_hz(system)
        samples_per_field = rate_mhz * 1e6 / field_rate
        memory = available_memory_bytes()
        samples = input_sample_count(
            self.input_edit.text().strip(), self.input_format_combo.currentText()
        )
        total_fields = int(samples / samples_per_field) if samples else None
        distance = auto_mt_distance_size(threads, samples_per_field, memory, total_fields)
        self.mt_distance_size_spin.blockSignals(True)
        self.mt_distance_size_spin.setValue(distance)
        self.mt_distance_size_spin.blockSignals(False)
        peak_gb = mt_peak_bytes(threads, distance, samples_per_field) / 1024**3
        lines = [
            f"Auto: {distance} fields",
            f"{threads} threads, {rate_mhz:g} MHz at {field_rate:g} fields/s "
            f"({samples_per_field / 1000:.0f}k samples/field)",
            f"Estimated peak memory {peak_gb:.1f} GB",
        ]
        if memory:
            lines.append(f"Available memory {memory / 1024**3:.1f} GB (half is budgeted)")
        if total_fields:
            lines.append(f"Input length {total_fields} fields")
        self.mt_distance_size_spin.setToolTip("\n".join(lines))

    def _apply_chroma_check_state(self, decode_selected: bool, composite: bool) -> None:
        check = self.include_chroma_check
        if decode_selected and composite:
            # Remember the user's choice only when first forced off, so
            # switching back to a colour-under profile restores it.
            if self._chroma_user_checked is None:
                self._chroma_user_checked = check.isChecked()
            check.blockSignals(True)
            check.setChecked(False)
            check.blockSignals(False)
            check.setEnabled(False)
            check.setToolTip(
                "CVBS/composite profile (e.g. SMPTE Type C, Quadruplex): the\n"
                "luma .tbc contains the combined composite signal, so a single\n"
                ".tbc is written and there is no separate _chroma.tbc."
            )
        else:
            if self._chroma_user_checked is not None:
                check.blockSignals(True)
                check.setChecked(self._chroma_user_checked)
                check.blockSignals(False)
                self._chroma_user_checked = None
            check.setEnabled(decode_selected)
            check.setToolTip("")

    def _schedule_composite_check(self) -> None:
        """(Re)start the debounce timer for the composite-profile check."""
        self._composite_check_timer.start()

    def _composite_check_key(self) -> Optional[tuple[str, str]]:
        """Selection key for the composite check: the profile name and the
        params file in use ("" for none)."""
        name = self.profile_selector.profile()
        return (name, self._params_file()) if name else None

    def _run_composite_check(self) -> None:
        """Resolve whether the current selection is a composite (CVBS) profile
        and refresh the tool state (chroma checkbox, preview, note)."""
        key = self._composite_check_key()
        if key is None:
            self._profile_composite = self._profile_baseband = self._profile_fm_audio = None
        else:
            cached = self._composite_query_cache.get(key)
            if cached is None:
                name, params = key
                try:
                    data = flattened_profile(name, params_file=params or None, timeout_seconds=10)
                except Exception:
                    data = None
                if data is not None:
                    cached = (
                        flattened_is_composite(data),
                        flattened_is_baseband(data),
                        flattened_fm_audio_system(data) or "",
                    )
                    if not params:
                        # Embedded profiles are fixed for the session; a params
                        # file can change on disk, so only plain profiles are cached.
                        self._composite_query_cache[key] = cached
            self._profile_composite, self._profile_baseband, self._profile_fm_audio = cached or (
                None,
                None,
                None,
            )
        self._refresh_tool_state()

    def _infer_default_output_base(self, input_path: str) -> str:
        if not input_path.strip():
            return ""
        path = Path(input_path.strip()).expanduser()
        parent = path.parent if path.parent.as_posix() != "." else Path.cwd()
        stem = path.stem or path.name
        return str(parent / stem)

    def _on_input_changed(self, value: str) -> None:
        if not self._output_manually_set:
            self.output_edit.setText(self._infer_default_output_base(value))
        self._apply_name_detection(value)
        self._refresh_tool_state()

    def _apply_name_detection(self, value: str) -> None:
        self._detected_profile = ""
        self._detected_fields = []
        if not value.strip() or not self.detect_from_name_check.isChecked():
            return
        found = decode_detect.detect(
            value, self.profile_selector.profiles(), self.profile_selector.profile()
        )
        applied = self._detected_fields
        if found.profile and self.profile_selector.set_profile(found.profile):
            self._detected_profile = found.profile
        if found.input_format and self.input_format_combo.findText(found.input_format) >= 0:
            self.input_format_combo.setCurrentText(found.input_format)
            applied.append(f"input format {found.input_format}")
        current_freq = self.frequency_edit.text().strip()
        if found.frequency_mhz and current_freq in ("", self._auto_frequency):
            self.frequency_edit.setText(found.frequency_mhz)
            self._auto_frequency = found.frequency_mhz
            applied.append(f"{found.frequency_mhz} MHz")
        elif not found.frequency_mhz and current_freq and current_freq == self._auto_frequency:
            self.frequency_edit.clear()
            self._auto_frequency = ""

    def _on_output_edited(self, value: str) -> None:
        self._output_manually_set = bool(value.strip())

    def _derive_output_paths(self, output_base: str) -> tuple[str, str, str]:
        output_base = output_base.strip()
        if not output_base:
            return "", "", ""
        if output_base.lower().endswith(".tbc"):
            luma = output_base
            base = output_base[: -len(".tbc")]
        else:
            luma = f"{output_base}.tbc"
            base = output_base
        chroma = f"{base}_chroma.tbc"
        metadata = f"{base}.tbc.json"
        return luma, chroma, metadata

    def _build_decode_args(self, subcommand: str, *, strict: bool) -> list[str]:
        args = [subcommand]
        input_path = self.input_edit.text().strip()
        output_base = self.output_edit.text().strip()
        luma_out, chroma_out, metadata_out = self._derive_output_paths(output_base)

        if strict:
            if not input_path:
                raise RuntimeError("Select an input file.")
            if not output_base:
                raise RuntimeError("Select an output base path.")

        if luma_out:
            args += ["--luma-out", luma_out]
        # Composite (CVBS) profiles write a single combined .tbc: no chroma
        # output even if the check state is somehow still set.
        if chroma_out and self.include_chroma_check.isChecked() and not self._profile_composite:
            args += ["--chroma-out", chroma_out]
        if metadata_out and self.include_metadata_check.isChecked():
            args += ["--metadata-out", metadata_out]

        frequency = self.frequency_edit.text().strip()
        if frequency:
            args += ["--frequency", frequency]

        input_format = self.input_format_combo.currentText().strip()
        if input_format:
            args += ["--input-format", input_format]

        threads = self.threads_spin.value()
        if threads > 0:
            args += ["--mt-threads", str(threads)]
            args += ["--mt-distance-size", str(self.mt_distance_size_spin.value())]

        if self.overwrite_check.isChecked():
            args.append("--overwrite")
        if self.debug_check.isChecked():
            args.append("--debug")
        if self._profile_baseband:
            if self.clamp_agc_check.isChecked():
                args.append("--clamp-agc")
                gain_factor = self.agc_gain_factor_spin.value()
                if abs(gain_factor - 1.0) > 1e-9:
                    args += ["--agc-gain-factor", f"{gain_factor:.2f}"]
            elif self.no_auto_sync_check.isChecked():
                # fixed levels take the capture as recorded, unclamped
                args.append("--no-auto-sync")
            else:
                args.append("--no-clamp-agc")
            if self.right_hand_hsync_check.isChecked():
                args.append("--right-hand-hsync")
        else:
            ire0_value = IRE0_ADJUST_OPTIONS[self.ire0_adjust_combo.currentIndex()][1]
            if ire0_value:
                args += ["--ire0-adjust", ire0_value]
            notch_value = FM_AUDIO_NOTCH_OPTIONS[self.fm_notch_combo.currentIndex()][1]
            if notch_value is not None:
                args += ["--fm-audio-notch", notch_value]
            if self.chroma_track_phase_check.isChecked():
                args.append("--detect-chroma-track-phase")
            if self.subdeemp_check.isChecked():
                args.append("--subdeemp")

        profile = self.profile_selector.profile()
        if strict and not profile:
            raise RuntimeError("Select a profile.")
        if profile:
            args += ["--profile", profile]
        if self.use_params_file_check.isChecked():
            params_file = self.params_file_edit.text().strip()
            if strict and not params_file:
                raise RuntimeError("Select a params JSON file or untick Use params JSON file.")
            if params_file:
                args += ["--params-file", params_file]

        extra = self.extra_args_edit.text().strip()
        if extra:
            extra_args = _split_user_args(extra, strict=strict)
            if _arg_writes_raw_output_to_stdout(extra_args):
                raise RuntimeError(
                    "Decode Launcher cannot use --luma-out - / --chroma-out - in Extra arguments. "
                    "Use Output base file paths in the form, or run a manual shell pipeline outside launcher."
                )
            args += extra_args

        if input_path:
            args.append(input_path)

        return args

    def _derive_hifi_output(self, output_base: str) -> str:
        """The HiFi Decoder tab's audio file for an output base. A base that
        names an audio file is that file; any other gains "_audio.flac", so
        the default base, the capture's own name, does not name the capture."""
        output_base = output_base.strip()
        if not output_base or output_base.lower().endswith(HIFI_AUDIO_SUFFIXES):
            return output_base
        return f"{output_base}_audio.flac"

    def _selected_microarch_level(self) -> str:
        """Return the normalized level for the currently-selected combo entry,
        or MICROARCH_AUTO for index 0."""
        index = self.microarch_combo.currentIndex()
        if 0 <= index < len(MICROARCH_UI_OPTIONS):
            return normalize_microarch_level(MICROARCH_UI_OPTIONS[index][1])
        return MICROARCH_AUTO

    def _build_command(self, tool: ToolSpec, *, strict: bool) -> list[str]:
        level = self._selected_microarch_level()
        if tool.decodes_video:
            return build_tape_decode_command(
                self._build_decode_args(tool.subcommand, strict=strict), level=level
            )

        extra = self.extra_args_edit.text().strip()
        extra_args = _split_user_args(extra, strict=strict) if extra else []
        return build_tape_decode_command(
            [tool.subcommand] + extra_args, level=level
        )

    def _apply_host_level(self, host_level: str) -> None:
        """Name the CPU's level in the Auto entry and grey out the levels above
        it: a build past the CPU's level faults with an illegal instruction."""
        self.microarch_combo.setItemText(0, f"Auto ({host_level} on this CPU)")
        model = self.microarch_combo.model()
        for index, (_label, value) in enumerate(MICROARCH_UI_OPTIONS):
            if value and MICROARCH_LEVELS.index(value) > MICROARCH_LEVELS.index(host_level):
                item = model.item(index)
                item.setEnabled(False)
                item.setToolTip(f"Needs a CPU at {value}; this one is {host_level}.")
        self.microarch_combo.setToolTip(
            f"This CPU and OS run up to {host_level} (from tape-decode cpu-level).\n"
            "Auto uses the highest bundled build up to that level."
        )

    def _preview_command(self, tool: ToolSpec) -> str:
        if tool.subcommand == HIFI_WINDOW_TOOL:
            return "[opens the HiFi-Decode window, which runs tape-decode hifi-decode from its own controls]"
        level = self._selected_microarch_level()
        try:
            command = self._build_command(tool, strict=False)
            joined = _shell_join_platform(command)
        except Exception as exc:
            preview = f"[preview unavailable] {exc}"
        else:
            suffix_parts = []
            if level:
                try:
                    resolved = resolve_tape_decode_prefix(level=level)
                    if resolved:
                        suffix_parts.append(f"bin: {resolved[0]}")
                except FileNotFoundError:
                    suffix_parts.append(
                        f"binary for {level} not built"
                    )
            if level:
                suffix_parts.append(
                    f"RUSTFLAGS=-C target-cpu={microarch_target_cpu(level)}"
                )
                target_dir = microarch_target_dir(level)
                if target_dir:
                    suffix_parts.append(f"CARGO_TARGET_DIR={target_dir}")
            if tool.decodes_video and self._hifi_starts_with_video():
                suffix_parts.append("also starts the HiFi Decoder tab")
            preview = joined
            if suffix_parts:
                preview = f"{joined}    [{'  '.join(suffix_parts)}]"
        return preview

    def _effective_working_directory(self) -> Path:
        input_path = self.input_edit.text().strip()
        if input_path:
            candidate = Path(input_path).expanduser()
            parent = candidate.parent
            if parent.is_dir():
                return parent.resolve()
        return Path(os.getcwd()).resolve()

    def _browse_input_file(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select input RF file",
            self.input_edit.text().strip() or str(self._effective_working_directory()),
            "RF captures (*.flac *.lds *.u8 *.s8 *.s16le *.u16le *.f32le *.raw *.bin);;All files (*)",
        )
        if selected:
            self.input_edit.setText(selected)

    def _browse_output_path(self) -> None:
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Select output base name",
            self.output_edit.text().strip() or str(self._effective_working_directory()),
        )
        if selected:
            self._output_manually_set = True
            self.output_edit.setText(selected)

    def _browse_params_file(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select params JSON file",
            self.params_file_edit.text().strip() or str(self._effective_working_directory()),
            "JSON files (*.json);;All files (*)",
        )
        if selected:
            self.params_file_edit.setText(selected)

    def _output_to_tbc_candidate(self, output_value: str) -> Optional[Path]:
        if not output_value.strip():
            return None

        output_path = Path(output_value.strip()).expanduser()
        if not output_path.is_absolute():
            output_path = self._effective_working_directory() / output_path
        output_path = output_path.resolve(strict=False)

        if output_path.suffix.lower() in {".tbc", ".lds"}:
            return output_path
        return Path(str(output_path) + ".tbc")

    def _candidate_tbc_path(self) -> Optional[Path]:
        tbc_path = self._output_to_tbc_candidate(self.output_edit.text())
        if tbc_path is None:
            return None
        if tbc_path.exists():
            return tbc_path
        if self._is_decode_tool():
            return tbc_path
        return None

    def _candidate_tbc_tool_names(self) -> list[str]:
        if os.name == "nt":
            return ["ld-analyse.exe", "tbc-analyse.exe", "tbc-tools.exe"]
        if sys.platform == "darwin":
            return ["ld-analyse", "tbc-analyse", "tbc-tools"]
        return [
            "ld-analyse",
            "tbc-analyse",
            "tbc-tools",
            "tbc-tools.AppImage",
            "tbc-tools.appimage",
            "tbc-tools-x86_64.AppImage",
            "tbc-tools-x86_64.appimage",
            "tbc-tools-aarch64.AppImage",
            "tbc-tools-aarch64.appimage",
        ]

    def _existing_parent_dir(self, raw_path: str) -> Optional[Path]:
        if not raw_path.strip():
            return None
        candidate = Path(raw_path.strip()).expanduser()
        parent = candidate.parent
        if parent.is_dir():
            return parent.resolve()
        return None

    def _candidate_tbc_search_roots(self) -> list[Path]:
        roots: list[Path] = [self._effective_working_directory()]
        input_parent = self._existing_parent_dir(self.input_edit.text())
        output_parent = self._existing_parent_dir(self.output_edit.text())
        if input_parent is not None:
            roots.append(input_parent)
        if output_parent is not None:
            roots.append(output_parent)

        if os.name == "nt":
            roots.extend(
                [
                    Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
                    Path.home() / "AppData" / "Local" / "Programs",
                ]
            )
        elif sys.platform == "darwin":
            roots.extend(
                [
                    Path("/Applications"),
                    Path.home() / "Applications",
                    Path("/opt/homebrew/bin"),
                    Path("/usr/local/bin"),
                    Path("/usr/bin"),
                ]
            )
        else:
            roots.extend(
                [
                    Path("/usr/local/bin"),
                    Path("/usr/bin"),
                    Path("/opt"),
                    Path.home() / "Applications",
                    Path.home() / "bin",
                ]
            )

        deduped: list[Path] = []
        seen: set[str] = set()
        for root in roots:
            key = str(root.resolve(strict=False))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(root)
        return deduped

    def _find_tbc_tools_executable(self) -> Optional[Path]:
        names = self._candidate_tbc_tool_names()

        for name in names:
            on_path = shutil.which(name)
            if on_path:
                return Path(on_path)

        for root in self._candidate_tbc_search_roots():
            for name in names:
                direct = root / name
                if direct.is_file():
                    return direct

                in_tbc_tools_dir = root / "tbc-tools" / name
                if in_tbc_tools_dir.is_file():
                    return in_tbc_tools_dir

            if sys.platform == "darwin":
                mac_candidates = [
                    root / "tbc-tools.app" / "Contents" / "MacOS" / "ld-analyse",
                    root / "tbc-tools.app" / "Contents" / "MacOS" / "tbc-tools",
                    root / "ld-analyse.app" / "Contents" / "MacOS" / "ld-analyse",
                ]
                for candidate in mac_candidates:
                    if candidate.is_file():
                        return candidate

        return None

    def _macos_app_bundle_for_binary(self, executable: Path) -> Optional[Path]:
        if sys.platform != "darwin":
            return None
        for parent in executable.resolve(strict=False).parents:
            if parent.suffix.lower() == ".app":
                return parent
        return None

    def _locate_level_binary(self) -> None:
        level = self._selected_microarch_level()
        try:
            prefix = resolve_tape_decode_prefix(level=level)
        except FileNotFoundError as exc:
            QMessageBox.information(
                self,
                "Binary location",
                f"No tape-decode binary found for level {level or 'Auto'}.\n\n"
                f"{exc}\n\n"
                "Use the x86-64 microarch level selector to pick Auto, or build the binary for the chosen level outside the launcher.",
            )
            return
        path = prefix[0] if prefix else ""
        if not path:
            QMessageBox.information(self, "Binary location", "No binary resolved.")
            return
        QMessageBox.information(
            self,
            "Binary location",
            f"Level: {level or 'Auto'}\nBinary: {path}",
        )

    def _launch_tbc_tools(self) -> None:
        executable = self._find_tbc_tools_executable()
        if executable is None:
            QMessageBox.critical(
                self,
                "tbc-analyse not found",
                "Could not find tbc-analyse (tbc-tools) in PATH or standard install locations.",
            )
            return

        tbc_candidate = self._candidate_tbc_path()
        app_bundle = self._macos_app_bundle_for_binary(executable)
        if app_bundle is not None:
            command = ["open", "-a", str(app_bundle)]
            if tbc_candidate is not None:
                command += ["--args", str(tbc_candidate)]
        else:
            command = [str(executable)]
            if tbc_candidate is not None:
                command.append(str(tbc_candidate))

        try:
            with host_dll_search_path():
                subprocess.Popen(
                    command,
                    cwd=str(self._effective_working_directory()),
                    env=child_environment(),
                )
        except Exception as exc:
            QMessageBox.critical(self, "Launch failed", str(exc))

    def _selected_microarch_env(self) -> Optional[dict[str, str]]:
        """Return env exports for the selected level, or None on Auto."""
        level = self._selected_microarch_level()
        if not level:
            return None
        env: dict[str, str] = {
            "RUSTFLAGS": f"-C target-cpu={microarch_target_cpu(level)}",
        }
        target_dir = microarch_target_dir(level)
        if target_dir:
            env["CARGO_TARGET_DIR"] = target_dir
        return env

    def _fm_audio_with_video(self) -> str:
        """The FM audio the selected profile's capture holds beside the video:
        "video8_afm", "beta_hifi" or "" for none. NTSC Betamax and SuperBeta
        tapes may carry HiFi whichever of their video profiles is selected."""
        if self._profile_fm_audio in ("video8_afm", "beta_hifi"):
            return self._profile_fm_audio
        system, fmt, _speed = decode_detect.split_profile_name(self.profile_selector.profile())
        return "beta_hifi" if system == "NTSC" and fmt in ("BETAMAX", "SUPERBETA") else ""

    def _refresh_hifi_tab(self, wanted: bool) -> None:
        """Add or take away the HiFi decoder tab, and give its panel the
        form's capture. A tab whose decode is running stays until it ends."""
        shown = self._hifi_page is not None and self.tabs.indexOf(self._hifi_page) >= 0
        # The page in view stays in view, whatever its place becomes; the
        # form takes over from a HiFi decoder tab that goes.
        if wanted and not shown:
            if self._hifi_page is None:
                self._create_hifi_page()
            self.tabs.insertTab(self.tabs.indexOf(self.log_panel), self._hifi_page, HIFI_TAB)
        elif shown and not wanted and not self._hifi_panel.busy():
            if self.tabs.currentWidget() is self._hifi_page:
                self.tabs.setCurrentIndex(0)
            self.tabs.removeTab(self.tabs.indexOf(self._hifi_page))
        if wanted:
            self._give_hifi_panel()

    def _create_hifi_page(self) -> None:
        from decode_hifi_gui import HifiDecodeWindow

        panel = HifiDecodeWindow(level=self._selected_microarch_level, embedded=True)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        top_row = QHBoxLayout()
        top_row.addWidget(self.hifi_with_video_check)
        top_row.addStretch(1)
        top_row.addWidget(self.hifi_window_button)
        layout.addLayout(top_row)
        layout.addWidget(panel, 1)
        self._hifi_page = page
        self._hifi_panel = panel
        # The tab of a decode that ended may no longer be wanted.
        panel.transportChanged.connect(lambda _state: self._refresh_tool_state())
        panel.decodeStarted.connect(self._on_hifi_started)
        panel.logLine.connect(self._on_hifi_log_line)
        panel.statusChanged.connect(self._on_hifi_status)
        panel.decodeEnded.connect(self._on_hifi_ended)

    def _give_hifi_panel(self) -> None:
        """Hand the HiFi decoder tab what the form states: the capture, the
        format and TV standard of the profile, a typed sample rate and the
        audio file of the output base. Each is handed over when it changes,
        so what is set on the tab afterwards stays; nothing is while it decodes."""
        from decode_hifi_gui import FORMAT_8MM, FORMAT_BETAMAX

        panel = self._hifi_panel
        if panel is None or panel.busy():
            return
        given = self._hifi_given
        capture = self.input_edit.text().strip()
        if given.get("capture") != capture:
            given.clear()
            given["capture"] = capture
            panel.set_input_file(capture)

        profile = self.profile_selector.profile()
        audio = self._fm_audio_with_video()
        if given.get("profile") != (profile, audio):
            given["profile"] = (profile, audio)
            system = decode_detect.split_profile_name(profile)[0]
            panel.format_combo.setCurrentText(FORMAT_BETAMAX if audio == "beta_hifi" else FORMAT_8MM)
            standard = "NTSC" if system in decode_detect.SYSTEMS_525 else "PAL"
            if panel.standard_combo.findText(standard) >= 0:
                panel.standard_combo.setCurrentText(standard)

        frequency = self.frequency_edit.text().strip()
        if given.get("frequency") != frequency:
            given["frequency"] = frequency
            try:
                panel.set_input_sample_rate_mhz(float(frequency))
            except ValueError:
                pass

        output = self._derive_hifi_output(self.output_edit.text())
        if given.get("output") != output:
            given["output"] = output
            if output and not panel.output_chosen:
                panel.file_output_textbox.setText(output)

    def _hifi_starts_with_video(self) -> bool:
        """Whether starting the video decode also starts the HiFi decoder tab."""
        return (
            self._is_decode_tool()
            and self._hifi_page is not None
            and self.tabs.indexOf(self._hifi_page) >= 0
            and self.hifi_with_video_check.isChecked()
        )

    def _start_hifi_with_video(self) -> bool:
        """Start the HiFi decoder tab's decode. False, with the reason shown,
        when it did not start."""
        self._give_hifi_panel()
        # The form's overwrite choice is the audio file's too.
        if self._hifi_panel.start_decode(confirm_overwrite=not self.overwrite_check.isChecked()):
            return True
        self.tabs.setCurrentWidget(self._hifi_page)
        return False

    def _on_hifi_started(self, command: list) -> None:
        self.log_panel.write_line(HIFI_LOG_SOURCE, f"$ {_shell_join_platform(command)}", NOTICE)

    def _on_hifi_log_line(self, level: str, message: str) -> None:
        style = FAILURE if level == "ERROR" else WARNING if level == "WARN" else PLAIN
        self.log_panel.write_line(HIFI_LOG_SOURCE, f"{level} {message}" if level else message, style)

    def _on_hifi_status(self, _text: str) -> None:
        self._hifi_status_last = True
        self._refresh_status()

    def _on_hifi_ended(self, as_asked: bool, reason: str) -> None:
        """The end of the HiFi decoder tab's decode goes to the Log; a failed
        one brings the Log into view."""
        said = self._hifi_panel.status_label.text()
        if as_asked:
            self.log_panel.write_line(HIFI_LOG_SOURCE, said, NOTICE)
        else:
            self.log_panel.write_line(HIFI_LOG_SOURCE, f"{said} {reason}.", FAILURE)
            self._show_log()

    def _show_log(self) -> None:
        self.tabs.setCurrentWidget(self.log_panel)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        running = [
            name
            for name, state in (
                ("The command on the Log tab", self.log_panel.state()),
                ("The decode of the HiFi Decoder tab", self._hifi_state()),
            )
            if state != IDLE
        ]
        if running:
            answer = QMessageBox.question(
                self,
                "Still running",
                "\n".join(f"{name} is still running." for name in running)
                + "\nStop and close? A command's files are left unfinished; a HiFi decode's audio file is finished.",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.log_panel.shutdown()
        if self._hifi_panel is not None:
            self._hifi_panel.shutdown()
        super().closeEvent(event)

    def _hifi_state(self) -> str:
        """How the HiFi decoder tab's decode stands, in the Log tab's words."""
        panel = self._hifi_panel
        if panel is None or not panel.busy():
            return IDLE
        return PAUSED if panel.paused() else RUNNING

    def _transport_state(self) -> str:
        """How the Log tab's command and the HiFi decoder tab's decode stand
        together: running while either runs, paused while all there is holds."""
        states = (self.log_panel.state(), self._hifi_state())
        if RUNNING in states:
            return RUNNING
        return PAUSED if PAUSED in states else IDLE

    def _refresh_transport(self) -> None:
        """Start, Pause and Stop as the command and the HiFi decode stand. The
        HiFi-Decode window opens whatever runs."""
        state = self._transport_state()
        opens_window = self._selected_tool().subcommand == HIFI_WINDOW_TOOL
        self.start_button.setEnabled(state == IDLE or opens_window)
        self.pause_button.setEnabled(state != IDLE)
        self.pause_button.setText("Resume" if state == PAUSED else "Pause")
        self.stop_button.setEnabled(state != IDLE)

    def _on_log_state(self) -> None:
        state = self.log_panel.state()
        index = self.tabs.indexOf(self.log_panel)
        self.tabs.setTabText(index, LOG_TAB if state == IDLE else f"{LOG_TAB} ({state})")
        if state == RUNNING:
            self._status_timer.start()
        else:
            self._status_timer.stop()
        self._hifi_status_last = False
        if state == IDLE and self.log_panel.failed():
            self._show_log()
        self._refresh_transport()
        self._refresh_status()

    def _on_log_line(self, line: str) -> None:
        if self._progress is not None and self._progress.line(line):
            self._refresh_status()

    def _on_status_tick(self) -> None:
        if self._progress is not None:
            self._progress.poll(self.log_panel.running_time())
        self._refresh_status()

    def _refresh_status(self) -> None:
        """The status label: what the command is doing, for how long, and how
        far a decode is. The HiFi decoder tab's decode has it while no command
        runs, and after it once it was the last to end."""
        log = self.log_panel
        state = log.state()
        label = self.status_label
        if state == IDLE and (self._hifi_state() != IDLE or self._hifi_status_last):
            said = f"HiFi: {self._hifi_panel.status_label.text()}"
            label.setText(label.fontMetrics().elidedText(said, Qt.TextElideMode.ElideRight, label.width() - 4))
            return
        if state == RUNNING:
            status = f"Running {clock_text(log.running_time())}"
        elif state == PAUSED:
            status = f"Paused at {clock_text(log.running_time())}"
        elif log.outcome == "did not start":
            status = "Did not start"
        elif log.outcome:
            status = f"{log.outcome.capitalize()} after {duration_text(log.running_time())}"
        else:
            status = "Ready"
        progress = self._progress.text() if self._progress is not None else ""
        self.status_label.setText(f"{status}, {progress}" if progress else status)

    def _pause_or_resume(self) -> None:
        """Hold what runs, or let what is held go on: the command and the
        HiFi decoder tab's decode alike."""
        resume = self._transport_state() == PAUSED
        try:
            if resume:
                self.log_panel.resume()
            else:
                self.log_panel.pause()
        except OSError as exc:
            QMessageBox.warning(self, "Pause failed", str(exc))
            return
        if self._hifi_state() != IDLE:
            if resume:
                self._hifi_panel.resume_decode()
            else:
                self._hifi_panel.on_pause_clicked()

    def _stop(self) -> None:
        self.log_panel.stop()
        if self._hifi_state() != IDLE:
            self._hifi_panel.on_stop_clicked()

    def _open_hifi_window_from_tab(self) -> None:
        """Open the HiFi-Decode window on the tab's capture, set as the tab is."""
        try:
            settings = self._hifi_panel.get_values()
        except ValueError as error:
            QMessageBox.critical(self, "Invalid Value", str(error))
            return
        self._open_hifi_window()
        if not self._hifi_window.busy():
            self._hifi_window.set_values(settings)

    def _open_hifi_window(self) -> None:
        """Show the HiFi-Decode window with the form's capture. One window is
        kept; a capture is not handed to it while it decodes."""
        from decode_hifi_gui import STOP_STATE, HifiDecodeWindow

        input_path = self.input_edit.text().strip()
        window = self._hifi_window
        if window is None:
            window = HifiDecodeWindow(input_file=input_path, level=self._selected_microarch_level)
            window.setWindowIcon(self.windowIcon())
            self._hifi_window = window
        elif (
            input_path
            and window.transport_state == STOP_STATE
            and input_path != window.file_input_textbox.text().strip()
        ):
            window.set_input_file(input_path)
        window.show()
        window.raise_()
        window.activateWindow()

    def _start_selected_tool(self) -> None:
        tool = self._selected_tool()
        if tool.subcommand == HIFI_WINDOW_TOOL:
            self._open_hifi_window()
            return
        if self.tabs.currentWidget() is self._hifi_page and not self.hifi_with_video_check.isChecked():
            # The tab's decode alone.
            self._give_hifi_panel()
            self._hifi_panel.start_decode(confirm_overwrite=not self.overwrite_check.isChecked())
            return
        working_directory = self._effective_working_directory()
        if not working_directory.is_dir():
            QMessageBox.critical(
                self,
                "Invalid working directory",
                f"Directory does not exist:\n{working_directory}",
            )
            return

        try:
            command = self._build_command(tool, strict=True)
        except Exception as exc:
            QMessageBox.critical(self, "Invalid arguments", str(exc))
            return

        # Both decodes start, or neither.
        with_hifi = self._hifi_starts_with_video()
        if with_hifi and not self._start_hifi_with_video():
            return

        # A video decode's field count is read from its metadata file.
        metadata_file = None
        if tool.decodes_video and "--metadata-out" in command:
            metadata_file = working_directory / command[command.index("--metadata-out") + 1]
        self._progress = DecodeProgress(metadata_file)
        self.tabs.setCurrentWidget(self.log_panel)
        try:
            self.log_panel.start(
                command,
                working_directory,
                child_environment(self._selected_microarch_env()),
                _shell_join_platform(command),
            )
        except Exception as exc:
            if with_hifi:
                self._hifi_panel.on_stop_clicked()
            QMessageBox.critical(self, "Start failed", str(exc))


_HORIZONTAL_TABS = (
    QTabBar.Shape.RoundedNorth,
    QTabBar.Shape.RoundedSouth,
    QTabBar.Shape.TriangularNorth,
    QTabBar.Shape.TriangularSouth,
)


class WholeTextStyle(QProxyStyle):
    """A style whose tab names are drawn whole.

    Qt clips a text to the rectangle its style gives it. Fusion gives the
    name of a tab that is not in front a rectangle two pixels lower than the
    one of the tab in front, lower than the font where the tab's height is
    the font's plus the style's margin: the foot of a 'g' is cut. The
    rectangle is made as high as the font, about its own middle."""

    def subElementRect(self, element, option, widget=None):
        rect = super().subElementRect(element, option, widget)
        if (
            element == QStyle.SubElement.SE_TabBarTabText
            and isinstance(option, QStyleOptionTab)
            and option.shape in _HORIZONTAL_TABS
        ):
            short = option.fontMetrics.height() - rect.height()
            if short > 0:
                rect.adjust(0, -(short // 2), 0, short - short // 2)
        return rect


def apply_theme(app: QApplication, theme: str) -> None:
    """Give the application the stock palette of a View menu theme:
    THEME_SYSTEM, THEME_LIGHT or THEME_DARK.

    The style is set once; switching the theme changes the palette, the
    colour scheme asked of the platform and the style sheet."""
    if not app.property("wholeTextStyle"):
        # Without Fusion the proxy stands on the platform's own style.
        app.setStyle(WholeTextStyle(QStyleFactory.create("Fusion")))
        app.setProperty("wholeTextStyle", True)

    # Dark and Light ask the platform for their scheme, which it uses for the
    # window frames (Qt 6.8 and later). A scheme asked for is what the style
    # hints report, so System withdraws it before it reads the OS's.
    hints = app.styleHints()
    ask_scheme = getattr(hints, "setColorScheme", None)
    if theme == THEME_SYSTEM:
        if ask_scheme:
            ask_scheme(Qt.ColorScheme.Unknown)
        dark = system_prefers_dark_theme()
    else:
        dark = theme == THEME_DARK
        if ask_scheme:
            ask_scheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)

    # Input text, placeholders and selected text stay readable on their
    # background whatever the palette gives them.
    role = QPalette.ColorRole
    palette = stock_dark_palette() if dark else stock_light_palette()
    base = palette.color(role.Base).lightnessF()
    dark_base = base < 0.5
    if abs(base - palette.color(role.Text).lightnessF()) < 0.45:
        palette.setColor(role.Text, QColor(0xF5, 0xF7, 0xFA) if dark_base else QColor(0x16, 0x18, 0x1C))
    if abs(base - palette.color(role.PlaceholderText).lightnessF()) < 0.2:
        palette.setColor(
            role.PlaceholderText, QColor(0xD0, 0xD4, 0xD9) if dark_base else QColor(0x5F, 0x63, 0x68)
        )
    highlight = palette.color(role.Highlight).lightnessF()
    if abs(highlight - palette.color(role.HighlightedText).lightnessF()) < 0.45:
        palette.setColor(
            role.HighlightedText, QColor(0xF5, 0xF7, 0xFA) if highlight < 0.5 else QColor(0x20, 0x21, 0x24)
        )
    disabled = QPalette.ColorGroup.Disabled
    palette.setColor(disabled, role.Text, QColor(0xAA, 0xAF, 0xB5) if dark_base else QColor(0x6B, 0x72, 0x80))
    palette.setColor(
        disabled, role.PlaceholderText, QColor(0x8D, 0x93, 0x99) if dark_base else QColor(0x9A, 0xA0, 0xA6)
    )
    app.setPalette(palette)

    # Setting the style sheet polishes every widget again, which carries the
    # palette to the widgets already shown: those the style sheet polished
    # keep their old colours through a palette change alone. Tooltips take
    # their own palette from the platform, so theirs are set here.
    app.setStyleSheet(
        "QLineEdit, QTextEdit, QPlainTextEdit {"
        " color: palette(text);"
        " selection-color: palette(highlighted-text);"
        " selection-background-color: palette(highlight); }"
        f"QToolTip {{ color: {palette.color(role.ToolTipText).name()};"
        f" background-color: {palette.color(role.ToolTipBase).name()};"
        f" border: 1px solid {'#4a4a4a' if dark else '#a0a0a0'}; }}"
    )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Decode Launcher (Qt) for running tape-decode commands"
    )
    parser.parse_args(argv)
    _set_windows_app_user_model_id()

    app = QApplication(sys.argv)
    _apply_linux_app_identity()
    # Read the saved theme and apply it before the window is created, so it
    # is in place from the first frame. The window re-reads the same setting
    # for its View menu.
    _settings = QSettings("decode-rust-gui", "decode-rust-gui")
    _theme = _settings.value(THEME_SETTING_KEY, THEME_DEFAULT, type=str)
    if _theme not in THEME_CHOICES:
        _theme = THEME_DEFAULT
    apply_theme(app, _theme)
    window = DecodeLauncherWindow()

    # Set window + app icon for taskbar/dock/titlebar on all platforms.
    # This is especially important for Linux AppImage/taskbar integration.
    icon: Optional[QIcon] = None
    if os.name == "nt" and getattr(sys, "frozen", False):
        # Use the icon embedded in the .exe's PE resource section. QIcon(exe)
        # does NOT read PE-embedded icons (Qt's QIcon(path) loads image files,
        # not PE resources), so use QFileIconProvider, which resolves the shell
        # icon for the executable = the embedded PE icon. Verified to return a
        # non-null, multi-size icon for executables with embedded icons
        # (e.g. cmd.exe); falls back to the bundled .ico below otherwise.
        try:
            embedded_icon = QFileIconProvider().icon(QFileInfo(sys.executable))
            if not embedded_icon.isNull() and embedded_icon.availableSizes():
                icon = embedded_icon
        except Exception:
            pass
    if icon is None:
        icon_path = _resolve_icon_path()
        if icon_path:
            try:
                candidate_icon = QIcon(str(icon_path))
                if not candidate_icon.isNull():
                    icon = candidate_icon
            except Exception:
                pass
    if icon is not None:
        try:
            app.setWindowIcon(icon)
            window.setWindowIcon(icon)
        except Exception:
            pass

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
