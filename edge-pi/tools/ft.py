"""
Ghi / xem nhật ký lỗi bằng tay (dùng trong script và khi tiêm lỗi):
  python tools/ft.py xem [--n 30]                    # 30 sự kiện gần nhất
  python tools/ft.py loi tien_trinh "mô tả"          # ghi FAILURE (chay_tram.sh dùng)
  python tools/ft.py sua rfid "đã cắm lại dây"       # ghi FIXED (sửa tay)
  python tools/ft.py ghi-chu "Bắt đầu tiêm lỗi L3"   # ghi INFO để dễ đọc log
  python tools/ft.py mo-phien "ghi chú" | dong-phien
  python tools/ft.py luot-hong "quẹt lúc trạm đang khởi động lại"   # ghi 1 lượt KHÔNG phục vụ được
                                         # vào do_tre.csv (trạm chết nên không tự ghi được)
"""
import argparse
import csv
import os
import sqlite3
from contextlib import closing
from datetime import datetime

import _goc  # noqa: F401
import config as cf
import nhat_ky_loi as nk

ap = argparse.ArgumentParser()
ap.add_argument("lenh", choices=["xem", "loi", "che", "sua", "ghi-chu", "mo-phien", "dong-phien", "luot-hong"])
ap.add_argument("thanh_phan", nargs="?", default="")
ap.add_argument("mo_ta", nargs="?", default="")
ap.add_argument("--n", type=int, default=30)
a = ap.parse_args()

if a.lenh == "xem":
    try:
        with closing(sqlite3.connect(nk.FILE_DB)) as c:
            dong = c.execute("SELECT thoi_gian, phien_id, loai, thanh_phan, mo_ta FROM su_kien "
                             "ORDER BY id DESC LIMIT ?", (a.n,)).fetchall()
    except sqlite3.OperationalError:
        dong = []
    for tg, ph, loai, tp, mt in reversed(dong):
        print(f"{tg}  #{ph}  {loai:<12} {tp:<11} {mt or ''}")
    print("(chưa có sự kiện)" if not dong else "")
elif a.lenh == "loi":
    nk.loi(a.thanh_phan, a.mo_ta)
elif a.lenh == "che":
    nk.che(a.thanh_phan, a.mo_ta)
elif a.lenh == "sua":
    nk.da_sua(a.thanh_phan, a.mo_ta)
elif a.lenh == "ghi-chu":
    nk.ghi("he_thong", "INFO", " ".join(x for x in (a.thanh_phan, a.mo_ta) if x))
elif a.lenh == "mo-phien":
    print("phiên", nk.mo_phien(a.thanh_phan))
elif a.lenh == "dong-phien":
    print("đã đóng phiên", nk.dong_phien(a.thanh_phan or "đóng tay"))
elif a.lenh == "luot-hong":
    from tram import Tram
    cot = Tram.COT_DO_TRE
    moi = not os.path.exists(cf.FILE_DO_TRE)
    if not moi:
        with open(cf.FILE_DO_TRE, encoding="utf-8") as f_kt:
            dong_dau = f_kt.readline().strip().split(",")
        if dong_dau != cot:
            import time as _t
            os.replace(cf.FILE_DO_TRE, cf.FILE_DO_TRE.replace(".csv", f"_cu_{int(_t.time())}.csv"))
            moi = True
    with open(cf.FILE_DO_TRE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if moi:
            w.writerow(cot)
        w.writerow([datetime.now().isoformat(timespec="seconds"), "?", "", "", "LOI",
                    " ".join(x for x in (a.thanh_phan, a.mo_ta) if x) or "trạm không phản hồi (ghi tay)",
                    0, "KHONG", "", "", "", "", "", ""])
    nk.ghi("he_thong", "INFO", "Ghi tay 1 lượt không phục vụ được: " + (a.thanh_phan or ""))
    print("Đã ghi 1 lượt KHÔNG phục vụ được vào", cf.FILE_DO_TRE)
