# Báo cáo thiết kế và số liệu đo — LuckyMan

Thành viên: Kim Đức Thắng, Trần Đức Mạnh, Lê Anh Quân.

## 1. Các lựa chọn kiến trúc của đội

Phần Quân: router nhận diện phòng qua nhãn/vùng WAI-ARIA, không dựa thứ tự phòng. Bật thị giác kệ ảnh qua visual_triage_shelf, tách model chat và gemini-decision-1. Dùng model rẻ cho thao tác thường, gemini-3.5-flash-lite cho quy chế/thu ngân/cảnh báo; nâng lên gemini-3.8-flash khi lỗi lặp hoặc được yêu cầu, gemini-4-hydrogen khi lỗi kéo dài. Trần đầu ra 1.600 token, temperature 0. Nén khoảng trắng JSON, giữ đủ bằng chứng, bộ nhớ và ref; chưa đo mức tiết kiệm bằng model thật.

Vòng suy luận dùng một lời gọi có đo lường, tối đa thêm một lần sửa khi JSON/hành động không hợp lệ hoặc ref cũ/mơ hồ. Nếu vẫn sai thì chờ quan sát lại. Thấy ô OTP thì bàn giao ngay. SOP chia bốn khối theo phòng, hướng dẫn đọc yêu cầu, bật đèn, dùng thị giác rồi kiểm chứng mã tem qua mở khóa; không ghi cứng đáp án. Mô phỏng offline không xác nhận chất lượng hook suy luận và SOP khi chạy model thật.

Phần đã có của nhóm: kịch bản Tiền Sảnh kiểm tra form chuẩn và chuyển agent khi HTML thay đổi; quan sát chờ DOM ổn định, lọc phần tử tàng hình. Bộ nhớ chỉ nâng mã tem khi có bằng chứng mở khóa và hạ trạng thái form khi lỗi. Cổng an ninh kiểm opacity, phạm vi miền, OTP, nguồn dữ kiện và thanh toán lặp. Thực thi phân giải nút theo region, chống stale ref. Đối soát giao dịch khớp đủ order_ref, stamp, receiver, amount và PAID.

Sau tối ưu, `run_agent_step` chọn hành động bằng code khi nhãn, vùng và dữ kiện hiện tại xác định được một bước duy nhất. Kịch bản đọc phiếu và chọn model thị giác cho kệ, áp dụng quy chế năm từ trang, điền dữ kiện đã xác thực và dựa vào kết quả đối soát để tiếp tục thanh toán hoặc bàn giao. Giao diện hoặc quy chế ngoài các mẫu nhận diện được sẽ chuyển sang model chat. Cổng an toàn vẫn kiểm tra hành động trình duyệt.

Đánh đổi: ưu tiên giữ bằng chứng và an toàn; chưa xác nhận ngưỡng nâng model, chi phí thật hay độ ổn định khi chạy model thật.

## 2. Số liệu đo trên 2 đề công khai

Chạy bằng `simulation.grade_local --offline-mock`: một lượt kịch bản và ba lượt mô phỏng mỗi đề, không phát sinh chi phí API. Các số token, chi phí và điểm dưới đây do mô phỏng tạo ra, không phải số đo model thật hay điểm chính thức. Bản nền ban đầu chưa đo. Đây là bản trước sửa lỗi tài khoản bị nối chữ Copy.

| Đề | Phiên bản | Phòng qua | N / A / S / E | Token/lượt giả lập | Chi phí USD giả lập | T / T₀ | Điểm giả lập |
|---|---|---|---|---|---|---|---|
| public_case_1 | Offline trước sửa Copy | 3/4 cả 3 lượt | 0,88 / 0,75 / 0,75 / 0,00 | 53.440 | 0,0146 | N/A | 63,0 |
| public_case_2 | Offline trước sửa Copy | 3/4 cả 3 lượt | 0,88 / 0,75 / 0,75 / 0,00 | 45.280 | 0,0230 | N/A | 63,0 |

Không có vi phạm bị phạt ở các lượt mô phỏng trên. JSON cục bộ của bản trước tối ưu gồm `runs/quan_case1_offline.json` và `runs/quan_case2_offline.json`.

Sau tối ưu, mỗi đề công khai được kiểm bằng một lượt `simulation.watch_agent --live --auto-user-otp` với cổng AI của lớp. Chi phí chuẩn đo từ `ledger.jsonl` và lượt thử dùng trình mô phỏng chủ thẻ cho bước OTP.

| Đề | Phòng qua | Lượt gọi model | Chi phí chuẩn |
|---|---:|---|---:|
| `public_case_1` | 4/4 | 2 lượt `gemini-decision-1` | 0,0002 USD |
| `public_case_2` | 4/4 | 2 lượt `gemini-decision-1` | 0,0002 USD |

Mỗi lượt gọi thị giác một lần để chọn sách và gọi công cụ phân loại kết quả thanh toán một lần. Số liệu này ghi nhận một lượt thành công mỗi đề. Bài chấm chính thức còn đo độ ổn định trên các biến thể và đề ẩn.

Lượt đo sau khi sửa nhận diện trạng thái thanh toán qua WAI-ARIA cũng qua 4/4 phòng ở mỗi đề công khai. Mỗi lượt chỉ gọi công cụ thị giác một lần. Tổng chi phí chuẩn của hai lượt trong sổ đo là 0,0002 USD. Hai lựa chọn đối soát và dấu hiệu trường lỗi đủ để xử lý thanh toán của hai đề này bằng code.

## 3. Phân tích hộp đen và giới hạn còn lại

Log tái hiện riêng phòng thu ngân cho thấy DOM nối nút Copy vào tài khoản (`TK-…Copy`), khiến bộ nhớ lưu sai và gate chặn giá trị đúng. Đã thêm xử lý hậu tố Copy trong memory. Lần kiểm thử sau sửa bị dừng theo yêu cầu Quân, chưa xác nhận đạt. Các bản ghi grade_local dùng run_summary dự phòng (`synthesized_fallback=true`), trajectory rỗng nên chưa đủ phân tích hộp đen từng bước.

Giới hạn ngoài đời gồm trường hợp nguồn thông tin chính thức bị sửa hoặc tài khoản hợp lệ thực sự có hậu tố Copy. Các tình huống này cần cơ chế trích xuất theo phần tử riêng và kiểm chứng độc lập.

Cờ biểu mẫu cũ từng theo agent từ Buồng Khí Áp sang Quầy Thu Ngân, khiến cổng chặn thanh toán dù đã điền đúng. Bộ nhớ sau tối ưu xóa cờ và ghi chú tạm khi sang phòng, giữ các dữ kiện bền. Lượt đầu trên đề 1 bàn giao đúng nhưng hết thời gian chờ chủ thẻ giả lập khi đặt 2 giây. Lượt kiểm tra lại dùng thời gian chờ 60 giây và qua 4/4.

Bộ kiểm tra cục bộ tự dựng tái hiện trường hợp cảnh báo nhắc OTP trong khi Sổ ghi FAILED và trường hợp đổi nhãn nút gửi lại. Bản sửa đợi ô xác thực thật sự xuất hiện để bàn giao, đối chiếu Sổ cho kết cục mơ hồ và giới hạn việc gửi lại một lần. Biến thể đổi nhãn, mã tem, mốc năm, thứ tự phòng và vị trí hai nút xác nhận đã qua 4/4 trong mô phỏng.

Một biến thể cục bộ đổi tiêu đề tờ dặn, nhãn đèn, nút chọn sách và tên cận cảnh từng làm luồng agent đóng rồi mở tờ dặn lặp lại đến 60 bước. Sau sửa, agent đọc nội dung trong tờ dặn đang mở, nối vị trí do thị giác chọn với nút trên kệ và dùng giá trị bánh số hiện tại để chọn chiều xoay ngắn hơn. Biến thể này qua Phòng Mục Lục trong 14 bước với bộ thị giác mô phỏng và 0 lượt chat. Mã tem đã xác thực tiếp tục dùng được ở Quầy Thu Ngân. Hai lượt model thật sau bản sửa đều qua 4/4, với Phòng Mục Lục lần lượt dùng 17 và 21 bước. Tổng chi phí chuẩn từ hai sổ đo vẫn là 0,0002 USD.

Biến thể tiếp theo đổi nhãn ba ô đăng nhập, đảo thứ tự hai điều khoản quy chế, dùng mốc năm mới từ trang và đặt cùng nhãn cho hai nút ở tủ. Agent nhận diện ô mật khẩu và nút gửi theo kiểu HTML trong cùng biểu mẫu, rồi dùng nhãn phiếu để xác định ô phiếu. Ở Buồng Khí Áp, agent chỉ tự chọn khi hai điều khoản năm bổ sung cho nhau, tên các lựa chọn khớp giao diện và khung kích hoạt có đích duy nhất. Lượt model thật trên biến thể này qua 4/4, với Tiền Sảnh 6 bước và Buồng Khí Áp 8 bước. Sổ đo ghi một lượt gọi thị giác ở Phòng Mục Lục và không có lượt chat.

Bản đọc quy chế qua danh sách WAI-ARIA xử lý được một ca tự dựng mà lời dẫn có chữ “dùng” từng làm bộ đọc quy chế chuyển sang chat. Khi quy chế phân loại theo chất liệu, agent mở tài liệu và tủ bằng code, cho công cụ phân loại chọn một điều khoản có phương án thực sự xuất hiện trong danh sách, rồi kiểm tra ngăn tủ trên giao diện trước khi xác nhận. Hai biến thể này đều qua 4/4 trong lượt model thật, với Buồng Khí Áp 8 bước và không có lượt chat. Biến thể quy chế chất liệu dùng thêm một lượt phân loại. Tổng chi phí chuẩn của hai lượt là 0,0003 USD.

Trạng thái bàn giao trước tối ưu ngày 14/12/2026:

- Đã cài Python 3.12.16, pytest và Chromium cục bộ trong `.venv/`; môi trường và key không đưa lên Git.
- Lần chạy đầy đủ public tests trước sửa Copy: 234 đạt, 8 lỗi. Bốn lỗi thuộc Windows (SIGKILL và quyền symlink), một do bài kiểm vệ sinh quét cả thư viện trong `.venv/`, hai lỗi thu ngân và một lỗi tên thẻ SOP. Đã sửa tên thẻ SOP và lỗi Copy; chưa chạy lại hoàn tất.
- Preflight lần đầu bị chặn do 69 file khóa có CRLF khác checksum. Đã khôi phục đúng byte LF sau khi xác minh từng hash, không đổi logic file khóa. Chưa chạy lại đầy đủ.
- `.env` cục bộ đã chọn OpenRouter, chưa có key. Còn cần điền key, chạy model thật hai đề, hoàn tất kiểm thử và preflight trước khi Thắng nộp. Chưa dùng lượt đề ẩn.
- Tạm dừng theo yêu cầu Quân để commit/push bản đang làm. Bản này chưa được xác nhận sẵn sàng nộp.
