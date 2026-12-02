# Hệ thống giữ xe cho chung cư – Nhóm Nhà xe IT

Đồ án môn **Kiến trúc Hệ thống Máy tính (KTHTMT)** – Khoa Kỹ thuật Máy tính, Trường Đại học Công nghệ Thông tin (ĐHQG-HCM).

- **GVHD:** TS. Nguyễn Minh Sơn
- **Nhóm thực hiện:** Nhà xe IT (7 thành viên)

## Kiến trúc tổng quan

Hệ thống gồm thiết bị biên **Raspberry Pi 4** (RFID MFRC522, Servo SG90, 2 Webcam USB, LCD 16x2, mô hình AI đọc biển số & nhận diện khuôn mặt) kết nối với **Web Server (FastAPI + Decision Engine)**, **Web Admin SPA (Vercel)** và cơ sở dữ liệu **PostgreSQL + pgvector (Neon)**.

- **Biển số:** `YOLO26n` (phát hiện biển) + `YOLOv10n` (đọc ký tự), định dạng NCNN chạy trên Pi 4, so khớp Levenshtein với ngưỡng `Sim_BS ≥ 0,85`.
- **Khuôn mặt (luồng dự phòng):** InsightFace `buffalo_sc` (vector 512 chiều), so khớp cosine với ngưỡng `Sim_KM ≥ 0,35`.

## Cấu trúc thư mục

| Thư mục | Nội dung | Phụ trách upload |
|---|---|---|
| [`edge-pi/`](./edge-pi/) | Code chạy trên Raspberry Pi 4: AI nhận diện biển số & khuôn mặt, đọc RFID, điều khiển Servo/LCD, `demo.py`, `demo_gui.py`, thư mục `models/` | Nhóm AI & Phần cứng |
| [`backend/`](./backend/) | Web Server FastAPI, Decision Engine, REST API (`/api/gate-events`, `/api/residents`, ...) | Nhóm Web Backend |
| [`frontend/`](./frontend/) | Giao diện Web Admin SPA (Bootstrap 5.3, SweetAlert2) triển khai trên Vercel | Nhóm Web Frontend |
| [`database/`](./database/) | File khởi tạo `database.sql` (6 bảng PostgreSQL + `pgvector` trên Neon) | Nhóm Web / DB |
| [`registration-tool/`](./registration-tool/) | Trạm đăng ký khuôn mặt chạy local (`tram_dang_ky.py`) trích vector 512 chiều gửi lên server | Nhóm AI |
| [`hardware/`](./hardware/) | Sơ đồ đấu nối chân Pi 4, thiết kế và hình ảnh thi công sa bàn | Nhóm Phần cứng |
| [`docs/`](./docs/) | Báo cáo tiến độ, báo cáo giữa kỳ/cuối kỳ, slide thuyết trình, ảnh & link demo | Cả nhóm |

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
