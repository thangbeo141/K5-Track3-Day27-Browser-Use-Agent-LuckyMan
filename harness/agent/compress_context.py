"""Lossless compaction of JSON blocks; preserve evidence and current refs."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext


def compress_context(snapshot: Snapshot, route: Mapping[str, Any], ctx: StepContext, default_prompt: str) -> str:
    def compact(match: re.Match) -> str:
        try:
            value = json.loads(match[2])
        except (ValueError, TypeError):
            return match[0]
        return match[1] + json.dumps(value, ensure_ascii=False, separators=(",", ":")) + match[3]

    # Keep all memory, delegation, alerts, history, notes and refs. Only remove JSON whitespace.
    prompt = re.sub(
        r"(<(delegation|route_and_tools)>\s*)(.*?)(\s*</\2>)",
        lambda m: m[1] + _json_compact(m[3]) + m[4],
        default_prompt, flags=re.S,
    )
    prompt = re.sub(r"(interactive_refs:\s*)(\[.*\])(\s*</current_snapshot>)", compact, prompt, flags=re.S)
    return prompt


def _json_compact(value: str) -> str:
    try:
        return json.dumps(json.loads(value), ensure_ascii=False, separators=(",", ":"))
    except (ValueError, TypeError):
        return value
