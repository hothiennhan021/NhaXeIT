import cv2
import os
import sys
import threading
import time

# Cách dùng: python chup_mat.py <ten>
#   Enter      : chụp ảnh tiếp theo
#   l + Enter  : chụp lại ảnh vừa chụp
#   q + Enter  : thoát
if len(sys.argv) < 2 or not sys.argv[1].strip():
    raise SystemExit("Cách dùng: python chup_mat.py <ten_nguoi>")
ten = os.path.basename(sys.argv[1].strip())
if not ten or ten in (".", ".."):
    raise SystemExit("Tên thư mục người đăng ký không hợp lệ")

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

thu_muc_dich = os.path.join("mat", ten)
os.makedirs(thu_muc_dich, exist_ok=True)


class _DocCameraCoHan:
    """Đọc camera trên luồng nền daemon để luôn áp được thời hạn đơn điệu (monotonic deadline)
    ngay cả khi VideoCapture mở thiết bị hoặc cap.read() bị treo cứng trong driver hệ điều hành."""

    def __init__(self, chi_so=0, han_mo_giay=5.0):
        self._khoa = threading.Lock()
        self._khung = None
        self._ts_khung = 0.0
        self._da_mo = threading.Event()
        self._mo_ok = False
        self._chay = True
        threading.Thread(target=self._luong_doc, args=(chi_so,), daemon=True).start()
        if not self._da_mo.wait(timeout=han_mo_giay) or not self._mo_ok:
            self._chay = False
            raise SystemExit("Không mở được camera (quá hạn hoặc thiết bị bận). Kiểm tra: ls /dev/video*")

    def _luong_doc(self, chi_so):
        backend = cv2.CAP_V4L2 if os.name == "posix" else cv2.CAP_ANY
        cap = cv2.VideoCapture(chi_so, backend)
        if not cap.isOpened():
            self._da_mo.set()
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        self._mo_ok = True
        self._da_mo.set()
        try:
            while self._chay:
                ok, k = cap.read()
                if ok and k is not None:
                    ts_m = time.monotonic()
                    with self._khoa:
                        self._khung = k
                        self._ts_khung = ts_m
                else:
                    time.sleep(0.01)
        finally:
            cap.release()

    def khung_moi(self, giay):
        t0 = time.monotonic()
        moc_on_dinh = t0 + max(0.0, float(giay))
        han_toi_da = moc_on_dinh + 4.0
        while True:
            now_m = time.monotonic()
            if now_m >= moc_on_dinh:
                with self._khoa:
                    if self._khung is not None and self._ts_khung >= moc_on_dinh:
                        return self._khung.copy()
            if now_m >= han_toi_da:
                self._chay = False
                raise SystemExit("Mất kết nối camera khi đang đọc khung hình (quá thời hạn)")
            time.sleep(0.02)

    def dong(self):
        self._chay = False


cam = _DocCameraCoHan(0)
khung_moi = cam.khung_moi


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
    tep_anh = os.path.join(thu_muc_dich, f"{i+1:02d}.jpg")
    if not cv2.imwrite(tep_anh, khung):
        print(f"   ! Không ghi được tệp {tep_anh} (kiểm tra quyền ghi / dung lượng đĩa), hãy thử chụp lại")
        continue
    print(f"   Đã chụp {i+1:02d}.jpg")
    i += 1

cam.dong()
print(f"\nXong: {thu_muc_dich}/ có {i} ảnh. Nhớ BẬT LẠI ĐÈN cho người tiếp theo.")
