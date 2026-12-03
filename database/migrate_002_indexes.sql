-- Migration 002: Thêm index cho các cột khóa ngoại trên đường truy vấn nóng
-- Giữ nguyên idx_face_embeddings_hnsw
CREATE INDEX IF NOT EXISTS idx_face_embeddings_user ON face_embeddings(user_id);
CREATE INDEX IF NOT EXISTS idx_cards_user ON cards(user_id);
CREATE INDEX IF NOT EXISTS idx_vehicles_card ON vehicles(card_id);
CREATE INDEX IF NOT EXISTS idx_vehicles_user ON vehicles(user_id);
CREATE INDEX IF NOT EXISTS idx_cards_uid_upper ON cards(UPPER(TRIM(uid_rfid)));
