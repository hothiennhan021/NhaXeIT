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


dt = doc("do_tre.csv")
mo = [x for x in (_so_ms(d) for d in dt if d["ket_qua"] in ("CHO_VAO", "CHO_RA")) if x is not None]
print(f"== do_tre.csv: {len(dt)} lượt | " + ", ".join(f"{k} {v}" for k, v in Counter(d['ket_qua'] for d in dt).items()))
if mo:
    mo.sort()
    p95 = mo[min(len(mo) - 1, int(round(0.95 * (len(mo) - 1))))]
    print(f"   Quẹt thẻ → mở barrier ({len(mo)} lượt cho qua): min {mo[0]:.0f} | TB {sum(mo) / len(mo):.0f} "
          f"| p95 {p95:.0f} | max {mo[-1]:.0f} ms")
    vuot = [x for x in mo if x > a.nguong]
    print(f"   S-11 (≤ {a.nguong:.0f} ms): {'ĐẠT' if not vuot else f'KHÔNG ĐẠT – {len(vuot)} lượt vượt'}")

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
