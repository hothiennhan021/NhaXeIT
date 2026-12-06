"""
Tổng kết sau buổi test (đưa vào báo cáo):   python tools/tong_ket.py [--nguong 1500]
  - do_tre.csv : thời gian quẹt thẻ → lệnh mở barrier (S-11)
  - nhat_ky.csv: kết quả từng lượt, luồng biển số / khuôn mặt
"""
import argparse
import csv
import os
from collections import Counter

import _goc  # noqa: F401

ap = argparse.ArgumentParser()
ap.add_argument("--nguong", type=float, default=1500, help="ngưỡng S-11 (ms), mặc định 1500")
a = ap.parse_args()


def doc(f):
    if not os.path.exists(f):
        return []
    with open(f, encoding="utf-8") as fp:
        return [d for d in csv.DictReader(fp) if d.get("ket_qua")]


def _so_ms(d):
    try:
        return float(d.get("ms_quet_den_barrier"))
    except (TypeError, ValueError):
        return None


def _phan_vi_95(ds_da_sap):
    if not ds_da_sap:
        return 0.0
    if len(ds_da_sap) == 1:
        return ds_da_sap[0]
    vt = 0.95 * (len(ds_da_sap) - 1)
    duoi = int(vt)
    tren = min(len(ds_da_sap) - 1, duoi + 1)
    le = vt - duoi
    return ds_da_sap[duoi] * (1.0 - le) + ds_da_sap[tren] * le


dt = doc("do_tre.csv")
mo = [x for x in (_so_ms(d) for d in dt if d["ket_qua"] in ("CHO_VAO", "CHO_RA")) if x is not None]
tu_choi_ms = [x for x in (_so_ms(d) for d in dt if d["ket_qua"] == "TU_CHOI") if x is not None]
print(f"== do_tre.csv: {len(dt)} lượt | " + ", ".join(f"{k} {v}" for k, v in Counter(d['ket_qua'] for d in dt).items()))
if mo:
    mo.sort()
    p95 = _phan_vi_95(mo)
    print(f"   Quẹt thẻ → mở barrier ({len(mo)} lượt cho qua): min {mo[0]:.0f} | TB {sum(mo) / len(mo):.0f} "
          f"| p95 {p95:.0f} | max {mo[-1]:.0f} ms")
    vuot = [x for x in mo if x > a.nguong]
    print(f"   S-11 (≤ {a.nguong:.0f} ms): {'ĐẠT' if not vuot else f'KHÔNG ĐẠT – {len(vuot)} lượt vượt'}")
if tu_choi_ms:
    tu_choi_ms.sort()
    print(f"   Quẹt thẻ → từ chối ({len(tu_choi_ms)} lượt): TB {sum(tu_choi_ms) / len(tu_choi_ms):.0f} "
          f"| p95 {_phan_vi_95(tu_choi_ms):.0f} ms")

# Bảng phân rã % exe time từng khâu xử lý video/mạng (Lecture 5 – Embedded SW Profiling, slide 65)
# Tính trung bình trên CÙNG mẫu N lượt có ghi phân rã (lượt bỏ qua khâu nào tính 0 ms cho khâu đó để tổng tỷ trọng = 100%),
# đồng thời in kèm trung bình có điều kiện khi khâu đó thực sự kích hoạt (> 0 ms).
CAC_KHAU = [
    ("chup_ms", "Giải mã khung V4L2 MJPEG"),
    ("bien_ms", "Phát hiện vùng biển (YOLO26n NCNN)"),
    ("ky_tu_ms", "Nhận dạng ký tự OCR (YOLOv10n NCNN)"),
    ("mat_ms", "Trích xuất mặt 512-D (InsightFace)"),
    ("mang_ms", "Giao tiếp HTTPS & CSDL Server"),
]
luot_co_stage = [d for d in dt if any(d.get(cot) not in (None, "") for cot, _ in CAC_KHAU)]
if luot_co_stage:
    n_mau = len(luot_co_stage)
    tb_toan_cuc = {}
    tb_khi_chay = {}
    for cot, _ in CAC_KHAU:
        tong_cot = 0.0
        ds_kich_hoat = []
        for d in luot_co_stage:
            try:
                v = float(d.get(cot) or 0.0)
            except (TypeError, ValueError):
                v = 0.0
            tong_cot += v
            if v > 0:
                ds_kich_hoat.append(v)
        tb_toan_cuc[cot] = tong_cot / n_mau
        if ds_kich_hoat:
            tb_khi_chay[cot] = (sum(ds_kich_hoat) / len(ds_kich_hoat), len(ds_kich_hoat))
    tong_khau = sum(tb_toan_cuc.values())
    if tong_khau > 0:
        print(f"\n== Phân rã thời gian thực thi trung bình trên {n_mau} lượt (% exe time – Lecture 5):")
        for cot, mo_ta in CAC_KHAU:
            v = tb_toan_cuc[cot]
            if v > 0 or cot in tb_khi_chay:
                phu = ""
                if cot in tb_khi_chay and tb_khi_chay[cot][1] < n_mau:
                    phu = f"  [TB khi chạy: {tb_khi_chay[cot][0]:.1f} ms, {tb_khi_chay[cot][1]}/{n_mau} lượt]"
                print(f"   - {mo_ta:<38}: {v:6.1f} ms  ({v / tong_khau * 100:5.1f} %){phu}")
        ds_spec = [int(d["spec_hit"]) for d in luot_co_stage if str(d.get("spec_hit", "")).isdigit()]
        if ds_spec:
            print(f"   - Tỷ lệ trúng Đọc trước suy đoán (Speculation): {sum(ds_spec)}/{len(ds_spec)} "
                  f"({sum(ds_spec) / len(ds_spec) * 100:.1f} %)")

nk = doc("nhat_ky.csv")
print(f"\n== nhat_ky.csv: {len(nk)} lượt")
for chieu in ("VAO", "RA"):
    c = [d for d in nk if d["chieu"] == chieu]
    if c:
        print(f"   {chieu}: " + ", ".join(f"{k} {v}" for k, v in Counter(d['ket_qua'] for d in c).items())
              + " | luồng: " + ", ".join(f"{k} {v}" for k, v in Counter(d['luong'] for d in c).items()))
ly_do = Counter(d["ly_do"] for d in nk if d["ket_qua"] == "TU_CHOI")
if ly_do:
    print("   Lý do từ chối: " + "; ".join(f"{k} ({v})" for k, v in ly_do.most_common()))
