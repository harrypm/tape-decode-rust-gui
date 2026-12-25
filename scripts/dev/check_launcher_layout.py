#!/usr/bin/env python3
"""Check that the Decode Launcher form does not move while it is used.

Opens the launcher off-screen, records the on-window geometry of every
visible widget, drives the selections that change labels and choices (profile
parts, a composite profile, file-name detection, thread count, the profile
params JSON path) and reports any widget whose position or size changed. Exits 1 if
anything moved.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen python3 scripts/dev/check_launcher_layout.py
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("DECODE_RUST_GUI_NO_UPDATE_CHECK", "1")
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
sys.exit(1 if moved_total else 0)
