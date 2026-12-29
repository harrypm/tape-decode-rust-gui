#!/usr/bin/env python3
from __future__ import annotations

import os
from pathlib import Path

import PyInstaller.__main__

os.environ.setdefault("SETUPTOOLS_RUST_CARGO_PROFILE", "release")


_LEVELS: tuple[str, ...] = ("x86-64-v1", "x86-64-v2", "x86-64-v3", "x86-64-v4")
# Triples we may produce level builds for on Windows CI
_TRIPLES: tuple[str, ...] = ("x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc")


def _binary_name() -> str:
    return "tape-decode.exe" if os.name == "nt" else "tape-decode"


def _resolve_tape_decode_bin() -> Path:
    explicit = os.environ.get("TAPE_DECODE_BIN", "").strip()
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return p.resolve()
    bin_name = _binary_name()
    repo_root = Path.cwd()
    # Prefer a level build (lowest first = v1) as the default root binary.
    # This ensures the bare "." binary inside the bundle is always runnable
    # on any x86-64 host (CI verification and end-users on older CPUs).
    for lvl in _LEVELS:
        for tri in _TRIPLES:
            p = repo_root / f"target-{lvl}" / tri / "release" / bin_name
            if p.is_file():
                return p.resolve()
    # Legacy single-build locations and generic target/
    candidates = [
        Path(r"target\x86_64-pc-windows-msvc\release\tape-decode.exe"),
        Path(r"target\aarch64-pc-windows-msvc\release\tape-decode.exe"),
        Path(r"target\release\tape-decode.exe"),
    ]
    for candidate in candidates:
        if candidate and candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        "Could not find tape-decode.exe. Build it before running this packaging script."
    )


def _discover_level_binaries() -> list[tuple[Path, str]]:
    """Find per-level optimized binaries laid out as target-x86-64-vN/<triple>/release/...

    Returns (src_path, dest_dir) for --add-binary, whose destination is the
    directory the file goes in: the binary lands at <dest_dir>/<bin_name>.
    """
    bin_name = _binary_name()
    repo_root = Path.cwd()
    results: list[tuple[Path, str]] = []
    for lvl in _LEVELS:
        for tri in _TRIPLES:
            p = repo_root / f"target-{lvl}" / tri / "release" / bin_name
            if p.is_file():
                dest = f"target-{lvl}/{tri}/release"
                results.append((p.resolve(), dest))
                break
    return results


def main() -> None:
    tape_decode_bin = _resolve_tape_decode_bin()
    print(f"Bundling default {tape_decode_bin}")

    # A folder bundle (dist/decode-rust-gui/ with the EXE and _internal/): the
    # launcher starts from the files as they lie, with nothing to unpack. Of
    # Qt it holds what the imported modules need (QtCore, QtGui, QtWidgets,
    # QtMultimedia and their plugins), which PyInstaller's PyQt6 hooks collect.
    pyi_args: list[str] = [
        "decode.py",
        "--hidden-import",
        "decode_launcher",
        "--hidden-import",
        "decode_runtime",
        "--hidden-import",
        "decode_selftest",
        "--hidden-import",
        "decode_detect",
        "--hidden-import",
        "decode_update",
        "--hidden-import",
        "decode_version",
        "--hidden-import",
        "decode_hifi_gui",
        "--hidden-import",
        "decode_log",
        "--add-binary",
        f"{tape_decode_bin};.",
        "--add-data",
        f"crates\\tape-decode-cli\\src\\profiles\\profiles.json;.",
        # The window icon's fallbacks for _resolve_icon_path (the EXE's own
        # embedded icon comes first): the multi-size ICO and the PNG, in
        # resources/icon of the bundle.
        "--add-data",
        "resources\\icon\\tape-decode-rust.ico;resources\\icon",
        "--add-data",
        "resources\\icon\\tape-decode-rust-256.png;resources\\icon",
        "--icon",
        "resources\\icon\\tape-decode-rust.ico",
        "--onedir",
        # A console program, so `decode-rust-gui.exe list-profiles` and
        # --selftest write to the terminal they are run in. Started from
        # Explorer or a shortcut it would get a console window of its own,
        # which the bootloader hides.
        "--hide-console",
        "hide-early",
        "-y",
        "--clean",
        "--name",
        "decode-rust-gui",
    ]

    for src, dest in _discover_level_binaries():
        print(f"Bundling level binary {src} -> {dest}")
        pyi_args += ["--add-binary", f"{src};{dest}"]

    PyInstaller.__main__.run(pyi_args)


if __name__ == "__main__":
    main()
