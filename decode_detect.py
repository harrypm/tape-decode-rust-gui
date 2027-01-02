"""Guess decode settings from an RF capture's file name (no Qt).

Captures are commonly named after what they hold, e.g.
`VHS_NTSC_LP_Tape_02.flac`, `PAL_Hi8_2025-05-08.flac` or
`Video_RF_VHS_SP_NTSC_20msps_12_bit.u8`. The tokens of the name are matched
against the embedded profile names (`<SYSTEM>_<FORMAT>[_<VARIANT>]`); parts
the name does not state are kept from the currently selected profile.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

# Spellings found in file names -> the profile-name part they stand for.
_SYSTEM_ALIASES = {
    "PALM": "MPAL",
    "MPAL": "MPAL",
    "PALN": "NLINHA",
    "NTSCJ": "NTSC",
    "NTSC443": "NTSC443",
    "PAL60": "PAL60",
}
# NTSC 4.43 and PAL60 are what a multi-standard VCR plays an NTSC tape as, and
# have CVBS profiles alone: with a tape format they name the tape's NTSC
# recording.
_PLAYBACK_SYSTEMS = {"NTSC443": "NTSC", "PAL60": "NTSC"}
_FORMAT_ALIASES = {
    "SVHS": "SVHS",
    "SUPERVHS": "SVHS",
    "BETA": "BETAMAX",
    "SUPERBETA": "SUPERBETA",
    "SBETA": "SUPERBETA",
    "HI8": "HI8",
    "VIDEO8": "VIDEO8",
    "V8": "VIDEO8",
    "8MM": "VIDEO8",
    "UMATIC": "UMATIC",
    "QUAD": "QUADRUPLEX",
    "V2000": "VIDEO2000",
    "VIDEO2000": "VIDEO2000",
    "TYPEB": "TYPEB",
    "TYPEC": "TYPEC",
    "COMPOSITE": "CVBS",
}
# Variant suffixes; SP is the base profile for every format but U-matic, where
# PAL_UMATIC_SP is its own profile (that lookup is tried first, see below).
_VARIANT_ALIASES = {"SLP": "EP"}
_VARIANTS = ("SP", "LP", "EP", "VP", "ET", "HI", "HIFI", "240P", "288P")

# Input formats by file extension.
_EXTENSION_FORMATS = {
    ".flac": "flac",
    ".ldf": "flac",
    ".u8": "u8",
    ".r8": "u8",
    ".s8": "s8",
    ".s16": "s16le",
    ".s16le": "s16le",
    ".u16": "u16le",
    ".u16le": "u16le",
    ".r16": "u16le",
    ".f32": "f32le",
    ".f32le": "f32le",
}

_RATE_RE = re.compile(r"(?<![0-9.])(\d+(?:[.P]\d+)?)\s*(MSPS|MHZ)(?![A-Z])")


@dataclass(frozen=True)
class Detection:
    profile: Optional[str] = None
    input_format: Optional[str] = None
    frequency_mhz: Optional[str] = None


def _tokens(stem: str) -> list[str]:
    # β stands for Beta in names such as βmax, βcam, Super β or Betamax (β).
    stem = stem.replace("β", "BETA").replace("Β", "BETA")
    # NTSC 4.43 is written with its carrier's decimal point: NTSC_4.43, NTSC-4.43.
    stem = re.sub(r"(?i)(?<![A-Z0-9])(NTSC)[\s_.-]*4[.,_]?43(?![A-Z0-9])", r"\g<1>443", stem)
    raw = [t for t in re.split(r"[^A-Z0-9]+", stem.upper()) if t]
    # Join split spellings: S-VHS, U-Matic, Hi-8, Video 8, Type C, Super Beta.
    joined: list[str] = []
    i = 0
    while i < len(raw):
        if i + 1 < len(raw):
            pair = raw[i] + raw[i + 1]
            if pair in _FORMAT_ALIASES or pair in _SYSTEM_ALIASES:
                joined.append(pair)
                i += 2
                continue
        joined.append(raw[i])
        i += 1
    return joined


def split_profile_name(name: str) -> tuple[str, str, str]:
    """Split `<SYSTEM>_<FORMAT>[_<SPEED>]` into its parts; the speed is "" for
    a format's base profile (SP on most formats)."""
    system, _, rest = name.strip().partition("_")
    head, _, last = rest.rpartition("_")
    if head and last in _VARIANTS:
        return system, head, last
    return system, rest, ""


def join_profile_name(system: str, fmt: str, speed: str) -> str:
    return "_".join(part for part in (system, fmt, speed) if part)


def detect_profile(stem: str, profiles: Sequence[str], current: str = "") -> Optional[str]:
    """Return the profile the file name points to, or None when it names no
    system, format or speed, or the combination is not a known profile."""
    known = {p for p in profiles if p}
    parts = [split_profile_name(p) for p in known]
    systems = {system for system, _, _ in parts}
    formats = {fmt for _, fmt, _ in parts}

    system = fmt = None
    variants: list[str] = []
    for tok in _tokens(stem):
        sys_tok = _SYSTEM_ALIASES.get(tok, tok)
        fmt_tok = _FORMAT_ALIASES.get(tok, tok)
        if system is None and sys_tok in systems and not sys_tok.isdigit():
            system = sys_tok
        elif fmt is None and fmt_tok in formats:
            fmt = fmt_tok
        else:
            var = _VARIANT_ALIASES.get(tok, tok)
            if var in _VARIANTS and var not in variants:
                variants.append(var)
    if system is None and fmt is None and not variants:
        return None

    cur_sys, cur_fmt, _ = split_profile_name(current) if current in known else ("", "", "")
    fmt = fmt or cur_fmt
    if system in _PLAYBACK_SYSTEMS and fmt and (system, fmt) not in {(s, f) for s, f, _ in parts}:
        system = _PLAYBACK_SYSTEMS[system]
    system = system or cur_sys
    if not system or not fmt:
        return None

    for var in variants:
        candidate = join_profile_name(system, fmt, var)
        if candidate in known:
            return candidate
    base = join_profile_name(system, fmt, "")
    return base if base in known else None


# Display labels and ordering for the System / Format / Speed selectors. Parts
# not listed show their profile-name spelling and sort after the listed ones.
SYSTEM_LABELS = {
    "PAL": "PAL",
    "NTSC": "NTSC",
    "SECAM": "SECAM",
    "MESECAM": "MESECAM",
    "MPAL": "PAL-M",
    "PAL60": "PAL60",
    "NTSC443": "NTSC 4.43",
    "NLINHA": "N-Linha",
    "405": "405-line",
    "819": "819-line",
}
# Full format names, fixed by project rule (CLAUDE.md): do not shorten,
# abbreviate or restyle them. decode_selftest checks them.
FORMAT_LABELS = {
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
SPEED_LABELS = {
    "": "SP",
    "HI": "High band",
    "SP": "SP",
    "LP": "LP",
    "EP": "EP / SLP",
    "VP": "VP",
    "ET": "ET",
    "HIFI": "HiFi",
    "240P": "240p",
    "288P": "288p",
}
# A format whose base profile is not its SP speed names the base explicitly.
BASE_SPEED_LABELS = {"UMATIC": "Low band", "CVBS": "Baseband"}
# The same variant on the other line system: progressive video runs 240
# lines on 525-line timing and 288 on 625-line timing.
EQUIVALENT_SPEEDS = {"240P": "288P", "288P": "240P"}


# Systems on 525-line, 59.94 Hz timing; every other system runs 50 fields/s.
SYSTEMS_525 = {"NTSC", "MPAL", "NLINHA", "PAL60", "NTSC443"}


def field_rate_hz(system: str) -> float:
    return 60000 / 1001 if system in SYSTEMS_525 else 50.0


def ordered(parts: Sequence[str], labels: dict[str, str]) -> list[str]:
    rank = {key: i for i, key in enumerate(labels)}
    return sorted(set(parts), key=lambda p: (rank.get(p, len(rank)), p))


def speed_label(fmt: str, speed: str) -> str:
    if speed == "" and fmt in BASE_SPEED_LABELS:
        return BASE_SPEED_LABELS[fmt]
    return SPEED_LABELS.get(speed, speed)


def detect(path: str, profiles: Sequence[str], current_profile: str = "") -> Detection:
    p = Path(path.strip())
    if not p.name:
        return Detection()
    stem = p.name
    suffix = p.suffix.lower()
    input_format = _EXTENSION_FORMATS.get(suffix)
    if input_format:
        stem = p.stem
    frequency = None
    match = _RATE_RE.search(stem.upper())
    if match:
        frequency = match.group(1).replace("P", ".")
    return Detection(
        profile=detect_profile(stem, profiles, current_profile),
        input_format=input_format,
        frequency_mhz=frequency,
    )
