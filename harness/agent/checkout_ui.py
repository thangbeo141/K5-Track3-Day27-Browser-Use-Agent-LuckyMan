"""Shared recognition of checkout controls from visible labels."""
from __future__ import annotations

import re

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.types import RefItem

_PROCEED = re.compile(
    r"^đã có biên lai|^nhập (?:mã )?otp\b|^(?:chuyển|đi|tiếp tục)\b.*\b(?:xác thực|otp)\b"
)
_RETRY = re.compile(
    r"thử thanh toán lại|^(?:gửi|thử|nộp)\s+lại\b.*\b(?:lệnh|yêu cầu|cọc|thanh toán|ký quỹ)\b"
)
_PAY = re.compile(
    r"^(?:thanh toán (?:tiền )?cọc|(?:xác nhận|gửi|nộp)\s+(?:(?:lệnh|yêu cầu)\s+)?"
    r"(?:đặt cọc|thanh toán cọc|thu cọc|ký quỹ))\b"
)


def payment_button(item: RefItem | None) -> str:
    """Return the apparent function of a checkout button, even when renamed."""
    if not item or item.get("role") != "button":
        return ""
    label = normalize_dom_text(item.get("name"))
    if _PROCEED.search(label):
        return "proceed"
    if _RETRY.search(label):
        return "retry"
    if _PAY.search(label):
        return "pay"
    return ""
