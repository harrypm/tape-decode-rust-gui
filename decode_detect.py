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
    "NTSC443": "NTSC",
}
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
    "TYPEB": "TYPEB",
    "TYPEC": "TYPEC",
}
# Variant suffixes; SP is the base profile for every format but U-matic, where
# PAL_UMATIC_SP is its own profile (that lookup is tried first, see below).
_VARIANT_ALIASES = {"SLP": "EP"}
_VARIANTS = ("SP", "LP", "EP", "VP", "ET", "HI", "HIFI")

# Input formats by file extension.
_EXTENSION_FORMATS = {
    ".flac": "flac",
    ".ldf": "flac",
    ".u8": "u8",
    ".s8": "s8",
    ".s16": "s16le",
    ".s16le": "s16le",
    ".u16": "u16le",
    ".u16le": "u16le",
    ".f32": "f32le",
    ".f32le": "f32le",
}

_RATE_RE = re.compile(r"(?<![0-9.])(\d+(?:[.p]\d+)?)\s*(MSPS|MHZ)(?![A-Z])")


@dataclass(frozen=True)
class Detection:
    profile: Optional[str] = None
    input_format: Optional[str] = None
    frequency_mhz: Optional[str] = None


def _tokens(stem: str) -> list[str]:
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


def _split_profile(name: str, systems: set[str], formats: set[str]) -> tuple[str, str, str]:
    system, _, rest = name.partition("_")
    for fmt in sorted(formats, key=len, reverse=True):
        if rest == fmt:
            return system, fmt, ""
        if rest.startswith(fmt + "_"):
            return system, fmt, rest[len(fmt) + 1 :]
    return system, rest, ""


def detect_profile(stem: str, profiles: Sequence[str], current: str = "") -> Optional[str]:
    """Return the profile the file name points to, or None when it names no
    system, format or speed, or the combination is not a known profile."""
    profiles = [p for p in profiles if p]
    known = set(profiles)
    systems = {p.partition("_")[0] for p in profiles}
    formats: set[str] = set()
    for p in profiles:
        rest = p.partition("_")[2]
        parts = rest.split("_")
        formats.add(parts[0])
        # Multi-part formats such as BETAMAX_HIFI stay whole only when the
        # remainder is not a speed variant.
        if len(parts) > 1 and parts[-1] not in _VARIANTS:
            formats.add(rest)

    tokens = _tokens(stem)
    system = fmt = None
    variants: list[str] = []
    for tok in tokens:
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

    cur_sys, cur_fmt, _ = _split_profile(current, systems, formats) if current in known else ("", "", "")
    system = system or cur_sys
    fmt = fmt or cur_fmt
    if not system or not fmt:
        return None

    for var in variants:
        candidate = f"{system}_{fmt}_{var}"
        if candidate in known:
            return candidate
    base = f"{system}_{fmt}"
    return base if base in known else None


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
        frequency = match.group(1).replace("p", ".").replace("P", ".")
    return Detection(
        profile=detect_profile(stem, profiles, current_profile),
        input_format=input_format,
        frequency_mhz=frequency,
    )
