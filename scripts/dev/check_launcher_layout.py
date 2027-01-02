#!/usr/bin/env python3
"""Check that the Decode Launcher form does not move while it is used.

Opens the launcher off-screen, records the on-window geometry of every
visible widget, drives the selections that change labels and choices (profile
parts, a composite profile, file-name detection, thread count, the profile
params JSON path, the HiFi-Decode window and cvbs-decode tools) and reports
any widget whose position or size changed. Also checks the Tool list, that
the cvbs-decode tool offers the CVBS profiles alone, with 240p and 288p
beside Baseband, and builds a cvbs-decode command from the form, and that
the binary the launcher runs has that command. Exits 1 if anything moved or
a command is wrong.

It then checks Decode HiFi: offered for the formats that record their FM
audio with the video, it adds the HiFi decoder tab on the form's capture, and
Start starts that tab's decode with the video decode unless the tab says
otherwise. With `--capture`, a Video8, Hi8 or Betamax HiFi RF capture named
for its format, Start decodes its audio in the tab to the file
`tape-decode hifi-decode` writes.

It checks that every text is drawn whole: no text of any tab in a rectangle
lower than its font or narrower than itself, and each tab's name with all its
ink, in front and behind. And the menus: the Help menu's entries and the
pages they open, the View menu's themes, and the tape-decode commands the
Help menu lists from the binary, each opening that command's help.

Last it checks the Log tab and the transport: a started command runs with its
output there, colour sequences taken out and a returned line replaced; Pause
holds it and Resume lets it go on; Stop ends it, paused or not; the status
label says how it stands and how far a decode is.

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
from PyQt6 import sip  # noqa: E402
from PyQt6.QtCore import QRect  # noqa: E402
from PyQt6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPalette  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QMenu,
    QPushButton,
    QRadioButton,
    QStyle,
    QStyleOptionButton,
    QStyleOptionComboBox,
    QStyleOptionTab,
    QTabBar,
    QWidget,
)

app = QApplication(sys.argv)
# The launcher's own style and colours: what a text is given to be drawn in is the style's.
decode_launcher.apply_theme(app, decode_launcher.THEME_DARK)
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
            # Keyed by the widget itself: the Python object of a widget Qt made
            # (the tab bar) lives no longer than this loop, and its id is used again.
            shapes[sip.unwrapinstance(child)] = (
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
# The CVBS line clamp is on as the form opens.
print("OK: clamp + AGC ticked by default" if window.clamp_agc_check.isChecked() else "FAIL: clamp + AGC is not ticked by default")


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
    ("CVBS clamp + AGC unticked", lambda: window.clamp_agc_check.setChecked(False)),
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
    ("cvbs-decode tool", lambda: pick_tool("cvbs-decode")),
    ("cvbs-decode, system PAL", lambda: pick(selector.system_combo, "PAL")),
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

# The Tool list: no hifi-decode from the form, and no word of where the output goes.
labels = [window.tool_combo.itemText(index) for index in range(window.tool_combo.count())]
tools_ok = labels == [
    "tape-decode decode (guided)",
    "tape-decode cvbs-decode (guided)",
    "tape-decode hifi-decode (HiFi-Decode window)",
    "tape-decode list-profiles",
    "tape-decode compare",
    "tape-decode write-profile",
] and not hasattr(window, "hifi_mode_combo")
print("OK: Tool list" if tools_ok else f"FAIL: Tool list is {labels}")

# The form as the steps left it, as a cvbs-decode command: the CVBS profile of
# the system, the CVBS options, none of an FM recording's.
cvbs_systems = sorted(
    {decode_launcher.decode_detect.split_profile_name(name)[0] for name in selector.profiles()}
)
built = window._build_command(window._selected_tool(), strict=True)
at = built.index("cvbs-decode") if "cvbs-decode" in built else -1
command_ok = (
    at >= 0
    and "decode" not in built[:at]
    and built[at + 1 : at + 3] == ["--luma-out", str(Path("/x/Video_RF_VHS_SP_NTSC_20msps_12_bit.tbc"))]
    and built[built.index("--profile") + 1] == "PAL_CVBS"
    and built[built.index("--frequency") + 1] == "20"
    and built[built.index("--mt-threads") + 1] == "4"
    and "--clamp-agc" in built
    and not {"--chroma-out", "--ire0-adjust", "--fm-audio-notch", "--subdeemp", "--detect-chroma-track-phase"}
    & set(built)
    and built[-1] == "/x/Video_RF_VHS_SP_NTSC_20msps_12_bit.u8"
)
print("OK: cvbs-decode command" if command_ok else f"FAIL: cvbs-decode command is {built}")

# Unticked, the clamp is turned off by name; with fixed levels, those say it.
window.clamp_agc_check.setChecked(False)
pump(0.5)
unclamped = window._build_command(window._selected_tool(), strict=True)
window.no_auto_sync_check.setChecked(True)
pump(0.5)
fixed = window._build_command(window._selected_tool(), strict=True)
window.no_auto_sync_check.setChecked(False)
window.clamp_agc_check.setChecked(True)
pump(0.5)
unclamped_ok = (
    "--no-clamp-agc" in unclamped
    and not {"--clamp-agc", "--no-auto-sync", "--agc-gain-factor"} & set(unclamped)
    and "--no-auto-sync" in fixed
    and not {"--clamp-agc", "--no-clamp-agc"} & set(fixed)
    and "--clamp-agc" in window._build_command(window._selected_tool(), strict=True)
)
print("OK: clamp + AGC unticked" if unclamped_ok else f"FAIL: unclamped command is {unclamped}, fixed levels {fixed}")

# The tool offers the CVBS profiles alone: one format, not to be changed, the
# systems that have one, and a file name sets the system and no other format.
formats = [selector.format_combo.itemText(index) for index in range(selector.format_combo.count())]
only_ok = (
    formats == ["Composite Video (CVBS)"]
    and not selector.format_combo.isEnabled()
    and selector.system_combo.count() == len(cvbs_systems) >= 2
    and all(decode_launcher.decode_detect.split_profile_name(name)[1] == "CVBS" for name in selector.profiles())
    and window.clamp_agc_check.isVisible()
    and window.clamp_agc_check.isEnabled()
    and not window.subdeemp_check.isVisible()
    and not window.decode_hifi_check.isEnabled()
)
window.input_edit.setText("/x/NTSC_VHS_SP_Tape_07_40msps.flac")
pump(2.0)
only_ok = only_ok and selector.profile() == "NTSC_CVBS"
print("OK: cvbs-decode offers the CVBS profiles alone" if only_ok else f"FAIL: cvbs-decode profiles ({formats}, {selector.profile()}, {cvbs_systems})")

# 240p and 288p are Speed choices beside Baseband: the command takes the
# profile, the other system keeps the variant, and nothing moves.
speeds = [selector.speed_combo.itemText(index) for index in range(selector.speed_combo.count())]
pick(selector.speed_combo, "240p")
pump(2.0)
progressive_built = window._build_command(window._selected_tool(), strict=True)
progressive_moved = [key for key, shape in snapshot().items() if key in baseline and baseline[key] != shape]
progressive_ok = (
    speeds == ["Baseband", "240p"]
    and selector.speed_combo.isEnabled()
    and selector.profile() == "NTSC_CVBS_240P"
    and progressive_built[progressive_built.index("--profile") + 1] == "NTSC_CVBS_240P"
)
pick(selector.system_combo, "PAL")
pump(2.0)
progressive_ok = progressive_ok and selector.profile() == "PAL_CVBS_288P"
pick(selector.system_combo, "NTSC")
pump(2.0)
progressive_ok = progressive_ok and selector.profile() == "NTSC_CVBS_240P"
pick(selector.speed_combo, "Baseband")
pump(2.0)
progressive_ok = progressive_ok and selector.profile() == "NTSC_CVBS" and not progressive_moved
print(
    "OK: cvbs-decode 240p/288p"
    if progressive_ok
    else f"FAIL: cvbs-decode 240p/288p ({speeds}, {selector.profile()}, {len(progressive_moved)} moved)"
)

# The binary the launcher runs has the command.
asked = subprocess.run(
    decode_launcher.build_tape_decode_command(["cvbs-decode", "--help"]),
    capture_output=True,
    text=True,
    env=decode_launcher.child_environment({}),
)
binary_ok = asked.returncode == 0 and "CVBS" in asked.stdout
print("OK: tape-decode has cvbs-decode" if binary_ok else f"FAIL: tape-decode cvbs-decode --help ({asked.returncode}, {asked.stderr.strip()[-200:]!r})")

# The decode tool offers every format again, the profile kept, and takes the
# tape options back once another format is chosen.
pick_tool("decode")
pump(2.0)
plain = window._build_command(window._selected_tool(), strict=True)
tool_ok = (
    selector.profile() == "NTSC_CVBS"
    and selector.format_combo.isEnabled()
    and selector.format_combo.count() > 5
    and "decode" in plain
    and "cvbs-decode" not in plain
)
pick(selector.format_combo, "VHS")
pump(2.0)
tool_ok = tool_ok and selector.profile() == "NTSC_VHS" and window.subdeemp_check.isVisible()
print("OK: decode offers every format again" if tool_ok else f"FAIL: decode after cvbs-decode ({selector.profile()})")

# The HiFi-Decode window tool opens one window, with the form's capture.
pick_tool(decode_launcher.HIFI_WINDOW_TOOL)
pump(0.5)
preview = window._preview_command(window._selected_tool())
window._start_selected_tool()
pump(0.5)
opened = window._hifi_window
window._start_selected_tool()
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
window.input_edit.setText("/x/VHS_NTSC_SP_Tape_03_40msps.flac")
pump(2.0)
offered = not window.decode_hifi_check.isEnabled()
window.input_edit.setText("/x/NTSC_Hi8_Tape_03_40msps.flac")
pump(2.0)
offered = (
    offered
    and selector.profile() == "NTSC_HI8"
    and window.decode_hifi_check.isEnabled()
    and [window.tabs.tabText(index) for index in range(window.tabs.count())] == ["Video Decode", "Log"]
    and window.tabs.count() == 2
)
print("OK: Decode HiFi offered for Hi8, not for VHS" if offered else f"FAIL: Decode HiFi offered wrongly ({selector.profile()})")

# The HiFi decoder tab goes between the form and the Log, whose page stays in view.
window.tabs.setCurrentIndex(1)
window.decode_hifi_check.setChecked(True)
pump(0.5)
panel = window._hifi_panel
log_kept = window.tabs.currentWidget() is window.log_panel and window.tabs.currentIndex() == 2
window.tabs.setCurrentIndex(0)
tab_ok = (
    panel is not None
    and log_kept
    and window.tabs.currentIndex() == 0
    and [window.tabs.tabText(index) for index in range(window.tabs.count())]
    == ["Video Decode", "HiFi Decoder", "Log"]
    and window.tabs.count() == 3
    and window.tabs.indexOf(window.log_panel) == 2
    and window.hifi_with_video_check.isChecked()
    and panel.file_input_textbox.text() == "/x/NTSC_Hi8_Tape_03_40msps.flac"
    and not panel.file_input_textbox.isVisible()
    and panel.format_combo.currentText() == decode_hifi_gui.FORMAT_8MM
    and panel.standard_combo.currentText() == "NTSC"
    and panel.file_output_textbox.text() == str(Path("/x/NTSC_Hi8_Tape_03_40msps_audio.flac"))
    and "HiFi Decoder tab" in window._preview_command(window._selected_tool())
)
print("OK: HiFi decoder tab on the form's capture" if tab_ok else "FAIL: HiFi decoder tab")

# The tab has no buttons of its own to run its decode and no preview, and
# shows the sections it starts with whole.
window.tabs.setCurrentIndex(1)
pump(0.3)
cut = panel.sections_area.verticalScrollBar().maximum() if panel is not None else -1
bare_ok = (
    panel is not None
    and not any(hasattr(panel, name) for name in ("preview_button", "play_button", "pause_button", "stop_button"))
    and panel.preview_mode_combo is None
    and [button.text() for button in panel.findChildren(decode_launcher.QPushButton) if button.isVisible()]
    == ["Browse"]
    and cut == 0
)
print("OK: the tab has no transport of its own and nothing cut" if bare_ok else f"FAIL: the tab's own controls ({cut} px cut)")

# Open in HiFi-Decode window: the window opens set as the tab is.
import dataclasses  # noqa: E402

window_set_ok = False
if panel is not None:
    panel.threads_spinbox.setValue(3)
    panel.normalize_checkbox.setChecked(True)
    panel.volume_dial_control.setValue(1.5)
    panel.spectral_nr_amount_dial_control.setValue(0.25)
    panel.expander_gain_dial_control.setValue(31.0)
    panel.audio_mode_combo.setCurrentIndex(1)
    window.hifi_window_button.click()
    pump(0.3)
    popped = window._hifi_window
    window_set_ok = (
        popped is not None
        and popped.isVisible()
        and hasattr(popped, "preview_button")
        and dataclasses.replace(popped.get_values(), preview_mode=0)
        == dataclasses.replace(panel.get_values(), preview_mode=0)
    )
    popped.close()
    panel.normalize_checkbox.setChecked(False)
    panel._set_defaults()
print("OK: the HiFi-Decode window opens set as the tab" if window_set_ok else "FAIL: HiFi-Decode window from the tab")
window.tabs.setCurrentIndex(0)


# Every text is drawn whole. Qt clips a text to the rectangle it is drawn in,
# so none may be lower than its font or narrower than its text.
def text_rectangles(widget):
    """(text, the rectangle it is drawn in, whether its width is the text's to fill) of a widget's texts."""
    style = widget.style()
    if isinstance(widget, QTabBar):
        for index in range(widget.count()):
            # Filled in here: the tab bar is Qt's own, and its initStyleOption
            # is not to be called from outside it on every PyQt6.
            option = QStyleOptionTab()
            option.initFrom(widget)
            option.rect = widget.tabRect(index)
            option.text = widget.tabText(index)
            option.shape = widget.shape()
            if index == widget.currentIndex():
                option.state |= QStyle.StateFlag.State_Selected
            yield widget.tabText(index), style.subElementRect(QStyle.SubElement.SE_TabBarTabText, option, widget), True
    elif isinstance(widget, QLabel):
        # The status label shortens its text to its width itself.
        text = widget.text()
        if text and not widget.wordWrap() and "<" not in text and "\n" not in text:
            yield text, widget.contentsRect(), widget is not window.status_label
    elif isinstance(widget, (QCheckBox, QRadioButton)):
        option = QStyleOptionButton()
        widget.initStyleOption(option)
        element = (
            QStyle.SubElement.SE_CheckBoxContents
            if isinstance(widget, QCheckBox)
            else QStyle.SubElement.SE_RadioButtonContents
        )
        yield widget.text(), style.subElementRect(element, option, widget), True
    elif isinstance(widget, QPushButton):
        option = QStyleOptionButton()
        widget.initStyleOption(option)
        yield widget.text(), style.subElementRect(QStyle.SubElement.SE_PushButtonContents, option, widget), True
    elif isinstance(widget, QComboBox):
        option = QStyleOptionComboBox()
        widget.initStyleOption(option)
        field = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxEditField, widget
        )
        yield widget.currentText(), field, False


def short_texts() -> list[str]:
    short = []
    for widget in window.findChildren(QWidget):
        if not widget.isVisibleTo(window) or widget.visibleRegion().isEmpty():
            continue
        metrics = widget.fontMetrics()
        for text, rect, fills in text_rectangles(widget):
            plain = text.replace("&", "")
            low = metrics.height() - rect.height()
            narrow = metrics.horizontalAdvance(plain) - rect.width() if fills else 0
            if low > 0 or narrow > 0:
                short.append(f"{type(widget).__name__} {plain!r}: {max(low, 0)} px low, {max(narrow, 0)} px narrow")
    return short


def ink_rows(image: QImage, rect: QRect, ground: int) -> int:
    """How many rows of rect hold pixels much lighter than the ground."""
    return sum(
        any(QColor(image.pixel(x, y)).lightness() > ground + 60 for x in range(rect.left(), rect.right() + 1))
        for y in range(rect.top(), rect.bottom() + 1)
    )


def free_ink_rows(font, text: str, pen: QColor, ground: QColor) -> int:
    """The rows of ink of a text drawn with nothing around it."""
    metrics = QFontMetrics(font)
    image = QImage(metrics.horizontalAdvance(text) + 20, metrics.height() + 20, QImage.Format.Format_RGB32)
    image.fill(ground)
    painter = QPainter(image)
    painter.setFont(font)
    painter.setPen(pen)
    painter.drawText(10, 10 + metrics.ascent(), text)
    painter.end()
    return ink_rows(image, image.rect(), ground.lightness())


def cut_tab_names() -> list[str]:
    """Tab names that show fewer rows of ink than drawn free, in front or behind."""
    bar = window.tabs.tabBar()
    pen = bar.palette().color(QPalette.ColorRole.WindowText)
    cut = []
    kept = window.tabs.currentIndex()
    for front in range(bar.count()):
        window.tabs.setCurrentIndex(front)
        pump(0.3)
        image = bar.grab().toImage()
        for index in range(bar.count()):
            rect = bar.tabRect(index).adjusted(3, 2, -3, -2)
            ground = QColor(image.pixel(rect.left() + 1, rect.top() + 1))
            shown = ink_rows(image, rect, ground.lightness())
            whole = free_ink_rows(bar.font(), bar.tabText(index), pen, ground)
            if shown < whole:
                where = "in front" if index == front else "behind"
                cut.append(f"{bar.tabText(index)!r} {where}: {shown} of {whole} rows")
    window.tabs.setCurrentIndex(kept)
    return cut


short = []
for index in range(window.tabs.count()):
    window.tabs.setCurrentIndex(index)
    pump(0.3)
    short += [f"{window.tabs.tabText(index)}: {entry}" for entry in short_texts()]
if panel is not None:
    window.tabs.setCurrentWidget(window._hifi_page)
    closed = [section._collapsed for section in panel._sections]
    for section in panel._sections:
        section.set_collapsed(False)
    pump(0.3)
    short += [f"HiFi Decoder, every section open: {entry}" for entry in short_texts()]
    for section, collapsed in zip(panel._sections, closed):
        section.set_collapsed(collapsed)
window.tabs.setCurrentIndex(0)
pump(0.3)
cut_names = cut_tab_names()
whole_ok = not short and not cut_names and window.tabs.count() == 3
print(
    "OK: every text has the height of its font and its own width, and each tab's name all its ink"
    if whole_ok
    else f"FAIL: texts cut: {short + cut_names}"
)

# Help lists the two wikis and the README, and an entry opens its page.
opened: list[str] = []


class Browser:
    @staticmethod
    def openUrl(url) -> bool:
        opened.append(url.toString())
        return True


desktop = decode_launcher.QDesktopServices
decode_launcher.QDesktopServices = Browser
menus = [action.text() for action in window.layout().menuBar().actions()]
help_menu = next((menu for menu in window.findChildren(QMenu) if menu.title() == "&Help"), None)
entries = [action.text() for action in help_menu.actions()] if help_menu is not None else []
for action in help_menu.actions() if help_menu is not None else []:
    action.trigger()
decode_launcher.QDesktopServices = desktop
help_ok = (
    menus == ["&File", "&Update", "&View", "&Help"]
    and entries == ["Tape Decode wiki", "tbc-tools wiki", "README", "", "tape-decode commands"]
    and opened
    == [
        "https://github.com/harrypm/tape-decode-rust-gui/wiki",
        "https://github.com/harrypm/tbc-tools/wiki",
        "https://github.com/harrypm/tape-decode-rust-gui#readme",
    ]
)
print("OK: Help opens the wikis and the README" if help_ok else f"FAIL: Help menu ({menus}, {entries}, {opened})")

# View offers the three themes, one ticked.
view_menu = next((menu for menu in window.findChildren(QMenu) if menu.title() == "&View"), None)
themes = [action.text() for action in view_menu.actions()] if view_menu is not None else []
ticked = [action.text() for action in view_menu.actions() if action.isChecked()] if view_menu is not None else []
view_ok = themes == ["System", "Light", "Dark"] and len(ticked) == 1
print("OK: View offers System, Light and Dark" if view_ok else f"FAIL: View menu ({themes}, ticked {ticked})")

# Help > tape-decode commands lists the commands of the binary the launcher
# runs, as its own help names them, and each opens that command's help.
help_menu.aboutToShow.emit()
pump(0.5)
listed = [action.text() for action in window.commands_menu.actions() if action.text() and not action.text().endswith("…")]
expected = [
    name
    for name, _summary in decode_launcher.tape_decode_commands(decode_launcher.tape_decode_help())
]
decode_entry = next((action for action in window.commands_menu.actions() if action.text() == "decode"), None)
if decode_entry is not None:
    decode_entry.trigger()
    pump(0.5)
reference = window._command_reference
reference_text = reference.text_view.toPlainText() if reference is not None else ""
commands_ok = (
    listed == expected
    and {"decode", "cvbs-decode", "hifi-decode", "list-profiles"} <= set(listed)
    and reference is not None
    and reference.isVisible()
    and reference.command_list.currentItem().text() == "decode"
    and "Usage:" in reference_text
    and "decode" in reference_text.split("Usage:", 1)[1].splitlines()[0]
)
if reference is not None:
    reference.close()
print(
    "OK: Help lists tape-decode's commands, each opening its help"
    if commands_ok
    else f"FAIL: tape-decode commands ({listed} vs {expected}, reference {reference_text[:80]!r})"
)

# Start starts the tab's decode with the video decode, or neither. With Decode
# with the video unticked it starts the tab's decode alone on that tab, and
# the video decode alone elsewhere.
launched: list = []
started: list = []
start_command = window.log_panel.start
window.log_panel.start = lambda command, *rest: launched.append(command)
start_decode = panel.start_decode if panel is not None else None
answer = [True]
if panel is not None:
    panel.start_decode = lambda confirm_overwrite=True: started.append(confirm_overwrite) or answer[0]
window._start_selected_tool()
together = (len(launched), started) == (1, [True]) and window.tabs.currentWidget() is window.log_panel
window.overwrite_check.setChecked(True)
answer[0] = False
window._start_selected_tool()
neither = (len(launched), started) == (1, [True, False]) and window.tabs.currentIndex() == 1
window.hifi_with_video_check.setChecked(False)
window._start_selected_tool()
audio_alone = (len(launched), started) == (1, [True, False, False]) and window.tabs.currentIndex() == 1
window.tabs.setCurrentIndex(0)
window._start_selected_tool()
alone = (len(launched), started) == (2, [True, False, False]) and "HiFi Decoder tab" not in window._preview_command(
    window._selected_tool()
)
launch_ok = together and neither and audio_alone and alone
print(
    "OK: Start starts the HiFi decode with the video, or either alone"
    if launch_ok
    else f"FAIL: start with HiFi ({together} {neither} {audio_alone} {alone})"
)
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
    and window.tabs.count() == 3
    and panel.format_combo.currentText() == decode_hifi_gui.FORMAT_BETAMAX
    and panel.standard_combo.currentText() == "NTSC"
)
# The tab goes while it is in view: the form takes its place.
window.tabs.setCurrentIndex(1)
window.input_edit.setText("/x/PAL_Betamax_Tape_02_40msps.flac")
pump(2.0)
follows = (
    follows
    and selector.profile() == "PAL_BETAMAX"
    and not window.decode_hifi_check.isEnabled()
    and window.tabs.count() == 2
    and window.tabs.count() == 2
    and window.tabs.currentIndex() == 0
    and window.tabs.currentIndex() == 0
    and window.tabs.indexOf(window.log_panel) == 1
)
window.input_edit.setText("/x/VHS_NTSC_SP_Tape_03_40msps.flac")
pump(2.0)
follows = follows and window.tabs.count() == 2 and window.tabs.count() == 2
print("OK: the tab follows the form" if follows else "FAIL: the tab does not follow the form")

decode_ok = True
if args.capture is not None and panel is not None:
    # Start on a real capture: the tab writes the file tape-decode writes.
    capture = str(args.capture.resolve())
    with tempfile.TemporaryDirectory(prefix="launcher_check_") as folder:
        window.input_edit.setText(capture)
        window.output_edit.setText(str(Path(folder, "tab")))
        pump(2.0)
        launched.clear()
        notices: list = []
        panel.generic_message_box = lambda title, message, *rest, **more: notices.append(title)
        window._start_selected_tool()
        end = time.monotonic() + 600.0
        while panel.busy() and time.monotonic() < end:
            pump(0.1)
        said = window.log_panel.text()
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
            and not notices
            and "[hifi-decode] $ " in said
            and " hifi-decode " in said
            and "[hifi-decode] Finished: " in said
            and window.status_label.text().startswith("HiFi: Finished: ")
            and written.is_file()
            and written.read_bytes() == reference.read_bytes()
        )
        print(
            f"OK: Start decodes the capture's audio in the tab ({profile}, {written.stat().st_size} bytes)"
            if decode_ok
            else f"FAIL: decode in the tab ({profile}, {notices}, {panel.status_label.text()}, {said[-300:]!r})"
        )

        # Start, Pause and Stop under the tabs run the tab's decode alone.
        def buttons() -> tuple:
            return (
                window.start_button.isEnabled(),
                window.pause_button.isEnabled(),
                window.stop_button.isEnabled(),
                window.pause_button.text(),
            )

        window.hifi_with_video_check.setChecked(False)
        window.overwrite_check.setChecked(True)
        window.tabs.setCurrentIndex(window.tabs.indexOf(window._hifi_page))
        panel.threads_spinbox.setValue(1)
        launched.clear()
        window.start_button.click()
        pump(1.5)
        steps = [
            panel.busy() and not launched and buttons() == (False, True, True, "Pause")
            and window.status_label.text().startswith("HiFi: Decoding ")
        ]
        window.pause_button.click()
        pump(1.0)
        steps.append(
            panel.paused() and buttons() == (False, True, True, "Resume")
            and window.status_label.text().startswith("HiFi: Paused at ")
        )
        window.pause_button.click()
        pump(1.0)
        steps.append(panel.busy() and not panel.paused() and buttons() == (False, True, True, "Pause"))
        window.stop_button.click()
        end = time.monotonic() + 60.0
        while panel.busy() and time.monotonic() < end:
            pump(0.1)
        steps.append(
            not panel.busy()
            and buttons() == (True, False, False, "Pause")
            and window.status_label.text().startswith("HiFi: Stopped at ")
            and "[hifi-decode] Stopped at " in window.log_panel.text()
            and window.tabs.currentWidget() is window._hifi_page
            and not notices
        )
        decode_ok = decode_ok and all(steps)
        print(
            "OK: Start, Pause and Stop run the tab's decode"
            if all(steps)
            else f"FAIL: the tab's decode from the buttons ({steps}, {buttons()}, {window.status_label.text()!r})"
        )
        window.hifi_with_video_check.setChecked(True)
        window.overwrite_check.setChecked(False)
        window.tabs.setCurrentIndex(0)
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

# A decode's progress: from the lines of its log, and between them from the
# field count of the metadata file, whose growth gives the rate.
with tempfile.TemporaryDirectory(prefix="launcher_check_") as folder:
    metadata = Path(folder, "decode.tbc.json")
    progress = decode_log.DecodeProgress(metadata)
    said = [progress.text()]
    progress.poll(0.0)  # no file yet
    for at, fields in ((1.0, 20), (2.0, 40), (4.0, 100), (9.0, 250)):
        metadata.write_text(
            '{"fields":[{"seqNo":1}],"videoParameters":{"numberOfSequentialFields":%d,"fieldWidth":910}}' % fields
        )
        progress.poll(at)
        said.append(progress.text())
    took = progress.line("INFO tape_decode::writer: Decoded 500 fields so far in 12.716s (19.66 FPS)")
    said.append(progress.text())
    other = progress.line("INFO tape_decode::cli: RF sample rate 40 MHz taken from the FLAC header")
    progress.line("INFO tape_decode::writer: Decode finished: 600 fields in 14.888s (20.15 FPS)")
    said.append(progress.text())
audio = decode_log.DecodeProgress()
audio.line("INFO tape_decode::hifi: Decoded 0:01:10.000 of audio, 24.6 times real time")
said.append(audio.text())
audio.line("INFO tape_decode::hifi: Decoded 1635303424 RF samples to 7849456 frames (0:02:43.530) in 5.7 s, 28.7 times real time")
said.append(audio.text())
logged = decode_log.DecodeProgress()
logged.line("INFO tape_decode::writer: Decoded 500 fields so far in 12.716s (19.66 FPS)")
said.append(logged.text())
progress_ok = took and not other and said == [
    "",
    "20 fields",
    "40 fields",
    "100 fields, 26.7 FPS",
    "250 fields, 30.0 FPS",
    "500 fields, 30.0 FPS",
    "600 fields, 20.15 FPS",
    "0:01:10 of audio, 24.6 times real time",
    "0:02:43 of audio, 28.7 times real time",
    "500 fields, 19.66 FPS",
]
print("OK: decode progress from the log and the metadata file" if progress_ok else f"FAIL: decode progress ({said})")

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
written: list = []
log.lineWritten.connect(written.append)


def wait_for_log(seconds: float) -> None:
    end = time.monotonic() + seconds
    while log.busy() and time.monotonic() < end:
        pump(0.05)


def transport() -> tuple:
    """Start, Pause and Stop enabled, Pause's text, the Log tab's text."""
    return (
        window.start_button.isEnabled(),
        window.pause_button.isEnabled(),
        window.stop_button.isEnabled(),
        window.pause_button.text(),
        window.tabs.tabText(window.tabs.indexOf(log)),
    )


at_rest = (True, False, False, "Pause", "Log")
idle_ok = transport() == at_rest and (window.status_label.text() == "Ready" or args.capture is not None)
print("OK: nothing running: Start alone is enabled" if idle_ok else f"FAIL: transport at rest ({transport()}, {window.status_label.text()!r})")

# A HiFi decode that fails in the tab says so in the Log and brings it into view.
with tempfile.TemporaryDirectory(prefix="launcher_check_") as folder:
    broken = Path(folder, "PAL_Video8_broken_40msps.flac")
    broken.write_bytes(b"fLaC" + bytes(4096))
    pick_tool("decode")
    window.input_edit.setText(str(broken))
    pump(2.0)
    panel = window._hifi_panel
    tab_notices: list = []
    panel.generic_message_box = lambda title, message, *rest, **more: tab_notices.append((title, message))
    window.hifi_with_video_check.setChecked(False)
    window.tabs.setCurrentIndex(window.tabs.indexOf(window._hifi_page))
    window.start_button.click()
    end = time.monotonic() + 60.0
    while panel.busy() and time.monotonic() < end:
        pump(0.1)
    hifi_failed_ok = (
        not tab_notices
        and not boxes
        and window.tabs.currentWidget() is log
        and "[hifi-decode] $ " in log.text()
        and "[hifi-decode] The decode failed. tape-decode ended with exit code " in log.text()
        and window.status_label.text() == "HiFi: The decode failed."
        and transport() == at_rest
    )
    print(
        "OK: a failed HiFi decode is in the Log, brought into view"
        if hifi_failed_ok
        else f"FAIL: failed HiFi decode ({tab_notices}, {boxes}, {window.status_label.text()!r}, {log.text()[-400:]!r})"
    )
    window.hifi_with_video_check.setChecked(True)
    window.input_edit.setText("/x/VHS_NTSC_SP_Tape_03_40msps.flac")
    pump(2.0)

# Start runs the selected tool with its output on the Log tab.
log.clear_button.click()
pick_tool("list-profiles")
window.extra_args_edit.setText("")
pump(0.3)
window.tabs.setCurrentIndex(0)
window.start_button.click()
wait_for_log(60.0)
listed = log.text()
run_ok = (
    not boxes
    and not log.busy()
    and window.tabs.currentWidget() is log
    and listed.startswith("$ ")
    and "list-profiles" in listed.splitlines()[0]
    and "\nPAL_VHS\n" in listed
    and "PAL_VHS" in written
    and "[decode-launcher] process finished with exit code 0 after" in listed
    and "\x1b" not in listed
    and window.status_label.text().startswith("Finished with exit code 0 after ")
    and transport() == at_rest
)
print(
    "OK: Start runs list-profiles on the Log tab"
    if run_ok
    else f"FAIL: list-profiles on the Log tab ({boxes}, {transport()}, {window.status_label.text()!r}, {listed[-300:]!r})"
)

# A command that ends well leaves the tab in view where it is.
window.start_button.click()
window.tabs.setCurrentIndex(0)
wait_for_log(60.0)
run_ok = run_ok and window.tabs.currentIndex() == 0
print("OK: a command that ends well leaves the tab in view" if window.tabs.currentIndex() == 0 else "FAIL: the Log tab was brought into view")

# A command that fails says so and brings the Log into view; the text of the
# run before it stays.
window.extra_args_edit.setText("--no-such-option")
pump(0.3)
window.start_button.click()
window.tabs.setCurrentIndex(0)
wait_for_log(60.0)
failed_ok = (
    not boxes
    and window.tabs.currentWidget() is log
    and "\nPAL_VHS\n" in log.text()
    and "--no-such-option" in log.text()
    and "process finished with exit code 2 after" in log.text()
    and "\x1b" not in log.text()
    and window.status_label.text().startswith("Finished with exit code 2 after ")
)
print(
    "OK: a failing command reports its exit code"
    if failed_ok
    else f"FAIL: failing command ({boxes}, {window.status_label.text()!r}, {log.text()[-300:]!r})"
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
    missing_ok = (
        not log.busy()
        and "did not start" in log.text()
        and window.status_label.text() == "Did not start"
        and transport() == at_rest
    )
print("OK: a program that is not there does not start" if missing_ok else f"FAIL: missing program ({log.text()!r})")

# Standard output and error are shown as they are written: a returned line is
# replaced and colours are taken out. The command then reports a decode's
# progress and counts on, ten lines a second.
log.clear_button.click()
written.clear()
writer = r"""
import sys, time
out, err = sys.stdout.buffer, sys.stderr.buffer
out.write(b'first\rsecond\n')
out.write(b'\x1b[31mred\x1b[0m caf\xc3\xa9\r\n')
out.flush(); time.sleep(0.3)
err.write(b'on standard error\n'); err.flush(); time.sleep(0.3)
out.write(b'10 %\r'); out.flush(); time.sleep(0.3)
out.write(b'20 %\r'); out.flush(); time.sleep(0.3)
out.write(b'waiting\n')
out.write(b'INFO tape_decode::writer: Decoded 500 fields so far in 12.716s (19.66 FPS)\n'); out.flush()
for count in range(3000):
    out.write(b'tick %d\n' % count); out.flush(); time.sleep(0.1)
"""
window._progress = decode_log.DecodeProgress()
# A virtual environment's python is, on Windows, a stub that runs the real
# one as its child. The command is the real one: one process, as a decode is.
python = getattr(sys, "_base_executable", None) or sys.executable
log.start([python, "-c", writer], Path.cwd(), dict(os.environ), "writer")


def ticks() -> int:
    return sum(1 for line in log.text().splitlines() if line.startswith("tick "))


end = time.monotonic() + 30.0
while ticks() < 3 and time.monotonic() < end:
    pump(0.05)
shown = log.text()
status = window.status_label.text()
running_ok = (
    log.busy()
    and shown.splitlines()[2:6] == ["second", "red caf\u00e9", "on standard error", "waiting"]
    and written[:4] == ["second", "red caf\u00e9", "on standard error", "waiting"]
    and transport() == (False, True, True, "Pause", "Log (running)")
    and status.startswith("Running 0:00:0")
    and status.endswith(", 500 fields, 19.66 FPS")
)
print("OK: output shown as it is written" if running_ok else f"FAIL: output as written ({transport()}, {status!r}, {shown!r})")

# Pause holds the command: nothing more is written and its time stands still.
window.pause_button.click()
pump(0.5)
held_ticks, held_time = ticks(), log.running_time()
pump(1.5)
paused_ok = (
    not boxes
    and log.busy()
    and ticks() == held_ticks
    and log.running_time() == held_time
    and transport() == (False, True, True, "Resume", "Log (paused)")
    and window.status_label.text().startswith("Paused at 0:00:0")
    and "[decode-launcher] paused" in log.text()
)
print("OK: Pause holds the command" if paused_ok else f"FAIL: Pause ({boxes}, {held_ticks} then {ticks()} ticks, {transport()}, {window.status_label.text()!r})")

# Closing asks before it ends the command, and No leaves it be.
window.close()
pump(0.2)
asked_ok = boxes == [("question", "Still running")] and window.isVisible() and log.busy()
print("OK: closing asks before it ends the command" if asked_ok else f"FAIL: closing with a command running ({boxes})")

# Resume lets it go on.
window.pause_button.click()
end = time.monotonic() + 10.0
while ticks() < held_ticks + 3 and time.monotonic() < end:
    pump(0.05)
resumed_ok = (
    ticks() >= held_ticks + 3
    and log.running_time() > held_time
    and transport() == (False, True, True, "Pause", "Log (running)")
    and "[decode-launcher] resumed" in log.text()
)
print("OK: Resume lets it go on" if resumed_ok else f"FAIL: Resume ({held_ticks} then {ticks()} ticks, {transport()})")

# Stop ends the command, also while it is paused.
window.pause_button.click()
pump(0.3)
window.stop_button.click()
wait_for_log(30.0)
stopped_ok = (
    not log.busy()
    and "[decode-launcher] process stopped after" in log.text()
    and window.status_label.text().startswith("Stopped after ")
    and window.status_label.text().endswith(", 500 fields, 19.66 FPS")
    and transport() == at_rest
)
print("OK: Stop ends a paused command" if stopped_ok else f"FAIL: Stop ({transport()}, {window.status_label.text()!r}, {log.text()[-200:]!r})")
log_ok = (
    ansi_ok and progress_ok and idle_ok and hifi_failed_ok and run_ok and failed_ok and missing_ok
    and running_ok and paused_ok and asked_ok and resumed_ok and stopped_ok
)

window.close()
sys.exit(
    0
    if moved_total == 0 and tools_ok and command_ok and only_ok and progressive_ok and binary_ok and tool_ok
    and window_ok
    and offered and tab_ok and bare_ok and window_set_ok and whole_ok and help_ok
    and launch_ok and follows and decode_ok and log_ok
    else 1
)
