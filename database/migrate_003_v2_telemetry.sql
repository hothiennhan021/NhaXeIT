-- Migration 003 (Release V2): Bảng lưu trạng thái chịu lỗi, MTTF/MTTR/Availability và cảnh báo hậu kiểm từ trạm biên
-- Lưu ý: backend/app.py cũng tự khởi tạo bảng này (CREATE TABLE IF NOT EXISTS) khi nhận nhịp tim đầu tiên.
CREATE TABLE IF NOT EXISTS edge_telemetry (
    gate_id INT PRIMARY KEY,
    updated_at DOUBLE PRECISION NOT NULL,
    online_mode VARCHAR(20) NOT NULL DEFAULT 'ONLINE',
    queue_depth INT NOT NULL DEFAULT 0,
    masked_faults INT NOT NULL DEFAULT 0,
    failures INT NOT NULL DEFAULT 0,
    mttf_s DOUBLE PRECISION,
    mttr_s DOUBLE PRECISION,
    availability_pct DOUBLE PRECISION,
    service_availability_pct DOUBLE PRECISION,
    detail_json TEXT
);
