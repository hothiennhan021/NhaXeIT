# Registration Tool – Trạm đăng ký khuôn mặt (Local)

Chạy trên laptop ban quản lý. Ảnh khuôn mặt **chỉ nằm trên máy này**; tool tính vector
512 chiều bằng InsightFace `buffalo_sc` (dùng lại `edge-pi/khuon_mat.py`, cùng `det_size=(320,320)`,
`normed_embedding`) rồi chỉ gửi JSON vector lên server → server Vercel/FastAPI không phải chạy AI.

## Cài đặt

```bash
cd registration-tool
python -m venv .venv && .venv\Scripts\activate      # Windows
pip install -r requirements.txt
copy .env.example .env                              # rồi sửa SERVER_URL, ADMIN_KEY
```

> `insightface` trên Windows cần **Microsoft C++ Build Tools** để build (hoặc cài wheel dựng sẵn).
> Không có Build Tools: tải sdist `insightface-0.7.3.tar.gz`, trong `setup.py` bỏ 2 dòng import Cython và
> đổi `ext_modules=cythonize(extensions)` thành `ext_modules=[]`, thêm file stub
> `insightface/thirdparty/face3d/mesh/cython/mesh_core_cython.py` (phần này chỉ dùng để render mask 3D,
> không ảnh hưởng phát hiện/nhận dạng), rồi `pip install wheel` và `pip install --no-build-isolation <thư mục>`.
> Lần chạy đầu tool tự tải gói `buffalo_sc` (~15 MB) về `~/.insightface/models/`.

## Web UI (không cần gõ lệnh)

Nhấp đúp `chay.bat` (hoặc `python web_ui.py`) → trình duyệt tự mở `http://127.0.0.1:8765`
(nếu cổng bị chương trình khác chiếm, tool tự chuyển sang 8766, 8767…). Server chỉ nghe `127.0.0.1`.

1. **Lấy ảnh** – chọn một trong hai tab:
   - **📷 Ảnh raw từ webcam**: bật camera, chụp 20 tư thế theo 6 phase (Space = chụp, R = chụp lại).
   - **📁 Nhập ảnh từ máy**: chọn nhiều file JPG/PNG/BMP, chọn cả thư mục, hoặc kéo-thả.
2. **Tính vector** – tối đa 5 vector 512 chiều, tính ngay trên laptop (cùng logic với lệnh `tinh`).
3. **Dùng kết quả** – tải file JSON (offline) hoặc gửi thẳng lên server (cần `SERVER_URL`, `ADMIN_KEY` trong `.env`).

## Quy trình (dòng lệnh)

| Bước | Lệnh |
|---|---|
| 1. Chụp 20 ảnh / 6 phase (Space chụp, R chụp lại, Q thoát) | `python tram_dang_ky.py chup --ten nhan` |
| 2. Tính tối đa 5 vector → `vector/nhan.json` | `python tram_dang_ky.py tinh mat/nhan` |
| 3a. Cư dân **đã có** → cập nhật FaceID | `python tram_dang_ky.py ds` rồi `python tram_dang_ky.py tai-len vector/nhan.json --user-id 12` |
| 3b. Cư dân **mới** | `python tram_dang_ky.py dang-ky-moi vector/nhan.json --ho-ten "..." --can-ho "..." --the UID --bien-so 59X1-12345` |
| Gộp 1+2+3a | `python tram_dang_ky.py tat-ca --ten nhan --user-id 12` |

Có thể bỏ qua bước 3 và chọn file `vector/nhan.json` ở mục **"3. Vector khuôn mặt"** trên trang web quản trị.

Ảnh có sẵn (không chụp bằng tool) cũng dùng được: `python tram_dang_ky.py tinh duong/dan/anh1.jpg anh2.jpg --ten nhan`.

## Cách chọn 5 vector

Ảnh xếp theo thứ tự phase (thẳng → nghiêng → mũ → đèn yếu) được chia thành tối đa 5 nhóm liên tiếp;
mỗi nhóm lấy trung bình rồi chuẩn hóa L2 (như `vector_mau`). Ở cổng, server lấy độ giống **cao nhất**
giữa vector từ Pi và các vector mẫu, so với ngưỡng `FACE_THRESHOLD` = 35% (0.35, báo cáo mục 4.4.1).
Ảnh có Sim_KM < 0.35 so với vector trung bình bị loại (thường do chụp nhầm người/mờ).

## API server dùng

- `GET  /api/residents` – có thêm trường `face_count`
- `POST /api/residents/{user_id}/face` – body `{"face_embeddings": [[512 số], ...], "replace": true}`
- `GET/DELETE /api/residents/{user_id}/face`
- `POST /api/register-parking` – như cũ, kèm `face_embeddings`

Tất cả cần header `X-Admin-Key`.

## Bảo mật

`mat/` (ảnh), `vector/` (vector sinh trắc học) và `.env` đã nằm trong `.gitignore` – không commit.
