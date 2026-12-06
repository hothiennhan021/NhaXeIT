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

-- Nâng cấp an toàn idx_cards_uid_upper và idx_vehicles_plate_norm lên UNIQUE INDEX nếu dữ liệu hiện hữu không trùng
DROP INDEX IF EXISTS idx_face_embeddings_hnsw;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM cards GROUP BY UPPER(TRIM(uid_rfid)) HAVING COUNT(*) > 1
    ) THEN
        DROP INDEX IF EXISTS idx_cards_uid_upper;
        CREATE UNIQUE INDEX idx_cards_uid_upper ON cards(UPPER(TRIM(uid_rfid)));
    ELSE
        RAISE NOTICE 'Phát hiện UID trùng chuẩn hóa trong cards -> giữ index thường để đối soát thủ công';
        CREATE INDEX IF NOT EXISTS idx_cards_uid_upper ON cards(UPPER(TRIM(uid_rfid)));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM vehicles GROUP BY REGEXP_REPLACE(UPPER(plate_number), '[^A-Z0-9]', '', 'g') HAVING COUNT(*) > 1
    ) THEN
        DROP INDEX IF EXISTS idx_vehicles_plate_norm;
        CREATE UNIQUE INDEX idx_vehicles_plate_norm ON vehicles(REGEXP_REPLACE(UPPER(plate_number), '[^A-Z0-9]', '', 'g'));
    ELSE
        RAISE NOTICE 'Phát hiện biển số trùng chuẩn hóa trong vehicles -> giữ index thường để đối soát thủ công';
        CREATE INDEX IF NOT EXISTS idx_vehicles_plate_norm ON vehicles(REGEXP_REPLACE(UPPER(plate_number), '[^A-Z0-9]', '', 'g'));
    END IF;
END $$;
