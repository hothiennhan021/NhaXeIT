import cv2
import os
import sys
import time

# Cách dùng: python chup_mat.py <ten>
#   Enter      : chụp ảnh tiếp theo
#   l + Enter  : chụp lại ảnh vừa chụp
#   q + Enter  : thoát
ten = sys.argv[1]

# (tên phase, việc cần chuẩn bị, danh sách tư thế từng ảnh)
PHASE = [
    ("1. Đèn sáng, không mũ", "Ngồi đúng vị trí, BẬT ĐÈN SÁNG, không đội mũ",
     ["Nhìn thẳng"] * 4),
    ("2. Quay mặt sang TRÁI", "Quay mặt nhẹ sang TRÁI khoảng 20-30 độ (vẫn thấy cả 2 mắt)",
     ["Quay mặt sang TRÁI"] * 3),
    ("3. Quay mặt sang PHẢI", "Quay mặt nhẹ sang PHẢI khoảng 20-30 độ (vẫn thấy cả 2 mắt)",
     ["Quay mặt sang PHẢI"] * 3),
    ("4. Đội mũ bảo hiểm", "ĐỘI MŨ BẢO HIỂM (nửa đầu hoặc 3/4, lật kính lên)",
     ["Mũ - nhìn thẳng", "Mũ - nhìn thẳng", "Mũ - quay TRÁI", "Mũ - quay PHẢI"]),
    ("5. Đèn yếu, không mũ", "BỎ MŨ và TẮT BỚT ĐÈN",
     ["Đèn yếu - nhìn thẳng", "Đèn yếu - nhìn thẳng", "Đèn yếu - quay TRÁI", "Đèn yếu - quay PHẢI"]),
    ("6. Đèn yếu + mũ", "ĐỘI MŨ LẠI (vẫn để đèn yếu)",
     ["Đèn yếu + mũ - nhìn thẳng", "Đèn yếu + mũ - nhìn thẳng"]),
]
DS = [(p, chuan_bi, tu_the) for p, chuan_bi, ds in PHASE for tu_the in ds]
TONG = len(DS)

os.makedirs(f"mat/{ten}", exist_ok=True)
cap = cv2.VideoCapture(0, cv2.CAP_V4L2)
cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
if not cap.isOpened():
    raise SystemExit("Không mở được camera. Kiểm tra: ls /dev/video*")


def khung_moi(giay):
    """Đọc liên tục trong 'giay' giây (xả khung cũ, cho camera chỉnh sáng), trả khung cuối."""
    t0, khung = time.time(), None
    while time.time() - t0 < giay or khung is None:
        ok, k = cap.read()
        if ok:
            khung = k
    return khung


print(f"Chụp {TONG} ảnh cho '{ten}'. Không đeo khẩu trang, không dùng mũ fullface.")
print("Enter = chụp | l + Enter = chụp lại ảnh trước | q + Enter = thoát")
# đợi camera chỉnh sáng lần đầu
khung_moi(3)

i, phase_truoc = 0, None
while i < TONG:
    phase, chuan_bi, tu_the = DS[i]
    doi_phase = phase != phase_truoc
    if doi_phase:
        print(f"\n===== PHASE {phase} =====\n>>> Chuẩn bị: {chuan_bi}")
        phase_truoc = phase
    lenh = input(
        f"[{i+1:02d}/{TONG}] {tu_the}  (Enter để chụp) ").strip().lower()
    if lenh == "q":
        break
    if lenh == "l":
        if i == 0:
            print("   Chưa có ảnh nào để chụp lại")
            continue
        i -= 1
        phase_truoc = DS[i][0]                   # không in lại tiêu đề phase
        print(f"   Chụp lại ảnh {i+1:02d}: {DS[i][2]}")
        continue
    # đầu phase có thể vừa đổi đèn/mũ: chờ lâu hơn cho camera chỉnh sáng
    khung = khung_moi(2 if doi_phase else 0.4)
    cv2.imwrite(f"mat/{ten}/{i+1:02d}.jpg", khung)
    print(f"   Đã chụp {i+1:02d}.jpg")
    i += 1

cap.release()
print(f"\nXong: mat/{ten}/ có {i} ảnh. Nhớ BẬT LẠI ĐÈN cho người tiếp theo.")
