"""
Khoá / mở khoá thẻ cư dân (kịch bản S-06). Trạm đang chạy cũng nhận ngay.
  python tools/khoa_the.py 002        # khoá
  python tools/khoa_the.py 002 --mo   # mở khoá
"""
import argparse

import _goc  # noqa: F401
from luu_tru import doc_json, ghi_json

ap = argparse.ArgumentParser()
ap.add_argument("ma")
ap.add_argument("--mo", action="store_true")
a = ap.parse_args()

cd = doc_json("cu_dan.json")
if a.ma not in cd:
    raise SystemExit(f"Không có mã {a.ma} trong cu_dan.json")
if a.mo:
    cd[a.ma].pop("khoa", None)
else:
    cd[a.ma]["khoa"] = True
ghi_json("cu_dan.json", cd)          # ghi nguyên tử: trạm đang chạy đọc file cùng lúc
print(f"Thẻ {a.ma} – {cd[a.ma]['ten']}: {'ĐÃ MỞ KHOÁ' if a.mo else 'ĐÃ KHOÁ'}")
