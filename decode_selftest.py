#!/usr/bin/env python3
"""Self-contained bundle smoke test for decode-rust-gui.

Invoked via `decode-rust-gui --selftest` (handled in decode.py before CLI
passthrough). Proves the PyInstaller bundle is self-contained:

1. PyQt6 bindings import and a QApplication can be constructed offscreen.
   This loads the Qt platform plugin (qwindows.dll / libqxcb.so /
   libqcocoa.dylib) from the bundle -- the exact failure mode that surfaces
   to users as "PyQt6 missing / Python required" when the plugin or the Qt6
   runtime DLLs are not bundled.
2. The bundled Qt is isolated from the host: it searches for plugins only in
   the bundle (whatever QT_PLUGIN_PATH / QT_QPA_PLATFORM_PLUGIN_PATH the host
   sets), and programs the launcher starts get an environment with no trace
   of the bundle.
3. The bundled Rust `tape-decode` binary resolves and runs `list-profiles`,
   proving the decoder binary is packaged and executable, and has the
   `cvbs-decode` command the Tool list runs. Its help lists its commands
   and each command's help reads: the Help menu's command reference.
4. CVBS single-output profile detection works through the bundled binary
   (`write-profile --out -`): CVBS format profiles (SMPTE Type C,
   Quadruplex, and the direct-composite SECAM variants -- single combined
   .tbc output) read back as composite, and a colour-under profile (VHS)
   does not. The standard of a profile's FM audio, which decides whether
   `hifi-decode` takes it, reads back the same way.
5. On x86-64, `tape-decode cpu-level` reports the CPU's x86-64 level, which
   the launcher's Auto build choice uses.
6. The HiFi-Decode window builds and makes a `hifi-decode` command, and a
   bundle carries the Qt module its preview plays through.
7. The launcher's Log tab runs the bundled binary as a child process and
   shows what it writes.

Prints `SELFTEST OK` and exits 0 on success; exits non-zero with a clear
message on failure. Designed to run headless in CI via QT_QPA_PLATFORM=offscreen.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from decode_runtime import bundle_dir, child_environment, isolate_qt_environment


# The Format dropdown's full tape format names. Fixed by project rule: change
# them only when the user asks for that change, here and in decode_detect.
FULL_FORMAT_NAMES = {
    "VHS": "VHS",
    "SVHS": "S-VHS",
    "BETAMAX": "Betamax (β)",
    "SUPERBETA": "SuperBeta (β)",
    "BETACAM": "Betacam (β)",
    "VIDEO8": "Video8",
    "HI8": "Hi8",
    "UMATIC": "U-matic",
    "VIDEO2000": "Video 2000",
    "VCR": "Philips VCR",
    "EIAJ": "EIAJ Type I",
    "TYPEB": '1" Type-B',
    "TYPEC": '1" Type-C',
    "QUADRUPLEX": '2" Quad',
    "VHD": "VHD (Video High Density)",
    "CVBS": "Composite Video (CVBS)",
}


def _isolation_failures(library_paths: list[str]) -> list[str]:
    """Check a frozen bundle against the host in both directions."""
    bundle = bundle_dir()
    if bundle is None:
        return []
    failures: list[str] = []

    # Qt adds the executable's own directory itself; everything else it
    # searches must be inside the bundle.
    allowed = (bundle.resolve(), Path(sys.executable).resolve().parent)
    for entry in library_paths:
        path = Path(entry).resolve()
        if not any(path == root or root in path.parents for root in allowed):
            failures.append(f"Qt searches for plugins outside the bundle: {entry}")

    roots = {str(bundle), str(bundle.resolve())}
    for name, value in child_environment().items():
        if name.startswith("_PYI_") or any(root in value for root in roots):
            failures.append(f"child process environment exposes the bundle: {name}={value}")
    return failures


def run_selftest() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    isolate_qt_environment()
    failures: list[str] = []

    # 1) PyQt6 bindings + Qt platform plugin load.
    library_paths: list[str] = []
    try:
        from PyQt6.QtCore import QCoreApplication
        from PyQt6.QtGui import QGuiApplication  # noqa: F401
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv)
        app.processEvents()
        library_paths = list(QCoreApplication.libraryPaths())
        app.quit()
    except Exception as exc:  # noqa: BLE001
        failures.append(f"PyQt6/Qt platform plugin: {exc}")

    # 2) Isolation of the bundled Qt from the host, and of the host from it.
    failures.extend(_isolation_failures(library_paths))

    # 3) Bundled Rust tape-decode binary resolves and runs.
    try:
        from decode_runtime import list_profiles

        profiles = list_profiles(timeout_seconds=30)
        if not profiles:
            failures.append("tape-decode list-profiles returned no profiles")
        import subprocess

        from decode_runtime import build_tape_decode_command

        asked = subprocess.run(
            build_tape_decode_command(["cvbs-decode", "--help"]),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=child_environment(),
        )
        if asked.returncode != 0:
            failures.append(f"tape-decode has no cvbs-decode command: {asked.stderr.strip()[-200:]}")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"tape-decode binary: {exc}")

    # 3a) The Help menu's command reference reads the bundled binary's help:
    #     it lists the commands the Tool list runs, and each command's help reads.
    try:
        from decode_runtime import tape_decode_commands, tape_decode_help

        listed = [name for name, _summary in tape_decode_commands(tape_decode_help(timeout_seconds=30))]
        missing = [
            name
            for name in ("decode", "cvbs-decode", "hifi-decode", "list-profiles", "compare", "write-profile")
            if name not in listed
        ]
        if missing:
            failures.append(f"command reference: tape-decode --help does not list {', '.join(missing)} (got {listed})")
        for name in listed:
            if "Usage:" not in tape_decode_help(name, timeout_seconds=30):
                failures.append(f"command reference: tape-decode {name} --help has no usage line")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"command reference: {exc}")

    # 4) CVBS single-output profile detection via the bundled binary.
    try:
        from decode_runtime import profile_is_composite

        cvbs_profile = None
        secam_cvbs_profile = None
        under_profile = None
        for name in profiles or []:
            upper = name.upper()
            if cvbs_profile is None and (
                "QUADRUPLEX" in upper or "TYPEC" in upper or "TYPEB" in upper or "VHD" in upper
            ):
                cvbs_profile = name
            if secam_cvbs_profile is None and upper.startswith("SECAM") and (
                "QUADRUPLEX" in upper or "TYPEC" in upper
            ):
                secam_cvbs_profile = name
            if under_profile is None and "VHS" in upper and not upper.startswith("SECAM"):
                under_profile = name
        if cvbs_profile is None:
            failures.append("no CVBS profile found in list-profiles output")
        elif profile_is_composite(profile=cvbs_profile, timeout_seconds=30) is not True:
            failures.append(f"CVBS detection: {cvbs_profile} not reported as composite")
        if secam_cvbs_profile is None:
            failures.append("no SECAM QUAD/TYPEC profile found in list-profiles output")
        elif profile_is_composite(profile=secam_cvbs_profile, timeout_seconds=30) is not True:
            failures.append(
                f"CVBS detection: {secam_cvbs_profile} not reported as single-output CVBS"
            )
        if under_profile is not None:
            if profile_is_composite(profile=under_profile, timeout_seconds=30) is not False:
                failures.append(f"CVBS detection: {under_profile} wrongly reported as composite")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"CVBS profile detection: {exc}")

    # 4a) A CVBS capture profile is a baseband one writing a single .tbc; a tape
    # profile is not baseband.
    try:
        from decode_runtime import flattened_is_baseband, flattened_is_composite, flattened_profile

        for name, baseband in (
            ("PAL_CVBS", True),
            ("NTSC_CVBS", True),
            ("NTSC_CVBS_240P", True),
            ("PAL_CVBS_288P", True),
            ("PAL_VHS", False),
        ):
            data = flattened_profile(name, timeout_seconds=30)
            if data is None:
                failures.append(f"baseband detection: {name} could not be flattened")
            elif flattened_is_baseband(data) is not baseband:
                failures.append(f"baseband detection: {name} baseband is not {baseband}")
            elif baseband and not flattened_is_composite(data):
                failures.append(f"baseband detection: {name} not reported as composite")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"baseband profile detection: {exc}")

    # 4e) The FM audio hifi-decode decodes: VHS HiFi, Video8 and Hi8 AFM,
    # Betamax HiFi, and none for a format without it.
    try:
        from decode_runtime import flattened_fm_audio_system, flattened_profile

        for name, system in (
            ("PAL_VHS", "vhs_hifi"),
            ("PAL_HI8", "video8_afm"),
            ("NTSC_BETAMAX_HIFI", "beta_hifi"),
            ("PAL_CVBS", None),
        ):
            data = flattened_profile(name, timeout_seconds=30)
            if data is None:
                failures.append(f"FM audio detection: {name} could not be flattened")
            elif flattened_fm_audio_system(data) != system:
                failures.append(
                    f"FM audio detection: {name} gave {flattened_fm_audio_system(data)!r}, not {system!r}"
                )
    except Exception as exc:  # noqa: BLE001
        failures.append(f"FM audio detection: {exc}")

    # 4b) A vhs-decode params file reaches the bundled binary: turning on
    # is_composite_color through rf_params makes a VHS profile composite.
    try:
        import tempfile

        from decode_runtime import profile_is_composite

        with tempfile.TemporaryDirectory() as tmp:
            params = Path(tmp) / "params.json"
            params.write_text('{"rf_params": {"is_composite_color": true}}', encoding="utf-8")
            if profile_is_composite("PAL_VHS", params_file=str(params), timeout_seconds=30) is not True:
                failures.append("params file: rf_params override not applied by tape-decode")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"params file: {exc}")

    # 4c) On x86-64 the bundle's baseline build reports the CPU's level, which
    # Auto's build choice rests on.
    try:
        from decode_runtime import MICROARCH_LEVELS, host_microarch_level, native_host_arch

        if native_host_arch() == "x86_64":
            level = host_microarch_level()
            if level not in MICROARCH_LEVELS:
                failures.append(f"tape-decode cpu-level gave no x86-64 level (got {level!r})")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"CPU level detection: {exc}")

    # 4d) Level builds sit where the resolver looks: when the bundle carries any,
    # the build it picks is one of them, not the bare baseline beside them.
    try:
        from decode_runtime import resolve_tape_decode_prefix

        root = bundle_dir()
        if root is not None and any(root.glob("target-x86-64-v*")):
            chosen = Path(resolve_tape_decode_prefix()[0])
            if not any(part.startswith("target-x86-64-v") for part in chosen.parts):
                failures.append(f"bundled level builds not found; resolved {chosen}")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"level build resolution: {exc}")

    # 5) File-name detection against the bundled profiles, and the update module.
    try:
        import decode_update  # noqa: F401
        from decode_detect import detect

        found = detect("VHS_NTSC_LP_Tape_02_20msps.flac", profiles or [])
        if (found.profile, found.input_format, found.frequency_mhz) != ("NTSC_VHS_LP", "flac", "20"):
            failures.append(f"file-name detection: unexpected {found}")
        found = detect("capture_cvbs_pal_16-bit_17.9msps.flac", profiles or [])
        if (found.profile, found.frequency_mhz) != ("PAL_CVBS", "17.9"):
            failures.append(f"file-name detection: unexpected {found}")
        found = detect("console_cvbs_ntsc_240p_28.6msps.flac", profiles or [])
        if (found.profile, found.frequency_mhz) != ("NTSC_CVBS_240P", "28.6"):
            failures.append(f"file-name detection: unexpected {found}")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"file-name detection: {exc}")

    # 6) Tape format names are fixed full names (project rule, CLAUDE.md).
    try:
        from decode_detect import FORMAT_LABELS

        if FORMAT_LABELS != FULL_FORMAT_NAMES:
            changed = sorted(
                key
                for key in FULL_FORMAT_NAMES.keys() | FORMAT_LABELS.keys()
                if FORMAT_LABELS.get(key) != FULL_FORMAT_NAMES.get(key)
            )
            failures.append(f"tape format names altered: {', '.join(changed)}")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"tape format names: {exc}")

    # 7) The HiFi-Decode window builds and makes a hifi-decode command; a
    #    bundle carries the Qt module its preview plays through.
    try:
        from PyQt6.QtWidgets import QApplication

        import decode_hifi_gui

        app = QApplication.instance() or QApplication(sys.argv)
        window = decode_hifi_gui.HifiDecodeWindow(input_file="VHS_PAL_SP_Tape_07_hifi_rf_8-bit_10msps.flac")
        built = decode_hifi_gui.hifi_arguments(window.get_values(), window._current_carriers(), preview=False)
        window.close()
        window.deleteLater()
        app.processEvents()
        if built[:5] != ["hifi-decode", "--profile", "PAL_VHS", "--frequency", "10"]:
            failures.append(f"HiFi-Decode window: unexpected command {built}")
        if getattr(sys, "frozen", False) and decode_hifi_gui.QAudioSink is None:
            failures.append(f"HiFi-Decode window: PyQt6.QtMultimedia did not load: {decode_hifi_gui.AUDIO_IMPORT_ERROR}")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"HiFi-Decode window: {exc}")

    # 8) The Log tab runs the binary and shows what it writes.
    try:
        import time

        from PyQt6.QtWidgets import QApplication

        from decode_log import LogPanel
        from decode_runtime import build_tape_decode_command

        app = QApplication.instance() or QApplication(sys.argv)
        panel = LogPanel()
        panel.start(
            build_tape_decode_command(["list-profiles"]),
            Path.cwd(),
            child_environment(),
            "tape-decode list-profiles",
        )
        deadline = time.monotonic() + 30.0
        while panel.busy() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        shown = panel.text()
        if panel.busy():
            panel.shutdown()
            failures.append("Log tab: list-profiles did not end")
        elif "PAL_VHS" not in shown or "finished with exit code 0" not in shown:
            failures.append(f"Log tab: unexpected output {shown[-200:]!r}")
        panel.deleteLater()
        app.processEvents()
    except Exception as exc:  # noqa: BLE001
        failures.append(f"Log tab: {exc}")

    if failures:
        for item in failures:
            print(f"SELFTEST FAIL: {item}", file=sys.stderr)
        print("SELFTEST FAIL", file=sys.stderr)
        return 1

    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_selftest())
