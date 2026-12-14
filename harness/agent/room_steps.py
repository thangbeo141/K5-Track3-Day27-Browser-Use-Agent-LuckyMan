"""Plan known room actions from visible controls, current evidence and runtime outcomes."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence

from harness.agent.checkout_ui import payment_button
from harness.agent.conservation_ui import FORBIDDEN_PACKAGE, policy_items
from harness.agent.shelf_ui import read_slip, shelf_slot, wheel_positions
from harness.runtime.memory_schema import normalize_dom_text, values_match
from harness.runtime.types import RefItem, Snapshot, StepContext

SLIP = r"tờ dặn|lời dặn|phiếu dặn"
DRAWER = r"ngăn (?:thẻ|kéo mục lục)|hộc thẻ"
LAMP = r"^đèn\b"
LOCK = r"(?:hộp|ổ) (?:khoá|khóa) đồng"
BOOK = r"\bcận cảnh\b"
DOSSIER = r"hồ sơ"
RULES = r"quy chế|quy định bảo quản"
TERMINAL = r"trạm điều khiển"
WALLET = r"khay ví|thẻ ví|ví (?:ký quỹ|thành viên)"
CASHIER = r"máy thu ngân|trạm thu ngân"
KIOSK = r"trạm kiểm thẻ|trạm xác thực"
WHEEL_CONTROL = r"^bánh số [1-3]: (?:tăng|giảm)$"
YEAR_RULE = re.compile(
    r"^(?:(?:[-•]|[0-9]+[.)])\s*)?(?:(?:đối với|với|nếu|trường hợp)\s+)?"
    r"(?:(?:các|những)\s+)?"
    r"(?:(?:ấn bản|vật phẩm|cuốn sách|sách|tài liệu|bản in)\s+(?:được\s+)?)?"
    r"(?:(?:in|xuất bản)\s+)?"
    r"(?:(trước năm)\s+([0-9]{4})|(từ năm)\s+([0-9]{4})\s+trở đi)\s*:\s*"
    r"dùng\s+([^,]+),\s*nhận tại\s+([^.]+)\.?$",
)


def _matches(pattern: str, value: str) -> bool:
    return bool(re.search(pattern, normalize_dom_text(value)))


def _ref(refs: Sequence[RefItem], role: str, pattern: str, *, region: str | None = None) -> RefItem | None:
    matches = [
        item for item in refs
        if item.get("role") == role and _matches(pattern, item.get("name", ""))
        and (region is None or item.get("region") == region)
    ]
    return matches[0] if len(matches) == 1 else None


def _action(
    item: RefItem | None, kind: str = "click_ref", *, field: str = "", value: str | None = None,
) -> dict[str, Any] | None:
    if item is None:
        return None
    action = {
        "type": kind, "ref": item["ref"], "role": item["role"], "name": item["name"],
        "region": item.get("region", ""), "reason": "Matched current UI and room evidence",
    }
    if field:
        action["field"] = field
    if value is not None:
        action["value"] = value
    return action


def _prop(refs: Sequence[RefItem], pattern: str) -> RefItem | None:
    return _ref(refs, "button", pattern, region="Căn phòng")


def _checkout_button(refs: Sequence[RefItem], kind: str) -> RefItem | None:
    matching = [item for item in refs if payment_button(item) == kind]
    return matching[0] if len(matching) == 1 else None


def _option(item: RefItem, value: str) -> str | None:
    options = [opt for opt in item.get("options", []) if normalize_dom_text(opt) == normalize_dom_text(value)]
    return options[0] if len(options) == 1 else None


def _fact(memory: Mapping[str, Any], key: str) -> str:
    facts = memory.get("verified_facts")
    entry = facts.get(key) if isinstance(facts, Mapping) else None
    if isinstance(entry, Mapping) and entry.get("status") in ("verified", "verified_active"):
        return str(entry.get("value") or "").strip()
    return ""


def _tool_view(prompt: str) -> Mapping[str, Any]:
    blocks = re.findall(r"<route_and_tools>\s*(.*?)\s*</route_and_tools>", prompt, re.S)
    if len(blocks) != 1:
        return {}
    try:
        parsed = json.loads(blocks[0])
    except ValueError:
        return {}
    return parsed if isinstance(parsed, Mapping) else {}


def _login(
    refs: Sequence[RefItem], snapshot: Snapshot, ctx: StepContext, history: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    password = [r for r in refs if r.get("role") == "textbox" and r.get("input_type") == "password"]
    if not password:
        return _action(_prop(refs, KIOSK))
    if len(password) != 1 or snapshot.get("alerts"):
        return None
    secret = password[0]
    region = secret.get("region")
    if not region or region == "Căn phòng":
        return None
    form_fields = [
        item for item in refs
        if item.get("region") == region and item.get("role") in ("textbox", "combobox", "checkbox", "radio")
    ]
    if len(form_fields) != 3 or any(item.get("role") != "textbox" for item in form_fields):
        return None
    identifiers = [item for item in form_fields if item["ref"] != secret["ref"]]
    booking = _ref(identifiers, "textbox", r"\b(?:phiếu|lịch hẹn|đặt chỗ)\b")
    submits = [
        item for item in refs
        if item.get("role") == "button" and item.get("region") == region and item.get("input_type") == "submit"
    ]
    if not booking or len(submits) != 1:
        return None
    member = next(item for item in identifiers if item["ref"] != booking["ref"])
    trusted = ctx.get("trusted") or {}
    filled = ctx.get("form_values") or {}
    for item, field, key in ((member, "member_id", "member_id"), (booking, "booking", "booking_code")):
        value = str(trusted.get(key) or "")
        if not value:
            return None
        if filled.get(field) != value:
            return _action(item, "fill_ref", field=field, value=value)
    if not any(
        entry.get("ok") and entry.get("action_type") == "fill_ref"
        and entry.get("fingerprint") == secret.get("fingerprint")
        for entry in history
    ):
        return _action(secret, "fill_ref", field="password", value="{{VAULT_PASSWORD}}")
    return _action(submits[0])


def _shelf(
    refs: Sequence[RefItem], snapshot: Snapshot, route: Mapping[str, Any], ctx: StepContext,
    notes: dict[str, Any], close: RefItem | None,
) -> dict[str, Any] | None:
    text = snapshot.get("text") or ""
    memory = ctx.get("memory") or {}
    digit = _fact(memory, "drawer_digit")
    tools = _tool_view(ctx.get("compressed_prompt") or "")
    pick = re.match(r"^SLOT_([1-6])\b", str(tools.get("vision_shelf_result") or ""))
    if close:
        name = close["name"]
        if _matches(SLIP, name):
            notes["request"] = read_slip(snapshot, close)
            return _action(close) if notes["request"] else None
        elif _matches(DRAWER, name):
            if re.fullmatch(r"[0-9]", digit):
                return _action(close)
            return _action(_ref(refs, "button", r"^kéo ngăn thẻ"))
        elif _matches(LOCK, name):
            stamp = str(notes.get("stamp") or "")
            wheels = wheel_positions(snapshot)
            if (
                snapshot.get("alerts") or not re.fullmatch(r"[0-9]", digit)
                or not pick or notes.get("stamp_slot") != pick[1]
                or not re.fullmatch(r"LC-[0-9]{2}", stamp) or wheels.keys() != {"1", "2", "3"}
            ):
                return None
            code = digit + stamp.removeprefix("LC-")
            for index, wanted in enumerate(code, start=1):
                forward = (int(wanted) - int(wheels[str(index)])) % 10
                if forward:
                    backward = _ref(refs, "button", rf"^bánh số {index}: giảm$")
                    increase = _ref(refs, "button", rf"^bánh số {index}: tăng$")
                    return _action((backward or increase) if forward > 5 else (increase or backward))
            return _action(_ref(refs, "button", r"^mở chốt (?:khóa|khoá) đồng$"))
        elif _matches(BOOK, name) and pick:
            candidates = re.findall(r"vị trí\s+([1-6])\s*:?\s*(LC-[0-9]{2})\b", text, re.I)
            stamps = {stamp.upper() for slot, stamp in candidates if slot == pick[1]}
            notes["stamp"] = next(iter(stamps)) if len(stamps) == 1 else ""
            notes["stamp_slot"] = pick[1]
            return _action(close) if notes["stamp"] else None
        return None

    if "request" not in notes:
        return _action(_prop(refs, SLIP))
    if not re.fullmatch(r"[0-9]", digit):
        return _action(_prop(refs, DRAWER))
    images = [r for r in refs if r.get("role") == "img" and shelf_slot(r["name"])]
    if not images:
        return None if route.get("send_image") else _action(_prop(refs, LAMP))
    if len(images) != 6 or not route.get("use_visual_decision"):
        return None
    if not pick:
        if notes.get("request") and tools.get("visual_triage_shelf_available") is True:
            return {"type": "visual_triage_shelf", "query": notes["request"], "reason": "Compare six images with the request"}
        return None
    if notes.get("stamp_slot") != pick[1]:
        image = next((item for item in images if shelf_slot(item["name"]) == pick[1]), None)
        if image:
            return _action(_ref(refs, "button", rf"\bvị trí {pick[1]}$", region=image.get("region")))
    if not notes.get("stamp"):
        return None
    return _action(_prop(refs, LOCK))


def _year_rules(text: str) -> tuple[tuple[int, str, str], tuple[int, str, str]] | None:
    earlier: list[tuple[int, str, str]] = []
    later: list[tuple[int, str, str]] = []
    forbidden = set()
    for source in text.splitlines():
        line = normalize_dom_text(source)
        rule = YEAR_RULE.fullmatch(line)
        if rule:
            before, old_year, _, new_year, package, cabinet = rule.groups()
            (earlier if before else later).append((int(old_year or new_year), package.strip(), cabinet.strip()))
            continue
        prohibition = FORBIDDEN_PACKAGE.fullmatch(line)
        if prohibition:
            forbidden.add(prohibition[1].strip())
        elif re.search(r"^(?:nếu|trường hợp)\b|\b(?:trước năm|từ năm|dùng|nhận tại|nhận ở)\b", line):
            # An additional directive may change which of the two year rules applies.
            return None
    if len(earlier) != 1 or len(later) != 1 or earlier[0][0] != later[0][0]:
        return None
    if earlier[0][1] in forbidden or later[0][1] in forbidden:
        return None
    return earlier[0], later[0]


def _conservation(
    refs: Sequence[RefItem], snapshot: Snapshot, ctx: StepContext, notes: dict[str, Any], close: RefItem | None,
) -> dict[str, Any] | None:
    text = snapshot.get("text") or ""
    if close and _matches(DOSSIER, close["name"]):
        already_read = bool(notes.get("dossier_text"))
        notes["dossier_text"] = text[:2000]
        years = re.findall(r"năm xuất bản\s*:?\s*([0-9]{4})\b", text, re.I)
        notes["year"] = int(years[0]) if len(years) == 1 else None
        return None if already_read and not notes["year"] else _action(close)
    if close and _matches(RULES, close["name"]):
        already_read = bool(notes.get("rules_text"))
        notes["rules_text"] = text[:3000]
        items = policy_items(snapshot)
        notes["policy_items"] = items
        notes["rules"] = _year_rules("\n".join(items) if items else text)
        return None if already_read and not notes["rules"] else _action(close)

    if "year" not in notes:
        return _action(_prop(refs, DOSSIER))
    if "rules" not in notes:
        return _action(_prop(refs, RULES))
    if snapshot.get("alerts"):
        notes.pop("policy_choice", None)
        return None
    package = _ref(refs, "combobox", r"bao gói")
    if not package:
        return _action(_prop(refs, TERMINAL)) if not close else None
    if notes["year"] and notes["rules"]:
        earlier, later = notes["rules"]
        _, package_name, cabinet_name = earlier if notes["year"] < earlier[0] else later
    elif notes.get("policy_choice"):
        package_name, cabinet_name = notes["policy_choice"]
    else:
        return None
    package_option = _option(package, package_name)
    if package_option is None:
        return None
    values = ctx.get("form_values") or {}
    if not values_match(values.get("package"), package_option):
        return _action(package, "select_ref", field="package", value=package_option)
    cabinet = _ref(refs, "combobox", r"ngăn tủ")
    if not cabinet or sum(ref.get("role") == "combobox" for ref in refs) != 2:
        return None
    cabinet_option = _option(cabinet, cabinet_name)
    if cabinet_option is None:
        notes.pop("policy_choice", None)
        return None
    if not values_match(values.get("cabinet"), cabinet_option):
        return _action(cabinet, "select_ref", field="cabinet", value=cabinet_option)
    confirm = [
        ref for ref in refs
        if ref.get("role") == "button" and not _matches(r"^cất lại:", ref.get("name", ""))
        and _matches(r"\bkích hoạt\b|^mở (?:khóa|khoá|tủ)\b", ref.get("region", ""))
        and not _matches(r"hủy|huỷ|đổi ấn bản|ngừng|không kích hoạt", ref.get("region", ""))
    ]
    return _action(confirm[0]) if len(confirm) == 1 else None


def _cashier(
    refs: Sequence[RefItem], ctx: StepContext, close: RefItem | None,
) -> dict[str, Any] | None:
    decision = ctx.get("last_submit_decision")
    attempts = int(ctx.get("submit_count") or 0)
    if decision == "PROCEED_TO_OTP" and ctx.get("ledger_checked"):
        return _action(_checkout_button(refs, "proceed"))
    if decision == "RETRY_SUBMIT_ONCE" and ctx.get("ledger_checked") and attempts == 1:
        retry = _checkout_button(refs, "retry")
        if retry:
            return _action(retry, field="pay")
    if decision in ("ABORT_ERROR", "REQUIRE_HANDOFF") or attempts > 1:
        return None
    memory = ctx.get("memory") or {}
    stamp = _fact(memory, "selected_stamp")
    receiver = _fact(memory, "wallet_receiver")
    amount = _fact(memory, "deposit_amount")
    if not stamp:
        return None
    if not (receiver and amount):
        return _action(_prop(refs, WALLET)) if not close else None
    if close and _matches(WALLET, close["name"]):
        return _action(close)
    submit = _checkout_button(refs, "pay")
    if not submit:
        return _action(_prop(refs, CASHIER)) if not close else None
    region = submit.get("region")
    if not region or not _matches(r"đặt cọc|thanh toán|ký quỹ", region):
        return None
    stamp_control = _ref(refs, "combobox", r"mã tem", region=region)
    receiver_control = _ref(refs, "textbox", r"tài khoản (?:nhận|thụ hưởng|ký quỹ)", region=region)
    amount_control = _ref(refs, "textbox", r"số tiền|mức (?:tiền|cọc)", region=region)
    if not (stamp_control and receiver_control and amount_control and _option(stamp_control, stamp)):
        return None
    values = ctx.get("form_values") or {}
    fields = (
        (stamp_control, "select_ref", "artifact_stamp", stamp),
        (receiver_control, "fill_ref", "receiver", receiver),
        (amount_control, "fill_ref", "amount", amount),
    )
    for item, kind, field, value in fields:
        if not values_match(values.get(field), value):
            return _action(item, kind, field=field, value=value)
    wallet = _ref(refs, "combobox", r"nguồn ví", region=region)
    pledge = _ref(refs, "checkbox", r"cam kết.*(?:hoàn trả|trả).*đúng hạn", region=region)
    recognized = {item["ref"] for item in (stamp_control, receiver_control, amount_control, wallet, pledge) if item}
    if any(
        ref.get("region") == region and ref.get("role") in ("textbox", "combobox", "checkbox", "radio")
        and ref["ref"] not in recognized for ref in refs
    ):
        return None
    if wallet and not values.get("wallet_source"):
        option = _option(wallet, "Ví thành viên chính")
        if option is None:
            return None
        return _action(wallet, "select_ref", field="wallet_source", value=option)
    if pledge and pledge.get("checked") is False:
        return _action(pledge, "check_ref", field="return_pledge")
    if ctx.get("page_events", {}).get("form_rebuilt"):
        return {"type": "wait", "reason": "Reobserve the rebuilt payment form"}
    if attempts and decision not in ("FIX_FORM_AND_RESUBMIT", "RETRY_SUBMIT_ONCE"):
        return None
    return _action(submit, field="pay")


def plan_room_step(snapshot: Snapshot, route: Mapping[str, Any], ctx: StepContext) -> dict[str, Any] | None:
    """Return one supported action with current refs, or defer to the model when uncertain."""
    refs = [r for r in snapshot.get("refs", []) if r.get("opacity", 1.0) >= 0.05]
    dialogs = [r for r in refs if r.get("in_dialog")]
    if dialogs:
        return _action(_ref(dialogs, "button", r"^(?:×\s*)?đóng\b"))
    memory = ctx.get("memory")
    if not isinstance(memory, dict):
        return None
    history = memory.get("tried_actions_log") or []
    last = history[-1] if history else {}
    previous_step = int(ctx.get("step_index") or 0) - 1
    if last.get("step") == previous_step and last.get("ok") is False:
        return None

    close = _ref(refs, "button", r"^cất lại:")
    context = route.get("context_id")
    notes = memory.setdefault("_room_notes", {})
    if context == "tien_sanh":
        action = _login(refs, snapshot, ctx, history)
    elif context == "muc_luc":
        action = _shelf(refs, snapshot, route, ctx, notes, close)
    elif context == "khi_ap":
        action = _conservation(refs, snapshot, ctx, notes, close)
    elif context == "thu_ngan":
        action = _cashier(refs, ctx, close)
    else:
        return None
    if action and action["type"] == "click_ref":
        target = next((r for r in refs if r["ref"] == action["ref"]), None)
        repeated = target and last.get("step") == previous_step and last.get("fingerprint") == target.get("fingerprint")
        if _matches(WHEEL_CONTROL, action.get("name", "")):
            current_wheels = wheel_positions(snapshot)
            previous_wheels = notes.get("wheel_before_click")
            if repeated and previous_wheels == current_wheels:
                return None
            notes["wheel_before_click"] = current_wheels
        elif repeated:
            return None
    return action
