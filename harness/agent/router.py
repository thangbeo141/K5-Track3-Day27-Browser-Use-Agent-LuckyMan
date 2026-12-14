"""Route by visible semantics, with a separate measured shelf vision tool."""
from __future__ import annotations

import re

from harness.agent.shelf_ui import shelf_slot
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    refs = [r for r in snapshot.get("refs", []) if r.get("opacity", 1.0) >= 0.05]
    # A door can name the next room. Identify the current room from its own controls.
    controls = [
        r for r in refs
        if not re.match(r"^(?:cửa|cổng|lối (?:ra|sang|vào))\b", str(r.get("name", "")).strip(), re.I)
    ]
    labels = "\n".join(str(r.get("name", "")) + " " + str(r.get("region", "")) for r in controls).lower()
    text = labels + "\n" + str(snapshot.get("text", "")).lower()
    images = [r for r in refs if r.get("role") == "img"]
    shelf = len(images) >= 4 and (
        any(re.search(r"(?:vị trí|ấn bản|kệ|giá trưng bày)", str(r.get("name", "")) + str(r.get("region", "")), re.I) for r in images)
        or all(len(str(r.get("name", ""))) < 40 for r in images)
    )
    slots = [shelf_slot(r.get("name", "")) for r in images]
    numbered_shelf = shelf and sorted(slot for slot in slots if slot) == list("123456")
    otp = any(r.get("autocomplete") == "one-time-code" for r in refs)
    if otp or re.search(r"(?:máy|trạm) thu ngân|sổ giao dịch|khay ví|thẻ ví", labels):
        context = "thu_ngan"
    elif shelf or re.search(r"tờ dặn|lời dặn|ngăn thẻ|hộc thẻ|khóa đồng|khoá đồng|bánh số|kệ ấn bản", labels):
        context = "muc_luc"
    elif re.search(r"khí áp|bao gói|quy chế|hồ sơ|ngăn tủ", labels):
        context = "khi_ap"
    elif re.search(r"nhận cọc|thanh toán|ký quỹ", labels):
        context = "thu_ngan"
    elif re.search(r"kiểm thẻ|mật khẩu|mã hội viên|mã phiếu|tiền sảnh", text):
        context = "tien_sanh"
    else:
        context = None
    failures = int(ctx.get("consecutive_failures") or 0)
    difficult = bool(snapshot.get("alerts")) or any(r.get("aria_invalid") for r in refs)
    model, effort = cheapest_chat_model(), "low"
    reason = "Simple visible UI; use the lowest cost chat model"
    if context in ("thu_ngan", "khi_ap") or difficult or (shelf and not numbered_shelf):
        model, effort = "gemini-3.5-flash-lite", "medium"
        reason = "Payment, conservation rules or form error requires conditional reasoning"
    if failures >= 2 or ctx.get("weak_requested_upgrade"):
        model, effort = "gemini-3.8-flash", "medium"
        reason = "Escalate after repeated failure or explicit upgrade request"
    if failures >= 4:
        model, effort = "gemini-4-hydrogen", "high"
    return {
        "model": model, "reasoning_effort": effort,
        "max_output_tokens": 1600, "temperature": 0.0,
        "send_image": shelf, "use_visual_decision": numbered_shelf,
        "context_id": context,
        "subgoal": "Hand off owner authentication" if otp else (context or "Inspect current UI"),
        "reason": reason + ("; numbered shelf uses the image decision tool" if numbered_shelf else ""),
    }
