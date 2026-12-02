# Bộ file phần AI nạp kit – Nhà xe IT (Hồ Thiện Nhân)

Chạy trên Raspberry Pi 4, thư mục `~/nhaxe`.

## Có trong gói
| File | Vai trò |
|---|---|
| `nhan_dien_bien_so.py` | Đọc biển số: YOLO26n phát hiện biển, YOLOv10n đọc ký tự (NCNN), hậu xử lý, `sim_bs` (Levenshtein, ngưỡng 0,85), `CameraNen` |
| `khuon_mat.py` | Khuôn mặt InsightFace buffalo_sc: `sim_km` (cosine), đăng ký vector mẫu, lệnh `chon-nguong` (ngưỡng 0,35) |
| `chup_mat.py` | Chụp ảnh mặt để đăng ký / chọn ngưỡng |
| `demo_gui.py` | Cửa sổ demo trên Pi (camera + ô lệnh V/R/B/T/M/Q), dùng lại logic của `demo.py` |

## CHƯA có trong gói – phải copy từ Pi
- `demo.py` – chương trình chính (Decision Engine, nhật ký, thu ảnh, phát lại). `demo_gui.py` cần file này.
- `models/bien_so_yolo26n_ncnn_model/` và `models/ky_tu_yolov10n_ncnn_model/` – mỗi thư mục gồm `model.ncnn.param`, `model.ncnn.bin`, `metadata.yaml`.
- Dữ liệu cư dân / vector mẫu khuôn mặt đã đăng ký.
- Mô hình buffalo_sc ở `~/.insightface/models/buffalo_sc/` (máy có mạng thì tự tải lại khi chạy).

## Cài đặt
```
pip install ultralytics ncnn insightface onnxruntime opencv-python numpy
```

## Gói đầy đủ từ chính Pi (khuyên dùng)
```
cd ~ && zip -r nhaxe_kit.zip nhaxe -x "nhaxe/bo_anh/*" "nhaxe/__pycache__/*"
```
