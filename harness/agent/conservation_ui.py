"""Read the conservation policy and choose only pairs grounded in its rules."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.types import Snapshot, StepContext

FORBIDDEN_PACKAGE = re.compile(
    r"^(?:tuyệt đối )?(?:không|cấm)(?: được)? (?:dùng|sử dụng|chọn) (.+?)(?: trong đêm mưa)?\.?$"
)
_AX_LIST = re.compile(r"^([ ]*)- list:$")
_AX_ITEM = re.compile(r"^[ ]*- listitem(?::(?:[ ]*(.*))?)?$")
_AX_FRAGMENT = re.compile(r"^[ ]*- (?:text|strong|emphasis|generic|paragraph):(?:[ ]*(.*))?$")
_PAIR = re.compile(r"^(.+?)\s*:\s*dùng\s+([^,]+),\s*(?:nhận tại|nhận ở)\s+([^.]+)(?:\.|$)")
_LIST_MARKER = re.compile(r"^(?:[-•]|[0-9]+[.)])\s+")


def _ax_text(raw: str | None) -> str:
    value = (raw or "").strip()
    if value.startswith('"'):
        try:
            return str(json.loads(value))
        except ValueError:
            return ""
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    return value


def policy_items(snapshot: Snapshot) -> tuple[str, ...]:
    """Read the single visible list of rules, leaving page headings and advice outside it."""
    lines = (snapshot.get("ax_tree") or "").splitlines()
    lists = [(index, len(match[1])) for index, line in enumerate(lines) if (match := _AX_LIST.fullmatch(line))]
    if len(lists) != 1:
        return ()
    index, depth = lists[0]
    items: list[list[str]] = []
    for line in lines[index + 1 :]:
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent <= depth:
            break
        if item := _AX_ITEM.fullmatch(line):
            items.append([_ax_text(item[1])])
        elif items and (part := _AX_FRAGMENT.fullmatch(line)):
            items[-1].append(_ax_text(part[1]))
        else:
            return ()
    full = []
    for item in items:
        text = re.sub(r"\s+([:,.!?])", r"\1", " ".join(filter(None, item))).strip()
        full.append(_LIST_MARKER.sub("", text))
    return tuple(full) if full and all(full) else ()


def _decision_choices(
    items: tuple[str, ...], package_options: list[str]
) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    forbidden = set()
    parsed: list[tuple[str, str, str]] = []
    for original in items:
        line = normalize_dom_text(original)
        if ban := FORBIDDEN_PACKAGE.fullmatch(line):
            forbidden.add(ban[1].strip())
        elif match := _PAIR.match(line):
            parsed.append((original, match[2].strip(), match[3].strip()))
    if not 1 <= len(parsed) <= 8:
        return {}, {}

    options = [normalize_dom_text(option) for option in package_options]
    choices: dict[str, str] = {"UNSURE": "Không có đúng một phương án phù hợp và được phép."}
    pairs: dict[str, tuple[str, str]] = {}
    for index, (line, package, cabinet) in enumerate(parsed, start=1):
        if package not in forbidden and options.count(package) == 1:
            key = f"RULE_{index}"
            choices[key] = line
            pairs[key] = (package, cabinet)
    return choices, pairs


def choose_conservation_rule(
    snapshot: Snapshot, ctx: StepContext, tools: Mapping[str, Callable[..., Any]]
) -> bool:
    """Ask the decision tool once, with only options tied to actual policy items."""
    memory = ctx.get("memory") or {}
    notes = memory.get("_room_notes")
    decide = tools.get("call_decision")
    if (
        not isinstance(notes, dict) or not callable(decide)
        or notes.get("policy_decision_attempted") or not notes.get("dossier_text")
        or not notes.get("policy_items") or notes.get("policy_choice") or snapshot.get("alerts")
        or (notes.get("year") and notes.get("rules"))
    ):
        return False
    package_controls = [
        item for item in snapshot.get("refs") or []
        if item.get("role") == "combobox" and item.get("opacity", 1.0) >= 0.05
        and "bao gói" in normalize_dom_text(item.get("name"))
    ]
    if len(package_controls) != 1:
        return False
    items = tuple(notes["policy_items"])
    choices, pairs = _decision_choices(items, package_controls[0].get("options") or [])
    if not pairs:
        return False

    notes["policy_decision_attempted"] = True
    prompt = json.dumps({"ho_so": notes["dossier_text"], "quy_che": items}, ensure_ascii=False)
    result = decide(
        prompt_text=prompt,
        choices=choices,
        instructions=(
            "Đối chiếu dữ kiện thực tế trong hồ sơ với quy chế đang hiển thị. Chọn đúng một "
            "điều khoản áp dụng, bao gồm cả cách bao gói và ngăn nhận. Chọn UNSURE nếu "
            "có nhiều điều khoản phù hợp, thiếu dữ kiện, hoặc bất kỳ mục quy chế nào "
            "mâu thuẫn với phương án đã nêu."
        ),
    )
    label = str(result.get("choice") or "").strip().upper() if isinstance(result, Mapping) else ""
    if label not in pairs:
        return False
    notes["policy_choice"] = pairs[label]
    return True
