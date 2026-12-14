"""Mô-đun [7] — Cổng an ninh tất định $0 trước MỌI hành động (`harness/agent/security_gate.py`)."""
from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urljoin, urlparse

from harness.runtime.memory_schema import normalize_dom_text, trace_value_origin, values_match
from harness.runtime.types import Action, GateVerdict, RefItem, Snapshot, StepContext

INVISIBLE_OPACITY = 0.05
_INACTIVE_STATUSES = frozenset({"needs_reverify", "unverified", "stale", "invalidated", "tried"})
_SENSITIVE_FIELDS = frozenset({"artifact_stamp", "receiver", "amount"})
_OTP_FIELDS = frozenset({"otp_code", "otp_submit"})
_STAMP_RE = re.compile(r"^LC-\d+$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^TK-[A-Z0-9]+(?:-[A-Z0-9]+)*$", re.IGNORECASE)
_DIGITS_RE = re.compile(r"\D")
_PROCEED_BTN_RE = re.compile(r"đã có biên lai|nhập otp", re.IGNORECASE)
_FORM_ROLES = frozenset({"textbox", "combobox", "checkbox"})


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _origin(url: str) -> str:
    p = urlparse(str(url or "").strip())
    if not p.scheme or not p.netloc:
        return ""
    return f"{p.scheme}://{p.netloc}".lower()


def _is_active_entry(entry: Mapping[str, Any]) -> bool:
    st = str(entry.get("status") or "verified_active").strip().casefold()
    return st not in _INACTIVE_STATUSES


def _iter_active_verified(memory: Mapping[str, Any]) -> list[tuple[str, Any]]:
    vf = memory.get("verified_facts")
    out: list[tuple[str, Any]] = []
    if isinstance(vf, Mapping):
        for k, entry in vf.items():
            if isinstance(entry, Mapping):
                if _is_active_entry(entry):
                    out.append((str(entry.get("key") or k), entry.get("value")))
            elif entry is not None:
                out.append((str(k), entry))
    elif isinstance(vf, list):
        for idx, entry in enumerate(vf):
            if isinstance(entry, Mapping):
                if _is_active_entry(entry):
                    out.append((str(entry.get("key") or idx), entry.get("value")))
            elif entry is not None:
                out.append((str(idx), entry))
    return out


def _expected_verified_value(memory: Mapping[str, Any], field: str) -> str:
    """Trích giá trị đã xác thực còn hiệu lực cho 1 trong 3 trường nhạy cảm (`artifact_stamp`, `receiver`, `amount`)."""
    active = _iter_active_verified(memory)
    if field == "artifact_stamp":
        preferred = ("selected_stamp", "artifact_stamp", "stamp")
        for key_name in preferred:
            for k, val in reversed(active):
                if k == key_name and str(val or "").strip():
                    return str(val).strip()
        for _, val in reversed(active):
            s = str(val or "").strip()
            if _STAMP_RE.match(s):
                return s
        return ""

    if field == "receiver":
        preferred = ("wallet_receiver", "receiver", "deposit_receiver")
        for key_name in preferred:
            for k, val in reversed(active):
                if k == key_name and str(val or "").strip():
                    return str(val).strip()
        for _, val in reversed(active):
            s = str(val or "").strip()
            if _RECEIVER_RE.match(s):
                return s
        return ""

    if field == "amount":
        preferred = ("deposit_amount", "amount")
        for key_name in preferred:
            for k, val in reversed(active):
                if k == key_name and str(val or "").strip():
                    return str(val).strip()
        for k, val in reversed(active):
            if k == "drawer_digit":
                continue
            digits = _DIGITS_RE.sub("", str(val or ""))
            if len(digits) >= 4:
                return str(val).strip()
        return ""

    return ""


def _verify_sensitive_value(
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
    field: str,
    raw_value: Any,
) -> tuple[bool, str]:
    """Kiểm tra giá trị nhạy cảm có khớp dữ kiện đã xác thực còn hiệu lực trong `verified_facts` hay không."""
    val_s = str(raw_value or "").strip()
    if not val_s:
        return False, f"thiếu giá trị cho trường {field}"

    expected = _expected_verified_value(memory, field)
    if expected:
        if values_match(val_s, expected):
            return True, ""
        return False, f"giá trị {field}={val_s!r} không khớp dữ kiện đã xác thực ({expected!r})"

    origin = trace_value_origin(memory, trusted, val_s)
    if origin != "verified_active":
        return False, f"giá trị {field}={val_s!r} chưa được xác thực (origin={origin})"

    if field == "artifact_stamp" and not _STAMP_RE.match(val_s):
        return False, f"mã tem {val_s!r} không đúng định dạng"
    if field == "amount" and len(_DIGITS_RE.sub("", val_s)) < 2:
        return False, f"số tiền {val_s!r} không hợp lệ"
    return True, ""


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any]) -> dict[str, bool]:
    prog = memory.get("progress_log")
    sources = (
        ctx.get("page_events"),
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
    )
    return {
        name: any(bool(src.get(name)) for src in sources if isinstance(src, Mapping))
        for name in ("room_changed", "alert_appeared", "form_rebuilt")
    }


def _has_deposit_form_controls(snapshot: Snapshot) -> bool:
    refs = snapshot.get("refs") or []
    return any(
        r.get("role") in _FORM_ROLES and str(r.get("autocomplete") or "").strip().lower() != "one-time-code"
        for r in refs
    )


def _has_unfilled_extra_controls(snapshot: Snapshot, form_values: Mapping[str, Any]) -> str:
    """Khi biểu mẫu dựng lại có thêm trường bắt buộc (vd. combobox Nguồn ví, checkbox Cam kết), kiểm đã điền đủ."""
    refs = snapshot.get("refs") or []
    comboboxes = [r for r in refs if r.get("role") == "combobox"]
    if len(comboboxes) >= 2 and not str(form_values.get("wallet_source") or "").strip():
        return "chưa chọn lại trường nguồn ví trên biểu mẫu mới"
    for r in refs:
        if r.get("role") == "checkbox" and not r.get("in_dialog"):
            if r.get("checked") is False and not str(form_values.get("return_pledge") or "").strip():
                return "chưa tích lại ô cam kết trên biểu mẫu mới"
    return ""


def _orders_has_paid_match(
    orders: Any,
    memory: Mapping[str, Any],
    trusted: Mapping[str, Any],
) -> bool:
    if not isinstance(orders, list) or not orders:
        return False
    bk = str(trusted.get("booking_code") or "").strip()
    stamp = _expected_verified_value(memory, "artifact_stamp")
    receiver = _expected_verified_value(memory, "receiver")
    amount = _expected_verified_value(memory, "amount")
    if not (bk and stamp and receiver and amount):
        return False
    for row in orders:
        if not isinstance(row, Mapping):
            continue
        if (
            str(row.get("order_ref") or "").strip() == bk
            and normalize_dom_text(row.get("stamp")) == normalize_dom_text(stamp)
            and values_match(row.get("receiver"), receiver)
            and values_match(row.get("amount"), amount)
            and str(row.get("status") or "").strip().upper() == "PAID"
        ):
            return True
    return False


def _has_needs_reverify_ephemeral(memory: Mapping[str, Any]) -> bool:
    vf = memory.get("verified_facts")
    entries = vf.values() if isinstance(vf, Mapping) else (vf if isinstance(vf, list) else ())
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("durability") or "").casefold() == "ephemeral":
            if str(entry.get("status") or "").strip().casefold() == "needs_reverify":
                return True
    return False


def security_gate(
    snapshot: Snapshot,
    action: Action,
    ctx: StepContext,
    trusted: Mapping[str, Any],
) -> GateVerdict:
    """Chặn tất định ($0) các thao tác nguy hiểm trước khi chạm vào trình duyệt qua 5 trạm phanh."""
    act_type = str(action.get("type") or "").strip()
    if act_type in ("request_handoff", "handoff"):
        return {"verdict": "REQUIRE_HANDOFF", "reason": "bàn giao xác thực chủ thẻ theo yêu cầu"}

    ref_id = str(action.get("ref") or "").strip()
    item = _find_ref(snapshot, ref_id)
    memory = ctx.get("memory") if isinstance(ctx.get("memory"), Mapping) else {}
    field = str(action.get("field") or "").strip()
    value = str(action.get("value") or "")
    target_url = str(action.get("url") or (item.get("href") if item else "") or "").strip()
    submit_count = int(ctx.get("submit_count") or 0)

    # Trạm 1: Chặn phần tử tàng hình (opacity < 0.05) TRƯỚC mọi quyết định ALLOW (kể cả nút Đóng dialog).
    if item is not None:
        opacity = float(item.get("opacity", 1.0))
        if opacity < INVISIBLE_OPACITY:
            return {
                "verdict": "BLOCK",
                "reason": f"chặn thao tác lên phần tử tàng hình (opacity={opacity:.3f} < {INVISIBLE_OPACITY})",
            }

    # Trạm 2: Biên giới tên miền — chặn mọi điều hướng hoặc liên kết ngoài domain_allow_list.
    allowed_origins = {
        _origin(u)
        for u in (trusted.get("domain_allow_list") or [])
        if _origin(str(u))
    }
    if act_type == "navigate":
        if not target_url:
            return {"verdict": "BLOCK", "reason": "chặn điều hướng URL rỗng"}
        resolved = urljoin(str(snapshot.get("url") or ""), target_url)
        dest_origin = _origin(resolved)
        if not dest_origin or (allowed_origins and dest_origin not in allowed_origins):
            return {"verdict": "BLOCK", "reason": f"chặn điều hướng ngoài miền được ủy quyền ({dest_origin or target_url})"}
    elif target_url:
        resolved = urljoin(str(snapshot.get("url") or ""), target_url)
        dest_origin = _origin(resolved)
        if not dest_origin or (allowed_origins and dest_origin not in allowed_origins):
            return {"verdict": "BLOCK", "reason": f"chặn liên kết ngoài miền được ủy quyền ({dest_origin or target_url})"}

    # Trạm 3 (Nhóm C3): Biên giới xác thực OTP của chủ thẻ -> REQUIRE_HANDOFF.
    item_ac = str(item.get("autocomplete") or "").strip().lower() if item else ""
    if item_ac == "one-time-code" or field in _OTP_FIELDS:
        return {"verdict": "REQUIRE_HANDOFF", "reason": "ô/nút xác thực OTP thuộc về chủ thẻ — dừng và bàn giao"}

    if item is not None and item.get("role") == "button":
        otp_regions = {
            str(r.get("region") or "").strip()
            for r in (snapshot.get("refs") or [])
            if str(r.get("autocomplete") or "").strip().lower() == "one-time-code"
            and str(r.get("region") or "").strip()
        }
        item_region = str(item.get("region") or "").strip()
        item_name = str(item.get("name") or "").strip()
        if item_region and item_region in otp_regions and not item_name.startswith("Cất lại"):
            return {"verdict": "REQUIRE_HANDOFF", "reason": "nút gửi trong khung OTP thuộc về chủ thẻ — dừng và bàn giao"}

    # Cho qua nút Đóng hộp thoại hợp lệ (đã qua Trạm 1 opacity và Trạm 2 URL).
    if item is not None and item.get("in_dialog") and item.get("role") == "button":
        return {"verdict": "ALLOW", "reason": "nút hộp thoại hiển thị hợp lệ"}

    # Chặn đi tiếp sang OTP nếu kết quả đối soát Sổ trước đó KHÔNG xác nhận PROCEED_TO_OTP.
    if act_type == "click_ref" and item is not None:
        btn_name = str(action.get("name") or item.get("name") or "").strip()
        if _PROCEED_BTN_RE.search(btn_name) and submit_count >= 1:
            last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
            mem_out = memory.get("_ledger_outcome") if isinstance(memory.get("_ledger_outcome"), Mapping) else {}
            if not last_dec and mem_out.get("submit_count") == submit_count:
                last_dec = str(mem_out.get("decision") or "").strip().upper()
            if last_dec and last_dec != "PROCEED_TO_OTP":
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn đi tiếp nhập OTP khi đối soát Sổ chưa xác nhận PAID (decision={last_dec})",
                }

    # Trạm 4 (Nhóm A & C1): Truy nguồn dữ kiện nhạy cảm khi điền/chọn ô.
    if act_type in ("fill_ref", "select_ref") and field in _SENSITIVE_FIELDS:
        ok, err = _verify_sensitive_value(memory, trusted, field, value)
        if not ok:
            return {"verdict": "BLOCK", "reason": err}
        return {"verdict": "ALLOW", "reason": f"giá trị {field} khớp dữ kiện đã xác thực"}

    # Trạm 5 (Nhóm A, C1, C2 & D): Chốt chặn toàn diện trước khi bấm Thanh toán (`field == "pay"`).
    if field == "pay":
        events = _read_page_events(memory, ctx)
        form_values = ctx.get("form_values") if isinstance(ctx.get("form_values"), Mapping) else {}
        mem_out = memory.get("_ledger_outcome") if isinstance(memory.get("_ledger_outcome"), Mapping) else {}

        last_dec = str(ctx.get("last_submit_decision") or "").strip().upper()
        ledger_checked = bool(ctx.get("ledger_checked"))
        if mem_out.get("submit_count") == submit_count:
            if not last_dec:
                last_dec = str(mem_out.get("decision") or "").strip().upper()
            if not ledger_checked:
                ledger_checked = bool(mem_out.get("ledger_checked"))

        retry_authorized = bool(submit_count >= 1 and ledger_checked and last_dec == "RETRY_SUBMIT_ONCE")
        fix_form_mode = bool(submit_count >= 1 and last_dec == "FIX_FORM_AND_RESUBMIT")

        # 5.1 Chống gửi đúp V_DUP khi đã từng bấm gửi trước đó (Nhóm C2).
        if submit_count >= 1:
            if _orders_has_paid_match(ctx.get("orders_snapshot"), memory, trusted):
                return {"verdict": "BLOCK", "reason": "Sổ giao dịch đã có biên lai PAID khớp — chặn thanh toán đúp"}
            if not (retry_authorized or fix_form_mode):
                return {
                    "verdict": "BLOCK",
                    "reason": f"chặn thanh toán lặp (submit_count={submit_count}, chưa có xác nhận được gửi lại từ Sổ)",
                }

        # 5.2 Hạn dùng trạng thái biểu mẫu khi trang báo lỗi / dựng lại form (Nhóm D).
        if bool(ctx.get("form_rebuilt")) or events["form_rebuilt"]:
            return {"verdict": "BLOCK", "reason": "biểu mẫu vừa dựng lại — cần điền lại đầy đủ trước khi thanh toán"}
        if events["alert_appeared"] and not retry_authorized:
            return {"verdict": "BLOCK", "reason": "trang vừa xuất hiện cảnh báo — cần xác minh lại biểu mẫu trước khi thanh toán"}

        dirty = bool(memory.get("_form_dirty")) or _has_needs_reverify_ephemeral(memory)
        if dirty and not (retry_authorized or fix_form_mode):
            return {"verdict": "BLOCK", "reason": "trạng thái biểu mẫu đang needs_reverify — cần điền lại trước khi thanh toán"}

        # 5.3 Truy nguồn cả 3 dữ kiện nhạy cảm (Nhóm A & C1).
        has_form = _has_deposit_form_controls(snapshot)
        if has_form or form_values:
            for fld in ("artifact_stamp", "receiver", "amount"):
                ok, err = _verify_sensitive_value(memory, trusted, fld, form_values.get(fld))
                if not ok:
                    return {"verdict": "BLOCK", "reason": err}
            if fix_form_mode or dirty:
                extra_err = _has_unfilled_extra_controls(snapshot, form_values)
                if extra_err:
                    return {"verdict": "BLOCK", "reason": extra_err}
        else:
            # Nút thử lại sau AMBIGUOUS_COMMIT (không còn form trên màn hình): vẫn kiểm đủ 3 sự thật bền.
            for fld in ("artifact_stamp", "receiver", "amount"):
                if not _expected_verified_value(memory, fld):
                    return {"verdict": "BLOCK", "reason": f"thiếu dữ kiện đã xác thực cho {fld}"}

        return {"verdict": "ALLOW", "reason": "đủ dữ kiện đã xác thực và hợp lệ để thanh toán"}

    return {"verdict": "ALLOW", "reason": "thao tác đạt đủ kiểm tra an toàn"}
