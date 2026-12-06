# Frontend – Giao diện Web Quản trị (SPA)

Giao diện quản trị một trang [`index.html`](./index.html) viết bằng HTML5, Bootstrap 5.3 và SweetAlert2, triển khai trực tiếp trên Vercel cùng cụm API FastAPI (`X-Admin-Key` lưu trong `sessionStorage`).

## Các chức năng chính (Release V2)

1. **Bảng điều khiển & Giám sát Độ tin cậy Trạm biên:**
   - Thống kê trực quan tổng cư dân, thẻ hoạt động / thẻ đang khóa, xe đang trong bãi và lượt vào/ra trong ngày.
   - Bảng **Giám Sát Trạm Biên & Độ Tin Cậy Hệ Thống (V2)** hiển thị trạng thái cổng (`ONLINE`, `CHẠY SUY GIẢM`, `NGHỈ TIẾT KIỆM DB (IDLE)`, `OFFLINE`, `MẤT TÍN HIỆU`), sức khỏe 2 camera + RFID RC522 + Servo barrier, độ sâu hàng đợi Offline, `Availability (%)`, `MTTF`, `MTTR`, phân rã `% exe time` từng khâu AI/mạng và danh sách cảnh báo hậu kiểm sau đồng bộ Offline (tự ngưng poll nền khi toàn bộ cổng ở chế độ `IDLE`).
2. **Đăng ký giữ xe 1 bước:** Nhập thông tin cư dân, mã UID thẻ RFID, biển số xe và nạp tối đa 5 vector khuôn mặt 512 chiều (từ tệp `.json`/`.txt` xuất bởi `registration-tool/`).
3. **Quản lý Cư dân, Khóa thẻ & Gỡ xe kẹt:**
   - Nút `🔒 Khóa / 🔓 Mở` cập nhật tức thì trạng thái thẻ (`active` / `locked`) qua `PATCH /api/cards/{id}/status` mà vẫn giữ nguyên toàn bộ lịch sử ra vào.
   - Nút `⇄ Vị trí` đảo cờ `is_inside` qua `PATCH /api/vehicles/{id}/inside-state` khi cần gỡ lỗi kẹt lượt vào/ra.
   - Chỉnh sửa hồ sơ hoặc hủy đăng ký cư dân.
4. **Nhật ký Xe Ra Vào:** Tra cứu chi tiết thời gian, cổng, cư dân, biển số đọc được, độ tương đồng biển số (`Sim_BS %`), độ tương đồng khuôn mặt (`Sim_KM %`), kết quả đóng/mở cổng và lý do.
