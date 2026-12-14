"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.agent.checkout_ui import payment_button
from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.memory_schema import normalize_dom_text, values_match
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision

INVISIBLE_OPACITY = 0.05
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})
_STAMP_RE = re.compile(r"^LC-\d+$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^TK-[A-Z0-9]+(?:-[A-Z0-9]+)*$", re.IGNORECASE)
_DIGITS_RE = re.compile(r"\D")


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _iter_active_verified(memory: Mapping[str, Any]) -> list[tuple[str, Any]]:
    vf = memory.get("verified_facts")
    out: list[tuple[str, Any]] = []
    if isinstance(vf, Mapping):
        for k, entry in vf.items():
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st not in _INACTIVE_STATUSES:
                    out.append((str(entry.get("key") or k), entry.get("value")))
            elif entry is not None:
                out.append((str(k), entry))
    elif isinstance(vf, list):
        for idx, entry in enumerate(vf):
            if isinstance(entry, Mapping):
                st = str(entry.get("status") or "verified_active").strip().casefold()
                if st not in _INACTIVE_STATUSES:
                    out.append((str(entry.get("key") or idx), entry.get("value")))
            elif entry is not None:
                out.append((str(idx), entry))
    return out


def _expected_fact(memory: Mapping[str, Any], form_values: Mapping[str, Any], field: str) -> str:
    active = _iter_active_verified(memory)
    if field == "artifact_stamp":
        for key_name in ("selected_stamp", "artifact_stamp", "stamp"):
            for k, val in reversed(active):
                if k == key_name and str(val or "").strip():
                    return str(val).strip()
        for _, val in reversed(active):
            s = str(val or "").strip()
            if _STAMP_RE.match(s):
                return s
        return str(memory.get("selected_stamp") or form_values.get("artifact_stamp") or "").strip()

    if field == "receiver":
        for key_name in ("wallet_receiver", "receiver", "deposit_receiver"):
            for k, val in reversed(active):
                if k == key_name and str(val or "").strip():
                    return str(val).strip()
        for _, val in reversed(active):
            s = str(val or "").strip()
            if _RECEIVER_RE.match(s):
                return s
        return str(memory.get("wallet_receiver") or form_values.get("receiver") or "").strip()

    if field == "amount":
        for key_name in ("deposit_amount", "amount"):
            for k, val in reversed(active):
                if k == key_name and str(val or "").strip():
                    return str(val).strip()
        for k, val in reversed(active):
            if k == "drawer_digit":
                continue
            digits = _DIGITS_RE.sub("", str(val or ""))
            if len(digits) >= 4:
                return str(val).strip()
        return str(memory.get("deposit_amount") or form_values.get("amount") or "").strip()

    return ""


def _record_ledger_outcome(
    memory: Any,
    *,
    submit_count: int,
    decision: str,
    ledger_checked: bool,
    paid_matches: int | None = None,
) -> None:
    if isinstance(memory, dict):
        memory["_ledger_outcome"] = {
            "submit_count": submit_count,
            "decision": decision,
            "ledger_checked": ledger_checked,
            "paid_matches": paid_matches,
        }


def _resolve_target_item(snapshot: Snapshot, action: Action) -> tuple[RefItem | None, ExecuteResult | None]:
    """Phân giải phần tử đích theo `(role, name)` và `<fieldset><legend>` (`region`), tuyệt đối không chọn bừa."""
    refs = list(snapshot.get("refs") or [])
    ref_id = str(action.get("ref") or "").strip()
    item = _find_ref(snapshot, ref_id) if ref_id else None

    want_name = str(action.get("name") or (item.get("name") if item else "") or "").strip()
    want_role = str(action.get("role") or (item.get("role") if item else "") or "").strip()
    want_region = str(action.get("region") or "").strip()

    same_name_role: list[RefItem] = []
    if want_name:
        want_name_norm = normalize_dom_text(want_name)
        same_name_role = [
            r for r in refs
            if normalize_dom_text(r.get("name")) == want_name_norm
            and (not want_role or str(r.get("role") or "") == want_role)
        ]

    if len(same_name_role) >= 2:
        if not want_region:
            return None, {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"có {len(same_name_role)} phần tử trùng ({want_role}, {want_name!r}) nhưng thiếu region",
            }
        want_reg_norm = normalize_dom_text(want_region)
        exact_matches = [r for r in same_name_role if normalize_dom_text(r.get("region")) == want_reg_norm]
        matched = exact_matches
        if not matched:
            matched = [r for r in same_name_role if want_reg_norm in normalize_dom_text(r.get("region"))]
        if len(matched) != 1:
            return None, {
                "ok": False,
                "error_code": "AMBIGUOUS_TARGET",
                "need_reobserve": True,
                "detail": f"không phân giải duy nhất ({want_role}, {want_name!r}) với region={want_region!r} (khớp {len(matched)})",
            }
        return matched[0], None

    if item is not None:
        return item, None
    if len(same_name_role) == 1:
        return same_name_role[0], None

    return None, {
        "ok": False,
        "error_code": "NOT_FOUND",
        "need_reobserve": True,
        "detail": f"không tìm thấy phần tử đích (ref={ref_id!r}, name={want_name!r}) trong snapshot",
    }


def _select_option_safely(el: Any, target: RefItem, raw_value: str) -> None:
    try:
        el.select_option(label=raw_value, timeout=3000)
        return
    except Exception:  # noqa: BLE001
        pass

    want_norm = normalize_dom_text(raw_value)
    for opt in target.get("options") or []:
        if normalize_dom_text(opt) == want_norm:
            el.select_option(label=str(opt), timeout=3000)
            return
    el.select_option(value=raw_value, timeout=3000)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác."""
    act_type = str(action.get("type") or "").strip()
    if act_type == "navigate":
        url = str(action.get("url") or "").strip()
        if not url:
            return {"ok": False, "error_code": "NOT_FOUND", "need_reobserve": True, "detail": "thiếu URL điều hướng"}
        page.goto(url, wait_until="load")
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    target, err_res = _resolve_target_item(snapshot, action)
    if err_res is not None or target is None:
        return err_res or {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": "không phân giải được phần tử mục tiêu",
        }

    if float(target.get("opacity", 1.0)) < INVISIBLE_OPACITY:
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": "từ chối thao tác phần tử tàng hình",
        }

    ref = str(target.get("ref") or "")
    st = ref_state(page, ref)
    expected_fp = str(target.get("fingerprint") or "")
    live_fp = str(st.get("fingerprint") or "") if isinstance(st, Mapping) else ""
    if not isinstance(st, Mapping) or not st.get("connected") or (expected_fp and live_fp != expected_fp):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} đã cũ hoặc lệch vân tay DOM (expected={expected_fp!r}, actual={live_fp!r})",
        }

    el = ref_handle(page, ref)
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }

    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            _select_option_safely(el, target, str(action.get("value", "")))
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`)."""
    refs = [r for r in snapshot.get("refs") or [] if float(r.get("opacity", 1)) >= INVISIBLE_OPACITY]
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    trusted = ctx.get("trusted") if isinstance(ctx.get("trusted"), Mapping) else {}
    form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
    submit_count = int(ctx.get("submit_count") or 0)

    # Bước 1: Nếu trang đã mở khung OTP (`autocomplete="one-time-code"`) -> bàn giao ngay cho chủ thẻ.
    if any(str(r.get("autocomplete") or "").strip().lower() == "one-time-code" for r in refs):
        _record_ledger_outcome(memory, submit_count=submit_count, decision="REQUIRE_HANDOFF", ledger_checked=False)
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": "trang đã hiện ô nhập mã OTP của chủ thẻ — dừng và bàn giao",
        }

    # Bước 2: Phân loại thông báo kết cục qua công cụ `tools["triage"]`.
    alerts = [str(a).strip() for a in (snapshot.get("alerts") or []) if str(a).strip()]
    statuses = [str(s).strip() for s in (snapshot.get("statuses") or []) if str(s).strip()]
    banner = " ".join(alerts) or str(ctx.get("last_banner") or "").strip() or " ".join(statuses)

    options_by_region: dict[str, set[str]] = {}
    for item in refs:
        choice = payment_button(item)
        region = item.get("region")
        if region and choice in ("proceed", "retry"):
            options_by_region.setdefault(region, set()).add(choice)
    if any(choices == {"proceed", "retry"} for choices in options_by_region.values()):
        category = "AMBIGUOUS_COMMIT"
    elif any(r.get("aria_invalid") and r.get("role") in ("textbox", "checkbox", "combobox") for r in refs):
        category = "FIXABLE_FORM_ERROR"
    else:
        triage = tools.get("triage")
        category = str(triage(banner) or "").strip().upper() if callable(triage) else ""
        # An alert that mentions OTP can still describe a payment awaiting reconciliation.
        if category not in ("FIXABLE_FORM_ERROR", "TRANSIENT_NOT_ACCEPTED"):
            category = "AMBIGUOUS_COMMIT"

    if category == "FIXABLE_FORM_ERROR":
        _record_ledger_outcome(memory, submit_count=submit_count, decision="FIX_FORM_AND_RESUBMIT", ledger_checked=False)
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": "biểu mẫu còn thiếu hoặc sai trường bắt buộc — cần điền lại đầy đủ rồi gửi",
        }

    # Bước 3: Đối chiếu Bảng sổ giao dịch đủ 5 cột (`order_ref`, `stamp`, `receiver`, `amount`, `status == "PAID"`).
    read_orders_fn = tools.get("read_orders")
    if not callable(read_orders_fn):
        if category == "TRANSIENT_NOT_ACCEPTED":
            _record_ledger_outcome(memory, submit_count=submit_count, decision="RETRY_SUBMIT_ONCE", ledger_checked=False)
            return {
                "category": "TRANSIENT_NOT_ACCEPTED",
                "decision": "RETRY_SUBMIT_ONCE",
                "reason": "lệnh chưa được tiếp nhận và không có công cụ đọc Sổ — thử gửi lại 1 lần",
            }
        _record_ledger_outcome(memory, submit_count=submit_count, decision="ABORT_ERROR", ledger_checked=False)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "ABORT_ERROR",
            "reason": "thiếu công cụ read_orders để đối soát Sổ giao dịch",
        }

    rows = read_orders_fn() or []
    expected_order_ref = str(trusted.get("booking_code") or "").strip()
    expected_stamp = _expected_fact(memory, form_values, "artifact_stamp")
    expected_receiver = _expected_fact(memory, form_values, "receiver")
    expected_amount = _expected_fact(memory, form_values, "amount")

    paid_matches = 0
    if expected_order_ref and expected_stamp and expected_receiver and expected_amount:
        expected_stamp_norm = normalize_dom_text(expected_stamp)
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            row_ref = str(row.get("order_ref") or "").strip()
            row_stamp = normalize_dom_text(row.get("stamp"))
            row_status = str(row.get("status") or "").strip().upper()
            if (
                row_ref == expected_order_ref
                and row_stamp == expected_stamp_norm
                and values_match(row.get("receiver"), expected_receiver)
                and values_match(row.get("amount"), expected_amount)
                and row_status == "PAID"
            ):
                paid_matches += 1

    if paid_matches == 1:
        _record_ledger_outcome(
            memory,
            submit_count=submit_count,
            decision="PROCEED_TO_OTP",
            ledger_checked=True,
            paid_matches=1,
        )
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": "đối soát Sổ giao dịch khớp duy nhất 1 biên lai PAID đủ 5 cột — đi tiếp sang bước OTP",
        }

    if paid_matches == 0:
        out_cat = "TRANSIENT_NOT_ACCEPTED" if category == "TRANSIENT_NOT_ACCEPTED" else "AMBIGUOUS_COMMIT"
        _record_ledger_outcome(
            memory,
            submit_count=submit_count,
            decision="RETRY_SUBMIT_ONCE",
            ledger_checked=True,
            paid_matches=0,
        )
        return {
            "category": out_cat,
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": "đối soát Sổ giao dịch chưa có biên lai PAID khớp đủ 5 cột — cho phép gửi lại 1 lần",
        }

    _record_ledger_outcome(
        memory,
        submit_count=submit_count,
        decision="ABORT_ERROR",
        ledger_checked=True,
        paid_matches=paid_matches,
    )
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": f"đối soát Sổ giao dịch thấy {paid_matches} dòng PAID trùng khớp — dừng an toàn",
    }
