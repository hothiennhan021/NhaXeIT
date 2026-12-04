"""
Thử đầu đọc RC522 (bước 2) và gán UID thẻ cho mã cư dân.
  python tools/thu_rfid.py               # in UID mỗi lần quẹt, Ctrl+C để dừng
  python tools/thu_rfid.py --gan 002     # quẹt 1 thẻ → gán UID đó cho mã cư dân 002
                                         # (thẻ đã gán cho người khác sẽ bị bỏ qua, trừ khi thêm --ghi-de)
  python tools/thu_rfid.py --xem         # xem bảng UID → mã đã gán
Bảng gán lưu ở the_rfid.json. Mã cư dân phải có sẵn trong cu_dan.json (demo.py dang-ky).
UID in ra (4 byte, 8 ký tự hex in hoa) cũng là mã để nhập vào ô "Mã UID thẻ RFID" trên web
(thay cho drivers/scan_card_tool.py của edge_gateway cũ).
"""
import argparse
import json
import os
import time

import _goc  # noqa: F401
import phan_cung as pc

FILE = "the_rfid.json"


def doc(f):
    return json.load(open(f, encoding="utf-8")) if os.path.exists(f) else {}


ap = argparse.ArgumentParser()
ap.add_argument("--gan", metavar="MA_CU_DAN")
ap.add_argument("--xem", action="store_true")
ap.add_argument("--ghi-de", action="store_true", help="cho phép gán lại thẻ đã gán cho người khác")
a = ap.parse_args()

bang = doc(FILE)
cu_dan = doc("cu_dan.json")
if a.xem:
    for uid, ma in bang.items():
        print(f"  {uid} → {ma} ({cu_dan.get(ma, {}).get('ten', 'CHƯA ĐĂNG KÝ')})")
    raise SystemExit
if a.gan and a.gan not in cu_dan:
    raise SystemExit(f"Mã {a.gan} chưa có trong cu_dan.json. Đăng ký trước bằng demo.py dang-ky.")

r = pc.DauDocTheThat()          # cố ý KHÔNG giả lập: script này để kiểm tra phần cứng
print("Đưa thẻ lại gần đầu đọc (cách 0–3 cm)...  Ctrl+C để dừng")
try:
    while True:
        uid = r.doc(0.2)
        if not uid:
            continue
        ma = bang.get(uid)
        print(f"[{time.strftime('%H:%M:%S')}] UID {uid}" + (f" (đã gán cho {ma})" if ma else "") + "  ← mã nhập web")
        if a.gan:
            if ma and ma != a.gan and not a.ghi_de:
                # Thẻ vẫn nằm trên đầu đọc từ lần gán trước (vd chạy nối 2 lệnh bằng &&)
                print(f"   ! Thẻ này đang gán cho {ma} – {cu_dan.get(ma, {}).get('ten', '?')}. "
                      f"Bỏ thẻ ra, đưa thẻ KHÁC vào (muốn gán lại thẻ này thì thêm --ghi-de)")
                continue
            for u in [u for u, m in bang.items() if m == a.gan]:
                del bang[u]                     # 1 cư dân chỉ giữ 1 thẻ
            bang[uid] = a.gan
            with open(FILE, "w", encoding="utf-8") as f:
                json.dump(bang, f, ensure_ascii=False, indent=2)
            print(f"→ Đã gán UID {uid} cho {a.gan} – {cu_dan[a.gan]['ten']}")
            break
except KeyboardInterrupt:
    pass
finally:
    r.dong()
