#!/usr/bin/env python3
"""Render the README screenshots of the Decode Launcher.

Renders off-screen with the launcher's own Fusion dark theme into
docs/images/:
- launcher-dark.png: a VHS NTSC LP capture detected from its file name;
- launcher-format-dark.png: the Format dropdown open on βmax;
- launcher-update-menu-dark.png: the Update menu open;
- launcher-view-menu-dark.png: the View menu open on its themes;
- launcher-command-reference-dark.png: Help > tape-decode commands >
  decode, the command reference on decode's help;
- launcher-cvbs-dark.png: the cvbs-decode tool on a PAL CVBS capture;
- launcher-hifi-window-dark.png: the HiFi-Decode window on a VHS PAL HiFi
  capture, its expander controls open.
- launcher-hifi-tab-dark.png: Decode HiFi ticked for a Hi8 capture, the HiFi
  decoder tab in front.
- launcher-log-tab-dark.png: the Log tab after a list-profiles run.

Open dropdowns and menus are separate windows, so they are painted onto the
window image at their anchor. Needs a built tape-decode for the profile list.

Run from the repository root:
    python3 scripts/dev/render_launcher_screenshots.py --version 4.3.0
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["DECODE_RUST_GUI_NO_UPDATE_CHECK"] = "1"

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--version", default="dev", help="version shown in the Update menu")
parser.add_argument("--out", type=Path, default=ROOT / "docs" / "images")
args = parser.parse_args()
sys.argv = sys.argv[:1]

import decode_launcher  # noqa: E402
from PyQt6.QtCore import QPoint  # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter, QPen  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMenuBar, QWidget  # noqa: E402

decode_launcher.VERSION = args.version
args.out.mkdir(parents=True, exist_ok=True)

app = QApplication(sys.argv)
decode_launcher.apply_theme(app, decode_launcher.THEME_DARK)
window = decode_launcher.DecodeLauncherWindow()
window.show()


def pump(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)


def with_popup(popup: QWidget, anchor: QPoint) -> QImage:
    """The window image with `popup` painted at `anchor`, the canvas grown
    when the popup runs past the bottom edge."""
    base = window.grab().toImage()
    pix = popup.grab()
    height = max(base.height(), anchor.y() + pix.height() + 2)
    image = QImage(base.width(), height, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.drawImage(0, 0, base)
    painter.drawPixmap(anchor, pix)
    painter.setPen(QPen(QColor(120, 120, 120)))
    painter.drawRect(anchor.x(), anchor.y(), pix.width() - 1, pix.height() - 1)
    painter.end()
    return image


pump(1.5)
window.input_edit.setText("/captures/VHS_NTSC_LP_Family_Tape_02_40msps.flac")
window.threads_spin.setValue(8)
pump(2.0)
window.grab().save(str(args.out / "launcher-dark.png"))

window.input_edit.setText("/captures/NTSC_βmax_HiFi_Tape_01_40msps.flac")
pump(2.0)
combo = window.profile_selector.format_combo
combo.showPopup()
pump(0.5)
image = with_popup(combo.view().window(), combo.mapTo(window, QPoint(0, combo.height())))
combo.hidePopup()
image.save(str(args.out / "launcher-format-dark.png"))

bar = window.findChild(QMenuBar)
update = next(action for action in bar.actions() if action.text() == "&Update")
corner = bar.actionGeometry(update).bottomLeft()
menu = update.menu()
menu.popup(bar.mapToGlobal(corner))
pump(0.5)
image = with_popup(menu, bar.mapTo(window, corner))
menu.hide()
image.save(str(args.out / "launcher-update-menu-dark.png"))

view = next(action for action in bar.actions() if action.text() == "&View")
corner = bar.actionGeometry(view).bottomLeft()
menu = view.menu()
menu.popup(bar.mapToGlobal(corner))
pump(0.5)
image = with_popup(menu, bar.mapTo(window, corner))
menu.hide()
image.save(str(args.out / "launcher-view-menu-dark.png"))

reference = window._reference()
reference.show_command("decode")
pump(1.0)
reference.grab().save(str(args.out / "launcher-command-reference-dark.png"))
reference.close()

window.input_edit.setText("/captures/Camcorder_out_cvbs_pal_16-bit_17.9msps.flac")
window.tool_combo.setCurrentIndex(
    [tool.subcommand for tool in decode_launcher.TOOLS].index("cvbs-decode")
)
pump(2.5)
window.grab().save(str(args.out / "launcher-cvbs-dark.png"))

window.tool_combo.setCurrentIndex(0)
window.input_edit.setText("/captures/VHS_PAL_SP_Concert_Tape_07_hifi_rf_8-bit_10msps.flac")
pump(2.0)
window._open_hifi_window()
hifi = window._hifi_window
hifi.threads_spinbox.setValue(8)
for section in hifi._sections:
    if section.title.text().startswith("Expander Controls"):
        section.set_collapsed(False)
pump(1.0)
hifi.grab().save(str(args.out / "launcher-hifi-window-dark.png"))
hifi.close()

window.tool_combo.setCurrentIndex(0)
window.input_edit.setText("/captures/Hi8_PAL_SP_Holiday_Tape_03_40msps.flac")
pump(2.0)
window.decode_hifi_check.setChecked(True)
pump(0.5)
window.tabs.setCurrentIndex(1)
window._hifi_panel.threads_spinbox.setValue(8)
pump(1.0)
window.grab().save(str(args.out / "launcher-hifi-tab-dark.png"))

window.decode_hifi_check.setChecked(False)
window.tool_combo.setCurrentIndex(
    [tool.subcommand for tool in decode_launcher.TOOLS].index("list-profiles")
)
pump(0.5)
window._start_selected_tool()
end = time.monotonic() + 60.0
while window.log_panel.busy() and time.monotonic() < end:
    pump(0.1)
bar = window.log_panel.view.verticalScrollBar()
bar.setValue(bar.minimum())
pump(0.3)
window.grab().save(str(args.out / "launcher-log-tab-dark.png"))

print(
    f"wrote {args.out}/launcher-dark.png, launcher-format-dark.png, "
    "launcher-update-menu-dark.png, launcher-view-menu-dark.png, launcher-command-reference-dark.png, "
    "launcher-cvbs-dark.png, launcher-hifi-window-dark.png, "
    "launcher-hifi-tab-dark.png, launcher-log-tab-dark.png"
)
