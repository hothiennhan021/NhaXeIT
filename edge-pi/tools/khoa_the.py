"""
Khoá / mở khoá thẻ cư dân (kịch bản S-06). Trạm đang chạy cũng nhận ngay.
  python tools/khoa_the.py 002        # khoá
  python tools/khoa_the.py 002 --mo   # mở khoá
"""
import argparse
import json

import _goc  # noqa: F401

ap = argparse.ArgumentParser()
ap.add_argument("ma")
ap.add_argument("--mo", action="store_true")
a = ap.parse_args()

cd = json.load(open("cu_dan.json", encoding="utf-8"))
if a.ma not in cd:
    raise SystemExit(f"Không có mã {a.ma} trong cu_dan.json")
if a.mo:
    cd[a.ma].pop("khoa", None)
else:
    cd[a.ma]["khoa"] = True
with open("cu_dan.json", "w", encoding="utf-8") as f:
    json.dump(cd, f, ensure_ascii=False, indent=2)
print(f"Thẻ {a.ma} – {cd[a.ma]['ten']}: {'ĐÃ MỞ KHOÁ' if a.mo else 'ĐÃ KHOÁ'}")
