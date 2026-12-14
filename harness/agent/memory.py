"""Chưng cất dữ kiện công khai và theo dõi thời hạn của biểu mẫu."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot

STAMP = r"\bLC-\d{2}\b"
BOOK_STAMP = re.compile(
    rf"(?:tem lưu chiểu|gáy sách in mã tem|mã lưu chiểu)[^\n:]{{0,80}}:?\s*({STAMP})",
    re.IGNORECASE,
)
SHELF_STAMP = re.compile(rf"\bvị trí\s+[1-6]\s*:?\s*({STAMP})", re.IGNORECASE)
CONFIRMED_STAMP = re.compile(
    rf"(?:ấn bản đang cầm|xác nhận ấn bản|tem đã xác nhận)\s*:?\s*({STAMP})",
    re.IGNORECASE,
)
LOCK_OPEN = re.compile(r"(?:khóa|khoá) đồng[^\n]{0,50}\bđã (?:được )?mở\b", re.IGNORECASE)
LOCK_CLOSED = re.compile(r"(?:khóa|khoá) đồng[^\n]{0,50}\b(?:đang (?:khóa|khoá)|chưa mở)\b", re.IGNORECASE)
LOCK_BUTTON = re.compile(r"\bmở (?:chốt )?(?:khóa|khoá) đồng\b", re.IGNORECASE)
WHEEL_OUTPUT = re.compile(
    r'^\s*-\s+status "Bánh số ([123])":[ \t]*(?:\n[ \t]*-\s+text:\s*)?"?([0-9])"?[ \t]*$',
    re.IGNORECASE | re.MULTILINE,
)
DRAWER_DIGIT = re.compile(r"\bngăn kệ số\s*:?\s*([0-9])\b", re.IGNORECASE)
RECEIVER = re.compile(
    r"tài khoản (?:nhận cọc|thụ hưởng|ký quỹ)[^:\n]{0,60}:?\s*(TK-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b",
    re.IGNORECASE,
)
DEPOSIT = re.compile(
    r"(?:mức cọc quy định|số tiền cọc)\s*:?\s*(\d+(?:[., \u00a0\u202f]\d{3})*)(?!\d|[.,]\d)[ \t]*(?:đ(?:ồng)?|₫|VND)?",
    re.IGNORECASE,
)
FORM_REFILLED = re.compile(r"\bđã điền lại đầy đủ biểu mẫu\b", re.IGNORECASE)


def _page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, bool]:
    progress = memory.get("progress_log")
    sources = (
        memory.get("page_events"),
        progress.get("page_events") if isinstance(progress, Mapping) else None,
        ctx.get("page_events"),
    )
    return {
        name: any(source.get(name) for source in sources if isinstance(source, Mapping))
        for name in ("room_changed", "alert_appeared", "form_rebuilt")
    }


def _remember(
    facts: dict[str, Any],
    key: str,
    value: str,
    step: int,
    exact_text: str,
    channel: str = "dom_text",
) -> None:
    facts[key] = {
        "key": key,
        "value": value,
        "durability": "durable",
        "status": "verified_active",
        "evidence": {"channel": channel, "exact_text": exact_text, "step": step},
    }


def _observe_stamps(
    snapshot: Snapshot,
    memory: dict[str, Any],
    facts: dict[str, Any],
    hypotheses: list[Any],
    events: Mapping[str, bool],
    step: int,
    text: str,
) -> None:
    statuses = "\n".join(snapshot.get("statuses") or [])
    previous_lock = memory.pop("_observed_lock", None)
    confirmed = None
    evidence = ""
    channel = "dom_text"

    if not LOCK_CLOSED.search(f"{text}\n{statuses}"):
        if LOCK_OPEN.search(f"{text}\n{statuses}"):
            for source, source_channel in ((text, "dom_text"), (statuses, "dom_status")):
                match = CONFIRMED_STAMP.search(source)
                if match:
                    confirmed, evidence, channel = match[1].upper(), match[0], source_channel
                    break

        if not confirmed and events["room_changed"] and previous_lock:
            # A successful click confirms the observed wheel setting only once the room advances.
            log = memory["tried_actions_log"]
            last_action = log[-1] if log else {}
            if (
                last_action.get("ok")
                and last_action.get("action_type") == "click_ref"
                and last_action.get("step") == previous_lock["step"]
                and last_action.get("fingerprint") == previous_lock["fingerprint"]
            ):
                confirmed = previous_lock["stamp"]
                evidence = previous_lock["evidence"]
                channel = "lock_transition"

    if confirmed:
        _remember(facts, "selected_stamp", confirmed, step, evidence, channel)
        if "selected_stamp" in memory:
            memory["selected_stamp"] = confirmed
        hypotheses[:] = [
            entry for entry in hypotheses
            if not isinstance(entry, Mapping) or entry.get("key") != "selected_stamp"
        ]
        return

    matches = [*BOOK_STAMP.finditer(text), *SHELF_STAMP.finditer(text)]
    for match in matches:
        stamp = match[1].upper()
        if any(
            isinstance(entry, Mapping) and entry.get("key") == "selected_stamp" and entry.get("value") == stamp
            for entry in hypotheses
        ):
            continue
        hypotheses.append({
            "key": "selected_stamp",
            "value": stamp,
            "status": "unverified",
            "evidence": {"channel": "dom_text", "exact_text": match[0], "step": step},
        })

    unlock_buttons = [
        ref for ref in snapshot.get("refs") or []
        if ref.get("role") == "button" and LOCK_BUTTON.fullmatch(ref.get("name", ""))
    ]
    if len(unlock_buttons) != 1:
        return

    wheels = dict(WHEEL_OUTPUT.findall(snapshot.get("ax_tree") or ""))
    if not {"1", "2", "3"} <= wheels.keys():
        return
    stamp = f"LC-{wheels['2']}{wheels['3']}"
    for entry in hypotheses:
        if isinstance(entry, Mapping) and entry.get("key") == "selected_stamp" and entry.get("value") == stamp:
            memory["_observed_lock"] = {
                "stamp": stamp,
                "fingerprint": unlock_buttons[0]["fingerprint"],
                "step": step,
                "evidence": (entry.get("evidence") or {}).get("exact_text") or stamp,
            }
            return


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Giữ dữ kiện có bằng chứng và hạ trạng thái biểu mẫu khi thông tin hết hiệu lực."""
    ensure_memory_structure(memory)
    context = ctx or {}
    events = _page_events(memory, context)
    if events["room_changed"]:
        memory.pop("_form_dirty", None)
        memory.pop("_room_notes", None)
        memory.pop("_chat_progress", None)
    step = int(context.get("step_index") or 0)
    text = snapshot.get("text") or ""
    facts = memory["verified_facts"]
    if isinstance(facts, list):
        facts = {
            str(entry.get("key") or index) if isinstance(entry, Mapping) else str(index): entry
            for index, entry in enumerate(facts)
        }
        memory["verified_facts"] = facts
    hypotheses = memory["unverified_hypotheses"]
    if isinstance(hypotheses, dict):
        hypotheses = [
            {**entry, "key": entry.get("key") or key} if isinstance(entry, Mapping)
            else {"key": key, "value": entry, "status": "unverified"}
            for key, entry in hypotheses.items()
        ]
        memory["unverified_hypotheses"] = hypotheses

    receiver = RECEIVER.search(text)
    deposit = DEPOSIT.search(text)
    if receiver and deposit:
        # inner_text can concatenate the adjacent Copy button to the account.
        receiver_value = re.sub(r"Copy$", "", receiver[1])
        _remember(facts, "wallet_receiver", receiver_value, step, receiver[0])
        _remember(facts, "deposit_amount", re.sub(r"\D", "", deposit[1]), step, deposit[0])

    drawer = DRAWER_DIGIT.search(text)
    if drawer:
        _remember(facts, "drawer_digit", drawer[1], step, drawer[0])

    _observe_stamps(snapshot, memory, facts, hypotheses, events, step, text)

    invalid = any(ref.get("aria_invalid") for ref in snapshot.get("refs") or [])
    stale_form = not events["room_changed"] and (events["form_rebuilt"] or events["alert_appeared"])
    if stale_form or invalid or snapshot.get("alerts"):
        for entry in facts.values():
            if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                entry["status"] = "needs_reverify"
        memory["_form_dirty"] = True
    elif any(FORM_REFILLED.search(status) for status in snapshot.get("statuses") or []):
        memory.pop("_form_dirty", None)

    return memory
