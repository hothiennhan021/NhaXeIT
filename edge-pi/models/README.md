# Thư mục models (NCNN)

Đặt 2 thư mục mô hình NCNN xuất từ Ultralytics vào đây khi chạy trên Raspberry Pi 4:
- `bien_so_yolo26n_ncnn_model/` (`model.ncnn.param`, `model.ncnn.bin`, `metadata.yaml`)
- `ky_tu_yolov10n_ncnn_model/` (`model.ncnn.param`, `model.ncnn.bin`, `metadata.yaml`)

## Tối ưu độ phân giải cho mô hình ký tự (Release V2)

Module `nhan_dien_bien_so.py` tự động đọc trường `imgsz` trong `ky_tu_yolov10n_ncnn_model/metadata.yaml`. Do đầu vào của `m_ky_tu` là mảnh ảnh biển số đã cắt nhỏ, có thể xuất bản NCNN ở `imgsz=320` hoặc `416` trên Google Colab / máy tính bằng lệnh:

```bash
python tools/benchmark_gpu_soc.py export-ncnn --weights ky_tu_yolov10n.pt --imgsz 320
```

Sau khi chép thư mục kết quả vào `models/ky_tu_yolov10n_ncnn_model/`, trạm tự động suy luận ở độ phân giải mới mà không cần sửa mã nguồn.
