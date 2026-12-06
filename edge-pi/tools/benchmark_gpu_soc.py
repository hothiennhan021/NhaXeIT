"""
CÔNG CỤ XUẤT MÔ HÌNH NCNN NHẸ & ĐỐI CHỨNG KIẾN TRÚC GPU vs CPU/SoC (Lecture 2.1 GPU & Lecture 5).

Chạy được trên cả 3 môi trường không tốn chi phí:
  1. Google Colab miễn phí (GPU NVIDIA Tesla T4 – CUDA FP16/FP32)
  2. Máy trạm quản trị (CPU x86_64)
  3. Raspberry Pi 4 Model B (SoC Broadcom BCM2711 – 4 nhân ARM Cortex-A72 NEON)

Cách dùng:
  # 1) Xuất mô hình đọc ký tự yolov10n sang NCNN độ phân giải gọn (320 hoặc 416 thay vì 640):
  python tools/benchmark_gpu_soc.py export-ncnn --weights ky_tu_yolov10n.pt --imgsz 320

  # 2) Đo thời gian trễ (Latency, batch=1) & thông năng (Throughput, batch=1..32) để đưa vào Chương 5:
  python tools/benchmark_gpu_soc.py benchmark --model models/ky_tu_yolov10n_ncnn_model --imgszs 320,416,640
  python tools/benchmark_gpu_soc.py benchmark --model yolov8n.pt --batches 1,8,16,32 --imgszs 320,640 --ra bang_gpu_soc.md
"""
import argparse
import os
import platform
import time

import numpy as np


def _mo_ta_phan_cung():
    ten_os = f"{platform.system()} {platform.machine()}"
    cpu = platform.processor() or "CPU"
    gpu = "Không có CUDA GPU"
    try:
        import torch
        if torch.cuda.is_available():
            gpu = torch.cuda.get_device_name(0)
    except Exception:
        pass
    return f"{ten_os} | CPU: {cpu} | GPU: {gpu}"


def lenh_export(a):
    from ultralytics import YOLO
    if not os.path.exists(a.weights):
        raise SystemExit(f"Không tìm thấy tệp trọng số: {a.weights}")
    m = YOLO(a.weights)
    duong_ra = m.export(format="ncnn", imgsz=a.imgsz, half=a.half)
    print(f"\n[OK] Đã xuất gói NCNN (imgsz={a.imgsz}) tại: {duong_ra}")
    print("Chép thư mục này đè vào edge-pi/models/ky_tu_yolov10n_ncnn_model trên Pi 4;")
    print("NhanDienBienSo sẽ tự động đọc imgsz từ metadata.yaml mà không cần sửa code.")


def _do_mot_cau_hinh(model, device, imgsz, batch, n_lap, half=False):
    anh_gia = [np.random.randint(0, 255, (imgsz, imgsz, 3), dtype=np.uint8) for _ in range(batch)]
    # Chạy mồi (warm-up) để không tính chi phí cấp phát bộ nhớ / biên dịch kernel lần đầu
    for _ in range(3):
        model.predict(anh_gia, imgsz=imgsz, device=device, half=half, verbose=False)
    try:
        import torch
        if str(device).startswith("cuda") and torch.cuda.is_available():
            torch.cuda.synchronize()
    except Exception:
        torch = None

    ds_ms = []
    for _ in range(n_lap):
        t0 = time.perf_counter()
        model.predict(anh_gia, imgsz=imgsz, device=device, half=half, verbose=False)
        if torch is not None and str(device).startswith("cuda") and torch.cuda.is_available():
            torch.cuda.synchronize()
        ds_ms.append((time.perf_counter() - t0) * 1000.0)

    arr = np.array(ds_ms, dtype=np.float64)
    tb_batch_ms = float(arr.mean())
    p95_batch_ms = float(np.percentile(arr, 95))
    ms_moi_anh = tb_batch_ms / batch
    fps = 1000.0 / ms_moi_anh if ms_moi_anh > 0 else 0.0
    return tb_batch_ms, p95_batch_ms, ms_moi_anh, fps


def lenh_benchmark(a):
    if a.threads and a.threads > 0:
        os.environ["OMP_NUM_THREADS"] = str(a.threads)
        os.environ["OPENBLAS_NUM_THREADS"] = str(a.threads)
    from ultralytics import YOLO
    if a.threads and a.threads > 0:
        try:
            import torch
            torch.set_num_threads(a.threads)
        except Exception:
            pass
    model = YOLO(a.model, task="detect")
    is_ncnn = str(a.model).rstrip("/\\").endswith("_ncnn_model")
    batches = [int(x) for x in a.batches.split(",") if x.strip()]
    imgszs = [int(x) for x in a.imgszs.split(",") if x.strip()]

    thiet_bi = [("cpu", False, "CPU (FP32 / NEON)")]
    if not is_ncnn:
        try:
            import torch
            if torch.cuda.is_available():
                ten_gpu = torch.cuda.get_device_name(0)
                thiet_bi.append(("cuda:0", False, f"{ten_gpu} (CUDA FP32)"))
                thiet_bi.append(("cuda:0", True, f"{ten_gpu} (CUDA FP16)"))
        except Exception:
            pass

    dong = [
        "# Kết Quả Đối Chứng Hiệu Năng Kiến Trúc Tính Toán (Lecture 2.1 GPU vs CPU/SoC)",
        "",
        f"- **Môi trường đo:** `{_mo_ta_phan_cung()}`",
        f"- **Mô hình khảo sát:** `{a.model}` (`n_lap={a.n}` vòng sau 3 vòng mồi)",
        "",
        "| Thiết bị thực thi | imgsz | Batch | Độ trễ 1 lô TB (ms) | Độ trễ P95 (ms) | Độ trễ / ảnh (ms) | Thông năng (ảnh/s) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    for dev, half, nhan in thiet_bi:
        for sz in imgszs:
            for b in batches:
                if is_ncnn and b > 1:
                    continue
                try:
                    tb_ms, p95_ms, moi_anh, fps = _do_mot_cau_hinh(model, dev, sz, b, a.n, half=half)
                    dong.append(
                        f"| {nhan} | {sz} | {b} | {tb_ms:.1f} | {p95_ms:.1f} | {moi_anh:.1f} | **{fps:.1f}** |"
                    )
                    print(f"[ĐO] {nhan:<28} imgsz={sz:<4} batch={b:<2} -> {moi_anh:6.1f} ms/ảnh ({fps:6.1f} FPS)")
                except Exception as e:
                    print(f"[BỎ QUA] {nhan} imgsz={sz} batch={b}: {e}")

    van_ban = "\n".join(dong) + "\n"
    print("\n" + van_ban)
    if a.ra:
        with open(a.ra, "w", encoding="utf-8") as fp:
            fp.write(van_ban)
        print(f"-> Đã lưu bảng Markdown tại: {a.ra}")


def main():
    ap = argparse.ArgumentParser(description="Xuất NCNN nhẹ & Benchmark GPU vs CPU/SoC (Lecture 2.1)")
    sub = ap.add_subparsers(dest="lenh", required=True)

    p_ex = sub.add_parser("export-ncnn", help="Xuất trọng số .pt sang gói NCNN với imgsz=320/416")
    p_ex.add_argument("--weights", required=True, help="Đường dẫn tệp .pt (vd ky_tu_yolov10n.pt)")
    p_ex.add_argument("--imgsz", type=int, default=320, help="Độ phân giải đầu vào (khuyên dùng 320 hoặc 416 cho OCR)")
    p_ex.add_argument("--half", action="store_true", help="Xuất FP16")
    p_ex.set_defaults(ham=lenh_export)

    p_bm = sub.add_parser("benchmark", help="Đo đối chứng Latency & Throughput theo batch và imgsz")
    p_bm.add_argument("--model", required=True, help="Đường dẫn gói NCNN hoặc tệp .pt")
    p_bm.add_argument("--batches", default="1,8,16,32", help="Danh sách batch size, cách nhau dấu phẩy")
    p_bm.add_argument("--imgszs", default="320,416,640", help="Danh sách kích thước ảnh đầu vào")
    p_bm.add_argument("--n", type=int, default=20, help="Số lần lặp đo mỗi cấu hình")
    p_bm.add_argument("--threads", type=int, default=0, help="Giới hạn số luồng CPU (0 = mặc định hệ thống, 2 = khớp cấu hình trạm)")
    p_bm.add_argument("--ra", default="", help="Đường dẫn tệp Markdown xuất bảng kết quả")
    p_bm.set_defaults(ham=lenh_benchmark)

    a = ap.parse_args()
    a.ham(a)


if __name__ == "__main__":
    main()
