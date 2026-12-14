"""Kịch bản Playwright miễn phí cho biểu mẫu chuẩn ở Tiền Sảnh."""
from __future__ import annotations

from typing import Any, Mapping

from harness.runtime.agent_dom import collect_raw

FIELDS = {
    "member-id": "member_id",
    "member-password": "password",
    "booking-ref": "booking_code",
}
SUBMIT_ID = "btn-checkin-submit"
ACTION_TIMEOUT_MS = 750


def _fallback(code: str, detail: str) -> dict[str, Any]:
    return {
        "ok": False,
        "passed": False,
        "error_code": code,
        "fallback_to_agent": True,
        "detail": detail,
    }


def run_script_pipeline(page: Any, credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Điền biểu mẫu chuẩn một lần, rồi kiểm tra trạng thái hoàn tất trên trang."""
    if any(not credentials.get(key) for key in FIELDS.values()):
        return _fallback("MISSING_CREDENTIALS", "Thiếu thông tin xác thực được cấp.")

    try:
        controls = {element_id: page.locator(f"#{element_id}") for element_id in (*FIELDS, SUBMIT_ID)}
        if any(control.count() != 1 for control in controls.values()):
            return _fallback("NOT_FOUND", "Biểu mẫu chuẩn thiếu trường hoặc có trường trùng ID.")

        submit = controls[SUBMIT_ID]
        if not submit.is_visible():
            kiosk = page.get_by_role("button", name="Trạm kiểm thẻ thành viên", exact=True)
            if kiosk.count() != 1 or not kiosk.is_visible():
                return _fallback("NOT_FOUND", "Không tìm thấy nút mở Trạm kiểm thẻ duy nhất.")
            kiosk.click(timeout=ACTION_TIMEOUT_MS)

        raw = collect_raw(page, "checkin")
        visible_ids = {item["native_id"] for item in raw["items"] if item["opacity"] >= 0.05}
        if (
            not controls.keys() <= visible_ids
            or any(control.count() != 1 for control in controls.values())
            or not submit.is_enabled()
            or any(not controls[element_id].is_editable() for element_id in FIELDS)
        ):
            return _fallback("FORM_UNAVAILABLE", "Biểu mẫu chuẩn chưa sẵn sàng để nhập.")

        for element_id, key in FIELDS.items():
            controls[element_id].fill(str(credentials[key]), timeout=ACTION_TIMEOUT_MS)
        submit.click(timeout=ACTION_TIMEOUT_MS)
        confirmation = page.locator("main.is-complete")
        confirmation.or_(page.get_by_role("alert")).wait_for(state="visible", timeout=ACTION_TIMEOUT_MS)
        if not confirmation.is_visible():
            return _fallback("CHECKIN_UNCONFIRMED", "Trang chưa xác nhận đã qua Tiền Sảnh.")
    except Exception as error:
        return _fallback("EXEC_ERROR", f"Không hoàn tất được kịch bản ({type(error).__name__}).")

    return {
        "ok": True,
        "passed": True,
        "error_code": "OK",
        "fallback_to_agent": False,
        "detail": "Trang đã xác nhận qua Tiền Sảnh.",
    }
