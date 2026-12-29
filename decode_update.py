"""Update check against the project's GitHub releases (stdlib only)."""
from __future__ import annotations

import re
from typing import Optional

from decode_version import VERSION

REPO = "harrypm/tape-decode-rust-gui"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"


def _parse(tag: str) -> Optional[tuple[int, ...]]:
    match = re.match(r"^v?(\d+(?:\.\d+)*)", tag.strip())
    return tuple(int(p) for p in match.group(1).split(".")) if match else None


def is_newer(latest: str, current: str) -> bool:
    """True when `latest` is a higher release than `current`. Development
    builds (not starting with a version number) never report an update."""
    a, b = _parse(latest), _parse(current)
    if a is None or b is None:
        return False
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def check_for_update(timeout: float = 8.0) -> tuple[str, str]:
    """Return (latest_tag, release_url). Raises OSError/ValueError on failure."""
    # Imported here: the network modules take a tenth of the launcher's
    # opening time, and no check runs before the window is up.
    import json
    import urllib.request

    request = urllib.request.Request(
        LATEST_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "decode-rust-gui"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    return str(data["tag_name"]), str(data.get("html_url") or RELEASES_PAGE)


def update_available(timeout: float = 8.0) -> Optional[tuple[str, str]]:
    latest, url = check_for_update(timeout)
    return (latest, url) if is_newer(latest, VERSION) else None
