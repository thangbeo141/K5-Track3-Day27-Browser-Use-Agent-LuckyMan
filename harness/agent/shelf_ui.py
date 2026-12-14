"""Evidence shared by the shelf planner, model router and working memory."""
from __future__ import annotations

import re

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.types import RefItem, Snapshot

_SLOT = re.compile(r"\bvị trí ([1-6])$", re.IGNORECASE)
_WHEELS = re.compile(
    r'^\s*-\s+status "Bánh số ([1-3])":[ \t]*(?:\n[ \t]*-\s+text:\s*)?"?([0-9])"?[ \t]*$',
    re.IGNORECASE | re.MULTILINE,
)
_REQUEST = re.compile(
    r"(?:lấy giúp|nhờ bạn|rút giúp|tìm giúp)[^\n:]*:\s*\n?([^\n]+)", re.IGNORECASE,
)


def shelf_slot(name: str) -> str:
    match = _SLOT.search(name)
    return match[1] if match else ""


def wheel_positions(snapshot: Snapshot) -> dict[str, str]:
    return dict(_WHEELS.findall(snapshot.get("ax_tree") or ""))


def read_slip(snapshot: Snapshot, close: RefItem) -> str:
    """Read the actual note under an open close-up, including alternate headings."""
    title = normalize_dom_text(close.get("name", "").partition(":")[2])
    lines = (snapshot.get("text") or "").splitlines()
    headings = [index for index, line in enumerate(lines) if title and normalize_dom_text(line) == title]
    if not headings:
        return ""
    panel: list[str] = []
    for line in lines[headings[-1] + 1 :]:
        stripped = line.strip()
        if stripped.startswith(("—", "–")):
            break
        if stripped and not re.fullmatch(r"(?:[×✕]\s*)?cất lại", normalize_dom_text(stripped)):
            panel.append(stripped)
    text = "\n".join(panel)
    match = _REQUEST.search(text)
    if match:
        return match[1].strip()
    if len(panel) > 1 and panel[0].endswith(":"):
        text = "\n".join(panel[1:])
    return text[:1500] if len(text) >= 16 else ""
