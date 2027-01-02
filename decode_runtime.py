#!/usr/bin/env python3
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Iterator, Mapping, Optional, Sequence


# x86-64 microarchitecture levels, ordered lowest to highest. These map directly
# to the Rust `-C target-cpu` values for x86_64, and to the artifact directory
# names emitted by the project's CI workflow (.github/workflows/build.yml):
#     CARGO_TARGET_DIR=target-x86-64-vN        cargo build --release ...
# Mirroring the CI convention lets locally-built artifacts be picked up
# without any extra wiring.
MICROARCH_LEVELS: tuple[str, ...] = ("x86-64-v1", "x86-64-v2", "x86-64-v3", "x86-64-v4")
MICROARCH_AUTO: str = ""
MICROARCH_LEVEL_TO_TARGET_CPU: dict[str, str] = {
    "x86-64-v1": "x86-64",
    "x86-64-v2": "x86-64-v2",
    "x86-64-v3": "x86-64-v3",
    "x86-64-v4": "x86-64-v4",
}


def _env_forced_level() -> str:
    """Check for an environment-forced microarch level (used by CI verification
    and power users). Checked before falling back to Auto behavior.
    """
    for k in ("TAPE_DECODE_MICROARCH", "MICROARCH_LEVEL", "TAPE_DECODE_LEVEL"):
        v = os.environ.get(k, "").strip()
        if v:
            return normalize_microarch_level(v)
    return MICROARCH_AUTO


def bundle_dir() -> Optional[Path]:
    """Directory holding the frozen bundle's private files, or None when
    running from source."""
    meipass = getattr(sys, "_MEIPASS", "")
    return Path(meipass) if meipass else None


def _inside_bundle(entry: str, bundle: Path) -> bool:
    if not entry:
        return False
    root = os.path.normcase(os.path.normpath(str(bundle)))
    path = os.path.normcase(os.path.normpath(entry))
    return path == root or path.startswith(root + os.sep)


# What the host had in the variables the bundle replaces for its own Qt.
_host_qt_environment: dict[str, Optional[str]] = {}
# Keeps the bundled Qt's folder on the DLL search path for the process's life.
_dll_directories: list = []


def isolate_qt_environment() -> None:
    """Make the frozen bundle's Qt load only its own libraries and plugins.

    Must run before PyQt6 is imported. Does nothing when running from source.
    """
    bundle = bundle_dir()
    if bundle is None or _host_qt_environment:
        return
    qt_root = bundle / "PyQt6" / "Qt6"
    plugins = qt_root / "plugins"
    replacements: dict[str, Optional[str]] = {
        "QT_PLUGIN_PATH": str(plugins),
        "QT_QPA_PLATFORM_PLUGIN_PATH": str(plugins / "platforms"),
        # A host style plugin cannot load into the bundled Qt.
        "QT_STYLE_OVERRIDE": None,
    }
    for name, value in replacements.items():
        _host_qt_environment[name] = os.environ.get(name)
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

    if os.name == "nt":
        # PyQt6 and the Windows loader both take a Qt6Core.dll lying next to
        # the executable ahead of the bundled one. Once the bundled libraries
        # are loaded by full path, every later lookup by name resolves to them.
        qt_bin = qt_root / "bin"
        os.environ["PATH"] = f"{qt_bin}{os.pathsep}{os.environ.get('PATH', '')}"
        for module in ("Qt6Core", "Qt6Gui", "Qt6Widgets", "Qt6Network", "Qt6Multimedia"):
            library = qt_bin / f"{module}.dll"
            if library.is_file():
                ctypes.WinDLL(str(library))
        # With such a Qt6Core.dll present PyQt6 names the executable's folder
        # as the place to find Qt, and Python loads extension modules without
        # looking at PATH: the other bundled Qt libraries need naming too.
        _dll_directories.append(os.add_dll_directory(str(qt_bin)))


def child_environment(extra: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    """Environment for programs started from the launcher: the host's own,
    without anything the frozen bundle set up for itself."""
    env = dict(os.environ)
    for name, value in _host_qt_environment.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    # The launcher's own X11 window identity.
    env.pop("RESOURCE_NAME", None)

    bundle = bundle_dir()
    if bundle is not None:
        for name in list(env):
            # Bootloader state: a frozen program started with it would take
            # itself for a worker of this launcher.
            if name.startswith("_PYI_"):
                del env[name]
                continue
            entries = env[name].split(os.pathsep)
            kept = [entry for entry in entries if not _inside_bundle(entry, bundle)]
            if len(kept) == len(entries):
                continue
            if kept:
                env[name] = os.pathsep.join(kept)
            else:
                del env[name]

    if extra:
        env.update(extra)
    return env


@contextlib.contextmanager
def host_dll_search_path() -> Iterator[None]:
    """Create child processes with the host's DLL search path.

    On Windows the frozen bootloader adds the bundle directory to the process
    DLL search path, and child processes inherit that setting.
    """
    bundle = bundle_dir()
    if os.name != "nt" or bundle is None:
        yield
        return
    kernel32 = ctypes.windll.kernel32
    kernel32.SetDllDirectoryW(None)
    try:
        yield
    finally:
        kernel32.SetDllDirectoryW(str(bundle))


# Completed probe results by (binary path, mtime); a probe that timed out is
# retried on the next resolution.
_probe_results: dict[tuple[str, int], bool] = {}


def _binary_seems_runnable(p: Path) -> bool:
    """Probe whether a candidate tape-decode binary can actually execute
    'list-profiles' on the current host without an illegal-instruction crash.

    Used only for Auto selection so we skip level-optimized binaries whose
    required CPU features are not available locally.
    """
    try:
        key = (str(p), p.stat().st_mtime_ns)
    except OSError:
        return False
    cached = _probe_results.get(key)
    if cached is not None:
        return cached
    try:
        completed = subprocess.run(
            [str(p), "list-profiles"],
            capture_output=True,
            text=True,
            timeout=4.0,
            check=False,
            env=child_environment(),
        )
    except Exception:
        return False
    combined = ((completed.stdout or "") + (completed.stderr or "")).lower()
    runnable = completed.returncode in (0, 1, 2) and not any(
        x in combined for x in ("illegal instruction", "sigill", "trace/breakpoint")
    )
    _probe_results[key] = runnable
    return runnable


def _binary_name() -> str:
    return "tape-decode.exe" if os.name == "nt" else "tape-decode"


def _repo_root() -> Path:
    return Path(__file__).resolve().parent


def _native_triple() -> str:
    """Return the Rust target triple that matches the current OS/arch.

    Used for the `--target` argument when invoking cargo locally.
    """
    system = sys.platform
    machine = platform.machine().lower()
    if system.startswith("linux"):
        if machine in ("x86_64", "amd64"):
            return "x86_64-unknown-linux-gnu"
        if machine in ("aarch64", "arm64"):
            return "aarch64-unknown-linux-gnu"
    if system == "darwin":
        if machine in ("x86_64", "amd64"):
            return "x86_64-apple-darwin"
        if machine in ("aarch64", "arm64"):
            return "aarch64-apple-darwin"
    if os.name == "nt":
        if machine in ("x86_64", "amd64"):
            return "x86_64-pc-windows-msvc"
        if machine in ("aarch64", "arm64"):
            return "aarch64-pc-windows-msvc"
    raise RuntimeError(f"Unsupported host platform: {system}/{machine}")


def native_host_arch() -> str:
    """Return 'x86_64' / 'aarch64' / 'unknown' for the current host."""
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    if machine in ("aarch64", "arm64"):
        return "aarch64"
    return "unknown"


def normalize_microarch_level(level: Optional[str]) -> str:
    """Coerce arbitrary user input to a known level or MICROARCH_AUTO."""
    if not level:
        return MICROARCH_AUTO
    candidate = level.strip().lower()
    for entry in MICROARCH_LEVELS:
        if candidate == entry or candidate == entry.replace("x86-64-", ""):
            return entry
    return MICROARCH_AUTO


def microarch_target_cpu(level: str) -> str:
    """Map a microarch level to the corresponding `-C target-cpu` value."""
    return MICROARCH_LEVEL_TO_TARGET_CPU.get(level, "native")


def microarch_target_dir(level: str) -> Optional[str]:
    """Return the CARGO_TARGET_DIR matching the level, or None for Auto."""
    if not level:
        return None
    return f"target-{level}"


def _dedupe_paths(paths: Iterable[Path]) -> list[Path]:
    deduped: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        key = str(path.resolve(strict=False))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(path)
    return deduped


_host_level: dict[str, Optional[str]] = {}


def host_microarch_level() -> Optional[str]:
    """The highest x86-64 level this CPU and OS run, as `tape-decode cpu-level`
    reports it (CPUID plus the OS's AVX / AVX-512 state support). Builds are
    asked lowest level first, since a higher one can fault before answering
    on a CPU below its level. None off x86-64, or when no build answers (one
    too old to have `cpu-level`)."""
    if "level" in _host_level:
        return _host_level["level"]
    level: Optional[str] = None
    if native_host_arch() == "x86_64":
        for candidate in _level_probe_order():
            try:
                completed = subprocess.run(
                    [str(candidate), "cpu-level"],
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                    check=False,
                    env=child_environment(),
                )
            except (OSError, subprocess.SubprocessError):
                continue
            answer = completed.stdout.strip()
            if completed.returncode == 0 and answer in MICROARCH_LEVELS:
                level = answer
                break
    _host_level["level"] = level
    return level


def _level_probe_order() -> list[Path]:
    """Every tape-decode binary that exists, the x86-64-v1 builds first, then the
    unlevelled ones (baseline builds), then the higher levels in rising order."""
    def rank(path: Path) -> int:
        for index, level in enumerate(MICROARCH_LEVELS):
            if f"target-{level}" in path.parts:
                return 0 if index == 0 else index + 1
        return 1

    paths = _candidate_binary_paths(MICROARCH_AUTO, auto_levels=MICROARCH_LEVELS)
    return [path for path in sorted(paths, key=rank) if path.is_file()]


def levels_up_to(host_level: str) -> list[str]:
    """The microarch levels a host at `host_level` runs, lowest first."""
    return list(MICROARCH_LEVELS[: MICROARCH_LEVELS.index(host_level) + 1])


def _candidate_binary_paths(
    level: str = MICROARCH_AUTO, auto_levels: Optional[Sequence[str]] = None
) -> list[Path]:
    binary = _binary_name()
    repo_root = _repo_root()
    candidates: list[Path] = []

    meipass = getattr(sys, "_MEIPASS", "")
    meipass_path = Path(meipass) if meipass else None

    try:
        triple = _native_triple()
    except RuntimeError:
        triple = None

    # Structured per-level paths (target-x86-64-vN/<triple>/release) are preferred
    # so that an explicit level or Auto can select the matching optimized binary
    # even when a bare default binary is also present in the bundle root.
    # For Auto we insert highest-to-lowest so the best runnable one wins.
    if triple:
        if level:
            if meipass_path:
                candidates.append(
                    meipass_path / f"target-{level}" / triple / "release" / binary
                )
            candidates.append(
                repo_root / f"target-{level}" / triple / "release" / binary
            )
        else:
            # Auto: only levels this CPU runs, highest first; every level when
            # the CPU's level is unknown (the run probe then guards).
            if auto_levels is None:
                host = host_microarch_level()
                auto_levels = levels_up_to(host) if host else MICROARCH_LEVELS
            for auto_level in reversed(auto_levels):
                if meipass_path:
                    candidates.append(
                        meipass_path / f"target-{auto_level}" / triple / "release" / binary
                    )
                candidates.append(
                    repo_root / f"target-{auto_level}" / triple / "release" / binary
                )

    # Bare default (the binary we place at "." inside the PyInstaller bundle).
    # This is intentionally a safe baseline (v1). It is only used if no structured
    # level binary was found or selected.
    if meipass_path:
        candidates.append(meipass_path / binary)

    exe_dir = Path(sys.executable).resolve(strict=False).parent
    candidates.extend(
        [
            exe_dir / binary,
            exe_dir / "bin" / binary,
            exe_dir / ".." / binary,
        ]
    )

    # Legacy single-target and generic layouts last.
    candidates.extend(
        [
            repo_root / "target" / "release" / binary,
            repo_root / "target" / "debug" / binary,
            repo_root / "target" / "x86_64-unknown-linux-gnu" / "release" / binary,
            repo_root / "target" / "x86_64-pc-windows-msvc" / "release" / binary,
            repo_root / "target" / "aarch64-apple-darwin" / "release" / binary,
            repo_root / "target" / "x86_64-apple-darwin" / "release" / binary,
        ]
    )

    return _dedupe_paths(candidates)


def resolve_tape_decode_prefix(level: str = MICROARCH_AUTO) -> list[str]:
    level = normalize_microarch_level(level)
    if level == MICROARCH_AUTO:
        forced = _env_forced_level()
        if forced != MICROARCH_AUTO:
            level = forced
    for candidate in _candidate_binary_paths(level):
        if candidate.is_file():
            # For explicit level we trust the on-disk match (user asked for it).
            # For Auto we only accept binaries that actually execute on this host
            # (skip higher levels whose CPU features are unavailable).
            if level != MICROARCH_AUTO or _binary_seems_runnable(candidate):
                return [str(candidate)]
            # continue to lower level for Auto
            continue

    on_path = shutil.which(_binary_name()) or shutil.which("tape-decode")
    if on_path:
        return [on_path]

    repo_root = _repo_root()
    if (repo_root / "Cargo.toml").is_file() and shutil.which("cargo"):
        return ["cargo", "run", "--release", "--bin", "tape-decode", "--"]

    raise FileNotFoundError(
        "Could not locate tape-decode binary. Build it first or add it to PATH."
    )


def build_tape_decode_command(
    args: Sequence[str],
    *,
    level: str = MICROARCH_AUTO,
) -> list[str]:
    return resolve_tape_decode_prefix(level=level) + list(args)


def build_cargo_command(level: str) -> list[str]:
    """Return the `cargo build` command line for rebuilding `tape-decode`
    at the given microarchitecture level. Uses the host triple and the
    `target-x86-64-vN` directory layout matching the project's CI.
    """
    level = normalize_microarch_level(level)
    if not level:
        raise ValueError("An explicit microarch level is required.")
    triple = _native_triple()
    cmd = [
        "cargo",
        "build",
        "--release",
        "--target",
        triple,
        "--bin",
        "tape-decode",
    ]
    return cmd


def cargo_env_for_level(level: str) -> dict[str, str]:
    """Environment additions needed for a level-specific cargo build."""
    level = normalize_microarch_level(level)
    env = os.environ.copy()
    if not level:
        return env
    target_cpu = microarch_target_cpu(level)
    rustflags = env.get("RUSTFLAGS", "").strip()
    flag = f"-C target-cpu={target_cpu}"
    env["RUSTFLAGS"] = f"{rustflags} {flag}".strip() if rustflags else flag
    env["CARGO_TARGET_DIR"] = microarch_target_dir(level) or env.get(
        "CARGO_TARGET_DIR", "target"
    )
    return env


def run_tape_decode(
    args: Sequence[str],
    *,
    cwd: str | None = None,
    level: str = MICROARCH_AUTO,
) -> int:
    command = build_tape_decode_command(args, level=level)
    return subprocess.call(command, cwd=cwd, env=child_environment())


def list_profiles(timeout_seconds: int = 20) -> list[str]:
    command = build_tape_decode_command(["list-profiles"])
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
        env=child_environment(),
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        raise RuntimeError(stderr or "tape-decode list-profiles failed")
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def tape_decode_help(command: str = "", timeout_seconds: int = 20) -> str:
    """The help tape-decode prints: its own without a command, else that
    command's long help. Read from the binary, so it is that build's own."""
    args = [command, "--help"] if command else ["--help"]
    completed = subprocess.run(
        build_tape_decode_command(args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
        env=child_environment(),
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or f"tape-decode {' '.join(args)} failed")
    return completed.stdout


def tape_decode_commands(help_text: str) -> list[tuple[str, str]]:
    """The (command, summary) pairs of the Commands section of tape-decode's
    own help, without the help command. A command's line is indented two
    spaces; a summary wrapped onto further lines is indented deeper."""
    commands: list[tuple[str, str]] = []
    lines = iter(help_text.splitlines())
    for line in lines:
        if line.strip() == "Commands:":
            break
    for line in lines:
        if not line.strip():
            break
        if line.startswith("   ") and commands:
            name, summary = commands[-1]
            commands[-1] = (name, f"{summary} {line.strip()}")
            continue
        name, _, summary = line.strip().partition(" ")
        commands.append((name, summary.strip()))
    return [(name, summary) for name, summary in commands if name != "help"]


def flattened_profile(
    profile: str,
    params_file: Optional[str] = None,
    *,
    level: str = MICROARCH_AUTO,
    timeout_seconds: int = 20,
) -> Optional[dict]:
    """The profile as tape-decode flattens it (`write-profile --out -`), with a
    vhs-decode params file's overrides when given. None when the profile cannot
    be resolved or flattened (missing binary, unknown profile, malformed JSON)."""
    args = ["write-profile", "--profile", profile, "--out", "-"]
    if params_file:
        args += ["--params-file", str(params_file)]
    command = build_tape_decode_command(args, level=level)
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
            env=child_environment(),
        )
    except Exception:
        return None
    if completed.returncode != 0:
        return None
    try:
        data = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("decoder_params"), dict):
        return None
    return data


def flattened_is_baseband(data: dict) -> bool:
    """Whether a flattened profile decodes a baseband composite capture (CVBS)
    rather than an FM recording."""
    return bool(data["decoder_params"].get("baseband", False))


def flattened_fm_audio_system(data: dict) -> Optional[str]:
    """The standard of a flattened profile's FM audio ("vhs_hifi", "video8_afm"
    or "beta_hifi"), which hifi-decode decodes; None when the format records no
    FM audio or its audio is not decoded."""
    channels = data["decoder_params"].get("fm_audio_channels")
    return channels.get("system") if isinstance(channels, dict) else None


def flattened_is_composite(data: dict) -> bool:
    """Whether a flattened profile writes a single combined CVBS .tbc.

    True for composite-colour formats (e.g. SMPTE Type C, Quadruplex - the luma
    output already contains the combined composite) and for direct-composite
    SECAM (Type C / Quadruplex: SECAM colour system with no chroma carrier
    multiplication - the single .tbc is the full demodulated composite).
    False for colour-under profiles (separate _chroma.tbc).
    """
    params = data["decoder_params"]
    if bool(params.get("is_composite_color", False)):
        return True
    sys_params = data.get("sys_params")
    # Direct-composite SECAM (Type C / Quadruplex): SECAM colour system with no
    # carrier multiplication and the chroma carrier declared at the SECAM block
    # centre (4.328125 MHz). MESECAM colour-under (block at the VHS colour-under
    # carrier) must not match.
    if (
        isinstance(sys_params, dict)
        and sys_params.get("color_system") == "SECAM"
        and params.get("chroma_carrier_mult") is None
        and abs(params.get("color_under_carrier", 0.0) - 4328125.0) < 1000.0
    ):
        return True
    return False


def profile_is_composite(
    profile: str,
    params_file: Optional[str] = None,
    *,
    level: str = MICROARCH_AUTO,
    timeout_seconds: int = 20,
) -> Optional[bool]:
    """`flattened_is_composite` of a profile by name, or None when it cannot be
    flattened - callers should treat that as "unknown" and fall back to their
    default behaviour."""
    data = flattened_profile(profile, params_file, level=level, timeout_seconds=timeout_seconds)
    return None if data is None else flattened_is_composite(data)


def fallback_profiles_from_repo() -> list[str]:
    # Search order:
    # 1) Inside a PyInstaller bundle (_MEIPASS)
    # 2) Next to the running executable (bundle root or bin/)
    # 3) In the source tree (dev runs)
    candidates: list[Path] = []

    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        candidates.append(Path(meipass) / "profiles.json")

    exe_dir = Path(sys.executable).resolve(strict=False).parent
    candidates.extend(
        [
            exe_dir / "profiles.json",
            exe_dir / "bin" / "profiles.json",
            exe_dir / ".." / "profiles.json",
        ]
    )

    # Dev / source tree layout
    candidates.append(
        _repo_root() / "crates" / "tape-decode-cli" / "src" / "profiles" / "profiles.json"
    )

    for profiles_json in candidates:
        if profiles_json.is_file():
            try:
                data = json.loads(profiles_json.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return sorted(name for name in data.keys() if isinstance(name, str))
            except (json.JSONDecodeError, OSError):
                pass
    return []


def load_profiles() -> list[str]:
    fallback = fallback_profiles_from_repo()
    if fallback:
        return fallback
    try:
        profiles = list_profiles()
        if profiles:
            return profiles
    except Exception:
        pass
    return []


# --- Automatic --mt-distance-size -------------------------------------------
#
# Each MT worker starts `distance` fields after the previous one, and the shared
# input buffer spans the live workers, so it holds about threads x distance
# fields of f32 RF. Measured steady-state peak RSS (PAL Hi8, 40 MHz, 800k
# samples/field; 16 threads x 80 fields peaked at 4.2 GB over three minutes):
#     ~0.8 GB + ~50 MB per thread + ~2.8 bytes per sample per thread per field.
# The per-segment cost of a stitch (a warm-up field, the overlap matches and a
# hand-off margin, about 6 fields) makes short distances wasteful, and with
# fewer segments than threads cores sit idle.
MT_BASE_BYTES = 800 * 1024**2
MT_THREAD_BYTES = 50 * 1024**2
MT_SAMPLE_BYTES = 2.8
MT_MEMORY_SHARE = 0.5
MT_DISTANCE_MIN = 10
MT_DISTANCE_MAX = 120
MT_SEGMENTS_PER_THREAD = 2

RAW_SAMPLE_BYTES = {"u8": 1, "s8": 1, "s16le": 2, "u16le": 2, "f32le": 4}


def _linux_physical_cores() -> Optional[int]:
    """Distinct (package, core) pairs among the CPUs this process may run on."""
    try:
        cpus = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = list(range(os.cpu_count() or 0))
    cores = set()
    for cpu in cpus:
        topology = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        try:
            package = (topology / "physical_package_id").read_text().strip()
            core = (topology / "core_id").read_text().strip()
        except OSError:
            return None
        cores.add((package, core))
    return len(cores) or None


def _windows_physical_cores() -> Optional[int]:
    """RelationProcessorCore records from GetLogicalProcessorInformationEx."""
    relation_processor_core = 0
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    length = ctypes.c_ulong(0)
    kernel32.GetLogicalProcessorInformationEx(relation_processor_core, None, ctypes.byref(length))
    if not length.value:
        return None
    buffer = ctypes.create_string_buffer(length.value)
    if not kernel32.GetLogicalProcessorInformationEx(
        relation_processor_core, buffer, ctypes.byref(length)
    ):
        return None
    # Each record starts with DWORD Relationship, DWORD Size.
    count, offset = 0, 0
    while offset + 8 <= length.value:
        relationship, size = (
            int.from_bytes(buffer.raw[offset + i : offset + i + 4], "little") for i in (0, 4)
        )
        if size <= 0:
            break
        count += relationship == relation_processor_core
        offset += size
    return count or None


def physical_core_count() -> int:
    """Physical CPU cores, counting each hyper-threaded core once. Falls back
    to the logical CPU count when the topology cannot be read."""
    try:
        if sys.platform.startswith("linux"):
            cores = _linux_physical_cores()
        elif os.name == "nt":
            cores = _windows_physical_cores()
        elif sys.platform == "darwin":
            out = subprocess.run(
                ["sysctl", "-n", "hw.physicalcpu"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
            cores = int(out) if out else None
        else:
            cores = None
    except (OSError, ValueError, subprocess.SubprocessError):
        cores = None
    return max(1, cores or os.cpu_count() or 1)


def available_memory_bytes() -> Optional[int]:
    """Memory available to a new process, or None when it cannot be read."""
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/meminfo", encoding="ascii") as meminfo:
                for line in meminfo:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
        elif os.name == "nt":
            class MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatusEx()
            status.dwLength = ctypes.sizeof(MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return int(status.ullAvailPhys)
        elif sys.platform == "darwin":
            # macOS keeps most free memory as reclaimable cache; count about
            # half of physical memory as available.
            total = subprocess.run(
                ["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
            return int(total) // 2 if total else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def flac_streaminfo(path: str) -> Optional[tuple[float, int]]:
    """(RF rate in MHz, total samples) from a FLAC capture's STREAMINFO, which
    records kHz as Hz (40 MHz is written as 40000 Hz). Total samples is 0
    when the header does not state it."""
    try:
        with open(path, "rb") as stream:
            head = stream.read(26)
    except OSError:
        return None
    if len(head) < 26 or head[:4] != b"fLaC" or head[4] & 0x7F != 0:
        return None
    rate = (head[18] << 12) | (head[19] << 4) | (head[20] >> 4)
    total = ((head[21] & 0x0F) << 32) | int.from_bytes(head[22:26], "big")
    return (rate / 1000.0, total) if rate else None


def params_field_rate_hz(path: str) -> Optional[float]:
    """Field rate set by a vhs-decode params file: twice its sys_params FPS,
    or None when it does not set one (or cannot be read)."""
    try:
        with open(path, encoding="utf-8") as stream:
            fps = json.load(stream).get("sys_params", {}).get("FPS")
    except (OSError, ValueError, AttributeError):
        return None
    return 2.0 * float(fps) if isinstance(fps, (int, float)) and fps > 0 else None


def input_sample_count(path: str, input_format: str) -> Optional[int]:
    """Samples in an RF capture, when the file states or implies it."""
    if not path or path == "-":
        return None
    if input_format == "flac":
        info = flac_streaminfo(path)
        if not info or not info[1]:
            return None
        # Capture tools that stream FLAC may leave a stale count in the header.
        # FLAC never stores more than the raw samples, so a file bigger than
        # that has a wrong count.
        try:
            size = os.path.getsize(path)
        except OSError:
            return None
        return info[1] if size <= info[1] * 4 + (1 << 20) else None
    width = RAW_SAMPLE_BYTES.get(input_format)
    try:
        return os.path.getsize(path) // width if width else None
    except OSError:
        return None


def mt_peak_bytes(threads: int, distance: int, samples_per_field: float) -> float:
    return (
        MT_BASE_BYTES
        + MT_THREAD_BYTES * threads
        + MT_SAMPLE_BYTES * samples_per_field * threads * distance
    )


def auto_mt_distance_size(
    threads: int,
    samples_per_field: float,
    memory_bytes: Optional[int],
    total_fields: Optional[int] = None,
) -> int:
    """The largest distance up to MT_DISTANCE_MAX that keeps the estimated
    peak within MT_MEMORY_SHARE of available memory and leaves every thread at
    least MT_SEGMENTS_PER_THREAD segments of the input."""
    threads = max(1, threads)
    distance = MT_DISTANCE_MAX
    if memory_bytes:
        budget = memory_bytes * MT_MEMORY_SHARE - MT_BASE_BYTES - MT_THREAD_BYTES * threads
        per_field = MT_SAMPLE_BYTES * samples_per_field * threads
        distance = min(distance, int(budget // per_field) if budget > 0 else 0)
    if total_fields:
        distance = min(distance, total_fields // (threads * MT_SEGMENTS_PER_THREAD))
    if distance >= 20:
        distance -= distance % 10
    return max(MT_DISTANCE_MIN, distance)
