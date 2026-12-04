"""
Thử servo barrier (bước 3). Servo PHẢI dùng nguồn 5V riêng, GND chung với Pi (chân 14).
  python tools/thu_servo.py              # đóng → mở → đóng 3 lần
  python tools/thu_servo.py --chinh      # gõ góc (0–180) để tìm góc đóng/mở hợp với mô hình
Tìm được góc thì ghi vào SERVO_GOC_DONG / SERVO_GOC_MO trong config.py.
Servo rung/giật hoặc Pi tự khởi động lại → kiểm tra nguồn servo, KHÔNG lấy 5V của Pi.
"""
import argparse
import time

import _goc  # noqa: F401
import config as cf
import phan_cung as pc

ap = argparse.ArgumentParser()
ap.add_argument("--chinh", action="store_true")
a = ap.parse_args()

b = pc.BarrierThat()
try:
    if a.chinh:
        print("Gõ góc rồi Enter (q = thoát).")
        while (s := input("góc> ").strip()) not in ("q", ""):
            try:
                g = float(s)
                if not 0 <= g <= 180:
                    raise ValueError
            except ValueError:
                print("Nhập số 0–180")
                continue
            b._quay(g)
    else:
        for i in range(3):
            print(f"Lần {i + 1}: MỞ {cf.SERVO_GOC_MO}°")
            b.servo.angle = cf.SERVO_GOC_MO
            time.sleep(1.5)
            print(f"        ĐÓNG {cf.SERVO_GOC_DONG}°")
            b._quay(cf.SERVO_GOC_DONG)
            time.sleep(1)
finally:
    b.tat()
    print("Đã đóng barrier, ngắt servo.")
