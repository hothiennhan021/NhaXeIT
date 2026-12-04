# Backend – FastAPI & Decision Engine

Đặt mã nguồn Web Server (FastAPI, Pydantic, Decision Engine, các endpoint `/api/*`) vào thư mục này.

## Biến môi trường
Xem mẫu tại `.env.example`:
- `DATABASE_URL`: chuỗi kết nối Neon dạng pooled (`-pooler`).
- `ADMIN_KEY`: khóa xác thực Web Admin & Registration Tool (`X-Admin-Key`).
- `DEVICE_API_KEY`: khóa xác thực thiết bị biên Raspberry Pi (`X-Api-Key`).
- `FACE_THRESHOLD`: ngưỡng `Sim_KM` (%) mặc định `35.0` (theo mục 4.4.1 báo cáo).
- `DB_POOL_MAX`: số kết nối tối đa trong pool (mặc định `5`).
- `DB_POOL_MIN=1` (mặc định): số kết nối mở sẵn khi pool khởi tạo. Mỗi instance serverless thường chỉ xử lý 1 request mỗi lúc nên mở sẵn 1 kết nối là đủ; tăng lên thì request đầu tiên của instance mới phải chờ mở tuần tự nhiều kết nối TLS tới Neon. Pool vẫn tự mở thêm tới `DB_POOL_MAX` khi có request đồng thời.
- `DB_POOL_WAIT_S=5` đặt thời gian chờ tối đa tính bằng giây khi tất cả kết nối trong pool đang bận (mặc định `5`).
- `DB_IDLE_RECYCLE_S`: thời gian tái tạo kết nối nhàn rỗi tính bằng giây (mặc định `240`).

## Điều kiện trước khi triển khai

Với cơ sở dữ liệu Neon hiện có, chạy [migration `database/migrate_002_indexes.sql`](../database/migrate_002_indexes.sql) trên cơ sở dữ liệu mà backend sử dụng trước khi triển khai `backend/app.py` đã cập nhật. Migration tạo các chỉ mục cho tra cứu thẻ theo `UPPER(TRIM(uid_rfid))` và tra cứu vector khuôn mặt theo `face_embeddings(user_id)`.

Trước khi triển khai `backend/app.py` đã cập nhật, kiểm tra các UID RFID cũ trên cùng cơ sở dữ liệu. Truy vấn đầu liệt kê các UID khác với dạng chuẩn hóa. Truy vấn thứ hai phát hiện các UID trùng nhau sau khi bỏ khoảng trắng ở hai đầu và chuyển thành chữ hoa.

```sql
SELECT card_id, uid_rfid FROM cards WHERE uid_rfid <> UPPER(TRIM(uid_rfid));
SELECT UPPER(TRIM(uid_rfid)) AS uid_norm, COUNT(*) FROM cards GROUP BY 1 HAVING COUNT(*) > 1;
```

Xử lý mọi trường hợp trùng UID do khác biệt chữ hoa, chữ thường hoặc khoảng trắng trước khi triển khai. Chạy lại truy vấn thứ hai để xác nhận kết quả rỗng.

## Tối ưu độ trễ khi deploy Vercel + Neon
- **Đặt cùng region:** Vào Vercel → *Project Settings → Functions → Region*, chọn cùng khu vực với Neon (ví dụ **`sin1`** Singapore nếu Neon đặt ở **`aws-ap-southeast-1`**). Nếu để mặc định `iad1` (Mỹ), mỗi lượt truy vấn DB phải đi vòng qua Thái Bình Dương gây trễ thêm ~150–250 ms/round-trip.
- **Dùng connection string có `-pooler`** của Neon.
- **Neon auto-suspend:** Sau 5 phút không có truy cập, Neon free tier tự tạm ngủ; lượt đầu tiên sau đó chậm thêm ~0,75 s trong app (đo 04/12/2026: `Server-Timing` 750 ms so với ~5 ms khi ấm). Trạm Pi (`edge-pi/chiu_loi.py`) gọi `GET /api/ping-db` (cần `X-Api-Key`, chạy `SELECT 1`) mỗi 60 s trong lúc còn xe ra vào để Neon và pool luôn ấm; khi ấm, `/api/gate-events` chỉ còn 3–4 round-trip DB cùng region (gồm `BEGIN` ngầm của `psycopg2`, 1 truy vấn đọc gộp, 1 truy vấn ghi gộp và `COMMIT`), xem qua header `Server-Timing: app;dur=...`.

> **Lưu ý:** Không commit file `.env` chứa `DATABASE_URL`, `ADMIN_KEY`, `DEVICE_API_KEY`. Chỉ commit `.env.example`.
