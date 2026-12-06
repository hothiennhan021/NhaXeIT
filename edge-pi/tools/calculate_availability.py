"""
TÍNH AVAILABILITY từ nhật ký lỗi ft_log.db (Lecture 4 – Measures of reliability, slide 9–12).

  python tools/calculate_availability.py                 # phiên gần nhất
  python tools/calculate_availability.py --phien 3       # phiên số 3
  python tools/calculate_availability.py --ds            # liệt kê các phiên
  python tools/calculate_availability.py --md            # xuất thêm file bao_cao_availability_phienN.md

Định nghĩa (ghi rõ trong báo cáo – nguyên tắc "be explicit"):
  - T (thời gian lẽ ra phải chạy) = từ lúc mở phiên tới lúc đóng phiên (hoặc tới bây giờ nếu chưa đóng).
  - Hệ thống "ngừng phục vụ" khi có ÍT NHẤT 1 thành phần đang FAILURE (mô hình nối tiếp):
    ΣTTR = tổng độ dài hợp các khoảng FAILURE→FIXED (các khoảng chồng nhau chỉ tính 1 lần).
  - MASKED_FAULT→FIXED: lỗi đã được che giấu, xe vẫn được phục vụ → TTR = 0, chỉ báo cáo là
    "thời gian chạy suy giảm".
  - N = số lần ngừng; ΣTTF = T − ΣTTR; MTTR = ΣTTR/N; MTTF = ΣTTF/N; MTBF = MTTF + MTTR
  - Availability = ΣTTF / Σ(TTF+TTR) = MTTF / (MTTF+MTTR) = (MTBF−MTTR)/MTBF
  - Availability theo lượt = lượt được phục vụ / tổng lượt (do_tre.csv; auth_method = KHONG
    hoặc ket_qua = LOI là lượt KHÔNG phục vụ được). Lượt bị từ chối đúng luật vẫn là đã phục vụ.
"""
import argparse
import csv
import math
import os
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from datetime import datetime

import _goc  # noqa: F401
import config as cf
import nhat_ky_loi as nk

ap = argparse.ArgumentParser()
ap.add_argument("--phien", help="số phiên, vd 3; gộp nhiều phiên: 1,2,3; tất cả: all")
ap.add_argument("--ds", action="store_true", help="liệt kê các phiên")
ap.add_argument("--md", action="store_true", help="xuất báo cáo markdown")
a = ap.parse_args()

if not os.path.exists(nk.FILE_DB):
    raise SystemExit("Chưa có ft_log.db – chạy trạm trước (bash deploy/chay_tram.sh --server).")
with closing(sqlite3.connect(nk.FILE_DB)) as db:
    phien = db.execute("SELECT id, bat_dau, ket_thuc, ghi_chu FROM phien ORDER BY id").fetchall()
if not phien:
    raise SystemExit("Chưa có phiên nào.")


def gio(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def ngay_gio(ts):
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S")


def thoi_luong(giay):
    giay = float(giay)
    if giay < 60:
        return f"{giay:.1f} s"
    if giay < 3600:
        return f"{int(giay // 60)} phút {giay % 60:.0f} s"
    return f"{int(giay // 3600)} giờ {int(giay % 3600 // 60)} phút"


if a.ds:
    for pid, bd, kt, gc in phien:
        print(f"#{pid}  {ngay_gio(bd)} → {ngay_gio(kt) if kt else 'đang chạy'}  "
              f"({thoi_luong((kt or time.time()) - bd)})  {gc or ''}")
    raise SystemExit
# Chọn phiên. Gộp nhiều phiên (làm thực nghiệm thành nhiều buổi): T = tổng thời gian các phiên,
# khoảng thời gian GIỮA các phiên (trạm tắt có chủ đích) không tính.
if not a.phien:
    chon = [phien[-1]]
elif a.phien == "all":
    chon = phien
else:
    so = {int(x) for x in a.phien.split(",")}
    chon = [p_ for p_ in phien if p_[0] in so]
    if not chon:
        raise SystemExit(f"Không có phiên {a.phien}. Xem danh sách: --ds")
cua_so = [(p_[1], max(p_[1], p_[2] or time.time())) for p_ in chon]
dang_chay = any(p_[2] is None for p_ in chon)
pid = ",".join(str(p_[0]) for p_ in chon)
ghi_chu = "; ".join(sorted({p_[3] for p_ in chon if p_[3]}))
bat_dau, ket_thuc = cua_so[0][0], max(e for _, e in cua_so)
T = sum(e - b for b, e in cua_so)

# ------------------------------------------------------------------ dựng khoảng lỗi từng thành phần
# Đọc lịch sử sự kiện lỗi đến hết cửa sổ phiên đang xét để không bỏ sót lỗi phát sinh từ cuối phiên trước kéo sang phiên sau;
# sau đó cắt chính xác từng khoảng (b, e) theo tập cửa sổ cua_so.
with closing(sqlite3.connect(nk.FILE_DB)) as db:
    su_kien = db.execute(
        "SELECT ts, thanh_phan, loai, mo_ta FROM su_kien WHERE loai != 'INFO' AND ts <= ? ORDER BY ts, id",
        (ket_thuc,),
    ).fetchall()
khoang = []                                   # (bat_dau, ket_thuc, thanh_phan, loai, mo_ta, con_mo)
dang_mo = {}                                  # thanh_phan -> (ts, loai, mo_ta)
for ts, tp, loai, mt in su_kien:
    if tp in dang_mo:                         # sự kiện mới đóng khoảng cũ (FIXED, hoặc MASKED→FAILURE)
        t0, l0, m0 = dang_mo.pop(tp)
        khoang.append((t0, max(t0, ts), tp, l0, m0, False))
    if loai in ("FAILURE", "MASKED_FAULT"):
        dang_mo[tp] = (ts, loai, mt)
for tp, (t0, l0, m0) in dang_mo.items():
    khoang.append((t0, max(t0, ket_thuc), tp, l0, m0, True))

# cắt theo cửa sổ phiên
khoang = [(max(b, wb), min(e, we), tp, l, m, mo) for b, e, tp, l, m, mo in khoang
          for wb, we in cua_so if e > wb and b < we]
that_bai = sorted(k for k in khoang if k[3] == "FAILURE")
che_giau = sorted(k for k in khoang if k[3] == "MASKED_FAULT")

# hợp các khoảng FAILURE (mô hình nối tiếp: 1 thành phần hỏng = cả trạm ngừng)
hop = []
for b, e, *_ in that_bai:
    if hop and b <= hop[-1][1]:
        hop[-1][1] = max(hop[-1][1], e)
    else:
        hop.append([b, e])
N = len(hop)
S_TTR = sum(e - b for b, e in hop)
S_TTF = T - S_TTR
A = S_TTF / T if T > 0 else 1.0
MTTR = S_TTR / N if N else 0.0
MTTF = S_TTF / N if N else S_TTF
MTBF = MTTF + MTTR


def so_9(av):
    return math.inf if av >= 1 else -math.log10(1 - av)


def wilson_ci_95(so_dat, tong):
    """Khoảng tin cậy 95% Wilson cho tỷ lệ nhị thức (chính xác cả khi mẫu n nhỏ ~20–100 và p gần 100%)."""
    if tong <= 0:
        return 0.0, 1.0
    z = 1.959964
    p_hat = so_dat / tong
    mau = 1.0 + (z * z) / tong
    tam = (p_hat + (z * z) / (2.0 * tong)) / mau
    ban_kinh = (z * math.sqrt((p_hat * (1.0 - p_hat) + (z * z) / (4.0 * tong)) / tong)) / mau
    return max(0.0, tam - ban_kinh), min(1.0, tam + ban_kinh)


# ------------------------------------------------------------------ theo lượt (do_tre.csv)
luot = []
if os.path.exists(cf.FILE_DO_TRE):
    with open(cf.FILE_DO_TRE, encoding="utf-8") as f_dt:
        for d in csv.DictReader(f_dt):
            try:
                t = datetime.fromisoformat(d["thoi_gian"]).timestamp()
                ms_val = float(d.get("ms_quet_den_barrier") or 0)
            except (KeyError, ValueError, TypeError):
                continue
            if any(wb - 1 <= t <= we + 1 for wb, we in cua_so):
                d["_ms"] = ms_val
                luot.append(d)
khong_pv = [d for d in luot if d.get("auth_method") == "KHONG" or d.get("ket_qua") == "LOI"]
theo_auth = defaultdict(list)
for d in luot:
    theo_auth[d.get("auth_method") or "?"].append(d["_ms"])

# ------------------------------------------------------------------ in kết quả
ra = []
p = ra.append
p(f"# Availability – phiên #{pid}" + (f" ({ghi_chu})" if ghi_chu else ""))
p("")
for (wb, we), p_ in zip(cua_so, chon):
    p(f"- Phiên #{p_[0]}: {ngay_gio(wb)} → {ngay_gio(we)} ({thoi_luong(we - wb)})"
      + (" – CHƯA đóng, tính tới hiện tại" if p_[2] is None else ""))
p(f"- T (thời gian lẽ ra phải chạy) = {T:.1f} s ({thoi_luong(T)})")
p("")
p("## 1. Availability theo thời gian (mô hình nối tiếp)")
p("")
p("| Chỉ số | Giá trị |")
p("|---|---|")
p(f"| Số lần ngừng phục vụ N | {N} |")
p(f"| ΣTTR (tổng thời gian ngừng) | {S_TTR:.1f} s |")
p(f"| ΣTTF (tổng thời gian chạy tốt) | {S_TTF:.1f} s |")
p(f"| MTTR = ΣTTR/N | {MTTR:.1f} s |" if N else "| MTTR | – (không có lần ngừng) |")
p(f"| MTTF = ΣTTF/N | {MTTF:.1f} s |" if N else f"| MTTF | ≥ {S_TTF:.1f} s (chưa hỏng lần nào) |")
p(f"| MTBF = MTTF + MTTR | {MTBF:.1f} s |" if N else "| MTBF | – |")
p(f"| **Availability = ΣTTF / Σ(TTF+TTR)** | **{A * 100:.4f} %** |")
if N:
    p(f"| Kiểm tra MTTF/(MTTF+MTTR) | {MTTF / (MTTF + MTTR) * 100:.4f} % |")
n9 = so_9(A)
p(f"| Số \"nines\" | {'∞ (không ngừng lần nào)' if n9 == math.inf else f'{n9:.2f}'} |")
p(f"| Quy ra thời gian ngừng / năm | {thoi_luong((1 - A) * 365 * 24 * 3600)} |")
p("")

# ---- điều kiện đo: Availability khi tiêm lỗi phụ thuộc lịch tiêm → phải ghi kèm (be explicit)
moc = sorted(k[0] for k in khoang)
p("### Điều kiện đo (ghi kèm Availability trong báo cáo)")
p("")
p(f"- Số lỗi đã xảy ra/tiêm: {len(khoang)} (gây ngừng: {len(that_bai)}, được che giấu: {len(che_giau)})")
if T > 0:
    p(f"- Tần suất lỗi: {len(khoang) / (T / 3600):.1f} lỗi/giờ; lỗi gây ngừng: {len(that_bai) / (T / 3600):.1f} lần/giờ")
if len(moc) > 1:
    kc = [b - a_ for a_, b in zip(moc, moc[1:])]
    p(f"- Khoảng cách giữa 2 lần lỗi liên tiếp: TB {thoi_luong(sum(kc) / len(kc))}, ngắn nhất {thoi_luong(min(kc))}")
p("- MTTF trong thực nghiệm phản ánh LỊCH TIÊM LỖI, không phải độ bền tự nhiên của phần cứng. "
  "MTTR mới là năng lực tự phục hồi của trạm.")
p("")
p("## 2. Từng thành phần (Availability nối tiếp A = A₁ × A₂ × …)")
p("")
p("| Thành phần | Số lần FAILURE | ΣTTR | MTTR | Aᵢ | Số lần MASKED | Thời gian chạy suy giảm |")
p("|---|---|---|---|---|---|---|")
tp_all = sorted({k[2] for k in khoang})
tich = 1.0
for tp in tp_all:
    f = [k for k in that_bai if k[2] == tp]
    m = [k for k in che_giau if k[2] == tp]
    ttr = sum(e - b for b, e, *_ in f)
    ai = 1 - ttr / T if T > 0 else 1.0
    tich *= ai
    p(f"| {tp} | {len(f)} | {ttr:.1f} s | {ttr / len(f):.1f} s |" if f else f"| {tp} | 0 | 0 s | – |")
    ra[-1] += f" {ai * 100:.4f} % | {len(m)} | {sum(e - b for b, e, *_ in m):.1f} s |"
p("")
p(f"Tích A₁×A₂×… = **{tich * 100:.4f} %** (xấp xỉ mô hình nối tiếp; "
  f"đo trực tiếp ở mục 1 = {A * 100:.4f} % vì các lỗi chồng thời gian chỉ tính 1 lần).")
p("")

p("## 3. Dòng thời gian lỗi")
p("")
if khoang:
    p("| Bắt đầu | Kết thúc | Thời lượng | Thành phần | Loại | Mô tả |")
    p("|---|---|---|---|---|---|")
    for b, e, tp, l, m, mo in sorted(khoang):
        p(f"| {gio(b)} | {'(chưa sửa)' if mo else gio(e)} | {e - b:.1f} s | {tp} | {l} | {m or ''} |")
else:
    p("(không có lỗi nào trong phiên)")
p("")

p("## 4. Availability theo lượt xe (do_tre.csv)")
p("")
if luot:
    so_pv = len(luot) - len(khong_pv)
    av_l = so_pv / len(luot)
    ci_thap, ci_cao = wilson_ci_95(so_pv, len(luot))
    p(f"- Tổng lượt: {len(luot)} | phục vụ được: {so_pv} | KHÔNG phục vụ được: {len(khong_pv)}")
    p(f"- **Service Availability = {av_l * 100:.2f} %** (KTC 95% Wilson: `[{ci_thap * 100:.2f} % ; {ci_cao * 100:.2f} %]`)")
    p("")
    p("| auth_method | Số lượt | Tỷ lệ | Trễ TB (ms) | Trễ max (ms) |")
    p("|---|---|---|---|---|")
    for k, v in sorted(theo_auth.items(), key=lambda x: -len(x[1])):
        p(f"| {k} | {len(v)} | {len(v) / len(luot) * 100:.1f} % | {sum(v) / len(v):.0f} | {max(v):.0f} |")
    if khong_pv:
        p("")
        p("Lượt không phục vụ được: "
          + "; ".join(f"{(d.get('thoi_gian') or '')[11:]} {d.get('ly_do') or ''}" for d in khong_pv))
else:
    p("(không có lượt nào trong phiên)")

van_ban = "\n".join(ra)
print(van_ban)
if a.md:
    ten = f"bao_cao_availability_phien{pid.replace(',', '_')}.md"
    with open(ten, "w", encoding="utf-8") as f:
        f.write(van_ban + "\n")
    print(f"\n→ Đã ghi {ten}")
