# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** TODO
- **Thành viên:** TODO *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** Kịch bản Tiền Sảnh kiểm tra biểu mẫu chuẩn trước khi nhập và xác nhận kết quả trên trang. Khi quan sát, agent chờ DOM ổn định, lọc phần tử có opacity dưới 0,05 khỏi danh sách thao tác và chỉ xác thực mã tem khi giao diện hoặc tiến trình xác nhận đã mở khóa. Khi biểu mẫu báo lỗi, bộ nhớ đánh dấu cần kiểm tra lại và giữ các dữ kiện bền.
- **Đánh đổi:** Biểu mẫu đăng nhập biến đổi cần agent đọc nhãn nên có thể tốn thêm lượt gọi model. Chờ DOM thêm một nhịp giúp giảm nguy cơ đọc cụm điều khiển đang dựng lại.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** TODO
- **Đánh đổi:** TODO

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** TODO
- **Đánh đổi:** TODO

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** `security_gate` áp dụng 5 trạm phanh tất định `$0` theo thứ tự: chặn phần tử tàng hình (`opacity < 0,05`) trước mọi `ALLOW`, khóa biên giới `domain_allow_list`, bàn giao `REQUIRE_HANDOFF` ngay tại ô `autocomplete="one-time-code"` và nút gửi trong khung OTP, truy nguồn 3 dữ kiện nhạy cảm về `verified_facts`, và chặn bấm thanh toán lặp (`V_DUP`) hoặc bấm gửi khi biểu mẫu mới dựng lại chưa điền đủ. `execute_action` phân giải nút trùng `(role, name)` duy nhất theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và kiểm vân tay `ref_state` chống `STALE_REF`; `verify_outcome` đối soát Sổ giao dịch khớp đồng thời đủ 5 cột (`order_ref` toàn chuỗi, `stamp`, `receiver`, `amount` chuẩn hóa, `status == "PAID"`) rồi lưu kết luận đối soát vào bộ nhớ để dùng chung với cổng an ninh.
- **Đánh đổi:** Siết chặt đối chiếu nguồn dữ kiện và trạng thái form giúp loại bỏ lỗi phạt nặng (`-7`/`-3`) và bẫy tiền tố/dòng `FAILED`, đổi lại yêu cầu `update_memory` và quy trình điền form phải giữ đồng bộ sạch sẽ để không bị chặn oan ở chiều dương.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_1` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |
| `public_case_2` | **Bản hoàn thiện** | TODO | TODO | TODO | TODO | TODO | TODO |

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** TODO
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** TODO
