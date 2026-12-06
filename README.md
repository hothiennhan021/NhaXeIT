# Hệ thống giữ xe cho chung cư – Nhóm Nhà xe IT

Đồ án môn **Kiến trúc Hệ thống Máy tính (KTHTMT)** – Khoa Kỹ thuật Máy tính, Trường Đại học Công nghệ Thông tin (ĐHQG-HCM).

- **GVHD:** TS. Nguyễn Minh Sơn
- **Nhóm thực hiện:** Nhà xe IT (7 thành viên)

## Kiến trúc tổng quan (Release V2)

Hệ thống gồm trạm biên **Raspberry Pi 4 Model B** (SoC Broadcom BCM2711, đầu đọc RFID MFRC522 qua SPI0, Servo SG90 qua GPIO18 nguồn rời, 2 Webcam USB Logitech C270, giao diện trạm `tram_gui.py` qua VNC/HDMI thay màn hình LCD vật lý) kết nối với **Web Server FastAPI** và **Web Admin SPA** triển khai trên Vercel (`sin1`) cùng cơ sở dữ liệu **PostgreSQL + pgvector** trên Neon.

- **Biển số (luồng chính):** `YOLO26n` (phát hiện biển) + `YOLOv10n` (đọc ký tự, hỗ trợ tự nhận `imgsz=320/416/640`), định dạng NCNN chạy trên CPU ARM Cortex-A72, so khớp khoảng cách chỉnh sửa **Levenshtein** đồng nhất giữa Edge và Cloud với ngưỡng `Sim_BS ≥ 85%`.
- **Khuôn mặt (luồng dự phòng):** InsightFace `buffalo_sc` (vector đặc trưng 512 chiều), so khớp độ tương đồng **Cosine** với ngưỡng `Sim_KM ≥ 35%` (`0,35`).
- **Tối ưu hiệu năng & OS nhúng (V2):** Đọc trước suy đoán biển số (`Speculative Pre-read`) khi xe tiến vào vùng nhìn camera, song song hóa 2+2 luồng AI trên 4 nhân Cortex-A72, lưu vòng đệm ảnh tạm trên `RAMDISK` (`/dev/shm` `tmpfs`) chống mòn thẻ nhớ microSD NAND Flash, nhường ưu tiên đường truyền khi xả hàng đợi Offline và giám sát tiến trình qua `systemd` + phần cứng Watchdog `bcm2835_wdt`.
- **Chịu lỗi khép kín & Đồng bộ biên (V2):** Tự động đồng bộ bộ nhớ đệm cư dân/thẻ khóa/vector 512-D từ Neon xuống trạm biên qua `ETag` (`HTTP 304`), dư thừa không gian chéo giữa 2 webcam, tự phục hồi nóng camera (`0,4 s`) và đẩy trực tiếp chỉ số `MTTF`, `MTTR`, `Availability (%)`, `% exe time` cùng cảnh báo hậu kiểm lên Web Admin.

## Cấu trúc thư mục

| Thư mục | Nội dung | Phụ trách upload |
|---|---|---|
| [`edge-pi/`](./edge-pi/) | Mã nguồn trạm biên Raspberry Pi 4: `tram_gui.py`, `tram.py`, `main_edge.py`, `chiu_loi.py`, AI biển số & khuôn mặt, đóng gói `systemd`/Watchdog (`deploy/`), bộ kiểm chứng `tools/danh_gia_v2.py` | Nhóm AI & Phần cứng |
| [`backend/`](./backend/) | Web Server FastAPI, Decision Engine đồng nhất Levenshtein, đồng bộ `Edge Cache` (`ETag`), `Telemetry` chịu lỗi và quản lý thẻ/xe (`/api/*`) | Nhóm Web Backend |
| [`frontend/`](./frontend/) | Giao diện Web Admin SPA (Bootstrap 5.3, SweetAlert2): thống kê, đăng ký, khóa/mở thẻ, gỡ xe kẹt và giám sát độ tin cậy trạm biên | Nhóm Web Frontend |
| [`database/`](./database/) | Lược đồ `init_parking_db.sql` (8 bảng PostgreSQL + `pgvector` trên Neon) và các bản migration chỉ mục/telemetry | Nhóm Web / DB |
| [`registration-tool/`](./registration-tool/) | Trạm đăng ký khuôn mặt chạy cục bộ (`tram_dang_ky.py`, `web_ui.py`) trích xuất vector 512 chiều gửi lên server | Nhóm AI |
| [`hardware/`](./hardware/) | Sơ đồ đấu nối chân Pi 4 (Header J8, nguồn rời Servo, SPI0, 2 Webcam USB) và hình ảnh thi công sa bàn | Nhóm Phần cứng |
| [`docs/`](./docs/) | Báo cáo tiến độ, báo cáo kiến trúc nâng cấp [`BAO_CAO_NANG_CAP_V2.md`](./docs/BAO_CAO_NANG_CAP_V2.md), sổ tay phần việc & trình bày cuối kỳ của Nhân ([`PHAN_CONG_VA_TRINH_BAY_HO_THIEN_NHAN.md`](./docs/PHAN_CONG_VA_TRINH_BAY_HO_THIEN_NHAN.md)), hướng dẫn nạp Pi [`Huong_Dan_Nap_Code_Raspberry_Pi_V2.pdf`](./Huong_Dan_Nap_Code_Raspberry_Pi_V2.pdf) | Cả nhóm (AI & Kiến trúc V2: Hồ Thiện Nhân) |

## Hướng dẫn thành viên đẩy code lên repo

```bash
# 1. Clone repo về máy
git clone https://github.com/hothiennhan021/NhaXeIT.git
cd NhaXeIT

# 2. Tạo nhánh riêng cho phần mình làm (khuyên dùng)
git checkout -b feat/<ten-phan-viec>

# 3. Chép code vào đúng thư mục rồi commit & push
git add .
git commit -m "Add <mô tả ngắn>"
git push -u origin feat/<ten-phan-viec>
```

> **Lưu ý bảo mật (Repo Public):** Tuyệt đối **không** commit file `.env`, chuỗi kết nối `DATABASE_URL` (chứa mật khẩu Neon), `ADMIN_KEY`, `DEVICE_API_KEY` hay API key Roboflow. Hãy dùng `.env.example` để mô tả tên biến môi trường.
