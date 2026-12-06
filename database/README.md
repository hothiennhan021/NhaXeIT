# Database – PostgreSQL + pgvector (Neon)

Thư mục này chứa lược đồ cơ sở dữ liệu quan hệ và tìm kiếm vector cho hệ thống bãi giữ xe trên Neon Serverless PostgreSQL:

- [`init_parking_db.sql`](./init_parking_db.sql): Khởi tạo extension `pgvector`, 8 bảng dữ liệu (`users`, `cards`, `vehicles`, `face_embeddings`, `gates`, `parking_logs`, `scan_buffer`, `edge_telemetry`), chỉ mục duy nhất chuẩn hóa cho UID thẻ và biển số xe cùng các chỉ mục khóa ngoại trên đường truy vấn nóng.
- [`migrate_002_indexes.sql`](./migrate_002_indexes.sql): Bổ sung chỉ mục tra cứu nhanh theo `UPPER(TRIM(uid_rfid))` và các cột khóa ngoại cho CSDL đã tạo từ bản đầu.
- [`migrate_003_v2_telemetry.sql`](./migrate_003_v2_telemetry.sql): Tạo bảng `edge_telemetry` lưu trạng thái sức khỏe phần cứng, `MTTF`, `MTTR`, `Availability (%)`, cảnh báo hậu kiểm từ trạm biên và nâng cấp an toàn chỉ mục chuẩn hóa không trùng cho thẻ/biển số.

> **Lưu ý bảo mật:** Không lưu chuỗi kết nối `DATABASE_URL` hoặc mật khẩu Neon trong thư mục này.
