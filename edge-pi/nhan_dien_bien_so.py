"""
Nhận diện biển số end-to-end trên Raspberry Pi 4 (Nhóm Nhà xe IT).

Chuỗi xử lý: ảnh (camera C270 hoặc file) -> phát hiện biển số (yolo26n)
-> cắt vùng biển -> phát hiện ký tự (yolov10n) -> xếp ký tự (1 hoặc 2 dòng)
-> hậu kỳ theo vị trí -> kiểm tra định dạng -> (tùy chọn) Sim_BS.

Cách chạy (trong venv, thư mục ~/nhaxe):
  python nhan_dien_bien_so.py --source 0 --n 20            # camera C270
  python nhan_dien_bien_so.py --source anh.jpg             # 1 ảnh
  python nhan_dien_bien_so.py --source datasets/bien_so/test/images --n 30
  python nhan_dien_bien_so.py --source 0 --so-sanh 59X123456   # tính Sim_BS
"""
import argparse
import glob
import os
import re
import threading
import time

import cv2
import numpy as np

MO_HINH_BIEN = "models/bien_so_yolo26n_ncnn_model"
MO_HINH_KY_TU = "models/ky_tu_yolov10n_ncnn_model"
IMGSZ = 640
CONF_BIEN = 0.25
CONF_KY_TU = 0.25
LE_CAT = 0.05            # nới khung biển thêm 5% mỗi phía trước khi cắt

# Hậu kỳ theo vị trí (biển VN: 2 số tỉnh + seri + 4-5 số)
CHU_SANG_SO = {"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1",
               "B": "8", "S": "5", "Z": "2", "G": "6"}
SO_SANG_CHU = {"0": "D", "8": "B", "5": "S", "2": "Z", "6": "G", "1": "T"}
DONG_TREN = re.compile(r"^\d{2}[A-Z][A-Z0-9]$")        # 29AB, 59X1
DONG_DUOI = re.compile(r"^\d{4,5}$")                   # 75341, 1234
MOT_DONG = re.compile(r"^\d{2}[A-Z][A-Z0-9]?\d{4,5}$")  # 51A12345, 51AB12345


# ---------------------------------------------------------------- camera
class CameraNen:
    """Luồng nền chỉ lấy khung ra khỏi bộ đệm camera (grab, KHÔNG giải mã) để bộ đệm
    luôn mới. Khi cần ảnh mới giải mã đúng 1 khung (retrieve, ~10-20 ms).
    Giải mã liên tục 1280x720 ở luồng nền làm 2 mô hình chậm thêm ~60-100 ms mỗi cái
    (đo trên Pi 4 ngày 19/11/2026), nên chỉ giải mã khi thật sự cần."""
    def __init__(self, chi_so=0, doi_giay=3.0):
        backend = cv2.CAP_V4L2 if os.name == "posix" else cv2.CAP_ANY
        self.cap = cv2.VideoCapture(chi_so, backend)
        for ten_prop in ("CAP_PROP_OPEN_TIMEOUT_MSEC", "CAP_PROP_READ_TIMEOUT_MSEC"):
            prop = getattr(cv2, ten_prop, None)
            if prop is not None:
                try:
                    self.cap.set(prop, 2000)
                except Exception:
                    pass
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)     # C270: tối đa 1280x720
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not self.cap.isOpened():
            self.cap.release()
            raise SystemExit("Không mở được camera. Kiểm tra: ls /dev/video*")
        self.co_khung, self.chay_tiep = False, True
        self._da_giai_phong = False
        self.luc_khung = 0.0                # epoch giây lúc grab gần nhất (ghi mốc sự kiện ft_log.db)
        self.luc_khung_mono = 0.0           # đồng hồ đơn điệu monotonic (chống nhảy giờ NTP khi phát hiện treo)
        self.khoa = threading.Lock()
        threading.Thread(target=self._doc, daemon=True).start()
        doi_giay = max(0.05, float(doi_giay))
        if doi_giay >= 2.0:
            time.sleep(doi_giay)            # khởi động lạnh: đợi camera tự chỉnh sáng đầy đủ
        else:
            # Mở lại nóng (CameraTuPhucHoi): cảm biến giữ phơi sáng nhanh, thoát sớm ngay khi có khung
            # để giảm hơn một nửa MTTR camera mà vẫn cho tối đa 2 s nếu USB khởi tạo chậm.
            t_bd = time.monotonic()
            han = t_bd + max(doi_giay, 2.0)
            while time.monotonic() < han:
                da_du_min = (time.monotonic() - t_bd) >= doi_giay
                if self.co_khung and da_du_min:
                    break
                time.sleep(0.05)
        if not self.co_khung:
            self.dong()                     # dừng luồng grab + nhả thiết bị: lần tự mở lại sau không bị EBUSY
            raise SystemExit("Không đọc được khung hình từ camera")

    def _doc(self):
        while self.chay_tiep:
            with self.khoa:
                if not self.chay_tiep or self._da_giai_phong:
                    break
                ok = self.cap.grab()        # chờ khung mới, không giải mã
                if not self.chay_tiep and not self._da_giai_phong:
                    self._da_giai_phong = True
                    self.cap.release()
                    break
            if ok:
                self.co_khung = True
                self.luc_khung = time.time()
                self.luc_khung_mono = time.monotonic()
            else:
                time.sleep(0.01)

    def chup(self):
        lay = self.khoa.acquire(timeout=1.5)  # giới hạn chờ tối đa 1,5 s để CameraDuPhong chuyển mạch ngay nếu V4L2 grab kẹt
        if not lay:
            raise SystemExit("Camera không phản hồi quá 1,5 s khi chụp khung hình")
        try:
            if self._da_giai_phong:
                raise SystemExit("Camera đã đóng")
            ok, f = self.cap.retrieve()     # giải mã khung vừa lấy
        finally:
            self.khoa.release()
        if not ok:
            raise SystemExit("Không đọc được khung hình từ camera")
        return f

    def dong(self):
        """Dừng luồng grab rồi nhả camera TRONG khoá: tuyệt đối không gọi cap.release() ngoài khoá khi luồng
        _doc còn kẹt trong ioctl V4L2 (sẽ gây SIGSEGV bộ đệm mmap); khi grab() thoát, _doc sẽ tự nhả thiết bị."""
        self.chay_tiep = False
        lay = self.khoa.acquire(timeout=2.0)
        if lay:
            try:
                if not self._da_giai_phong:
                    self._da_giai_phong = True
                    self.cap.release()
            finally:
                self.khoa.release()


# ------------------------------------------------------------ xử lý ký tự
def tach_dong(hop):
    """Tách ký tự thành 1 hoặc 2 dòng, chịu được biển bị xoay đến khoảng ±40°.
    Thử các góc xoay, chọn góc mà 2 dòng cách nhau rõ nhất và mỗi dòng thẳng nhất.
    Trả về (danh sách dòng, mỗi dòng là chỉ số ký tự đã xếp trái -> phải)."""
    n = len(hop)
    cx = (hop[:, 0] + hop[:, 2]) / 2
    cy = (hop[:, 1] + hop[:, 3]) / 2
    cao = float(np.median(hop[:, 3] - hop[:, 1])) if n else 1.0
    # Tính cùng lúc cho cả 81 góc bằng ma trận (trước đây lặp từng góc, ~45-90 ms trên Pi)
    goc = np.deg2rad(np.arange(-40, 41))
    yr = -np.sin(goc)[:, None] * cx + np.cos(goc)[:, None] * cy      # (81 góc, n)
    goc_1_dong = goc[int(np.argmin(yr.std(axis=1)))]
    dong = None
    if n >= 6:
        tt = np.argsort(yr, axis=1)
        ys = np.take_along_axis(yr, tt, axis=1)                         # đã sắp theo trục dọc
        c1 = np.cumsum(ys, axis=1)
        c2 = np.cumsum(ys ** 2, axis=1)
        k = np.arange(3, n - 2)                                         # mỗi dòng ít nhất 3 ký tự
        tb_t = c1[:, k - 1] / k
        std_t = np.sqrt(np.maximum(c2[:, k - 1] / k - tb_t ** 2, 0))
        tb_d = (c1[:, -1:] - c1[:, k - 1]) / (n - k)
        std_d = np.sqrt(np.maximum((c2[:, -1:] - c2[:, k - 1]) / (n - k) - tb_d ** 2, 0))
        kc = ys[:, k] - ys[:, k - 1]
        hop_le = (kc > 0.6 * cao) & (np.maximum(std_t, std_d) < 0.3 * cao)
        if np.any(hop_le):
            diem = np.where(hop_le, kc - (std_t + std_d), -np.inf)
            a, j = np.unravel_index(int(np.argmax(diem)), diem.shape)
            t, kk = goc[a], k[j]
            dong = [tt[a, :kk], tt[a, kk:]]
    if dong is None:
        t = goc_1_dong
        dong = [np.arange(n)]
    xr = np.cos(t) * cx + np.sin(t) * cy
    return [d[np.argsort(xr[d])] for d in dong]


def xep_ky_tu(hop, nhan):
    """Trả về danh sách chuỗi theo dòng, ví dụ ['29AB', '75341'] hoặc ['51A12345']."""
    if len(nhan) == 0:
        return []
    return ["".join(nhan[i] for i in d) for d in tach_dong(hop)]


def _sua(c, kieu):
    if kieu == "so":
        return CHU_SANG_SO.get(c, c)
    if kieu == "chu":
        return SO_SANG_CHU.get(c, c)
    return c


def hau_ky(dong):
    """Sửa lỗi theo vị trí. Biển 2 dòng: dòng trên 'SS C X' (2 số, 1 chữ, 1 chữ/số),
    dòng dưới toàn số. Biển 1 dòng: 2 số, 1 chữ, 1 chữ/số, còn lại là số."""
    dong = [re.sub(r"[^A-Z0-9]", "", d.upper()) for d in dong]
    kieu_tren = ["so", "so", "chu", "bat_ky"]
    if len(dong) == 2:
        tren = "".join(_sua(c, kieu_tren[i] if i < 4 else "bat_ky") for i, c in enumerate(dong[0]))
        duoi = "".join(_sua(c, "so") for c in dong[1])
        return [tren, duoi]
    if len(dong) == 1:
        return ["".join(_sua(c, kieu_tren[i] if i < 4 else "so") for i, c in enumerate(dong[0]))]
    return dong


def dung_dinh_dang(dong):
    if len(dong) == 2:
        return bool(DONG_TREN.match(dong[0]) and DONG_DUOI.match(dong[1]))
    if len(dong) == 1:
        return bool(MOT_DONG.match(dong[0]))
    return False


def levenshtein(a, b):
    truoc = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        hien = [i]
        for j, cb in enumerate(b, 1):
            hien.append(min(truoc[j] + 1, hien[j - 1] + 1, truoc[j - 1] + (ca != cb)))
        truoc = hien
    return truoc[-1]


def _tang_tuong_phan_bien_clahe(vung_bgr):
    """Tăng tương phản cục bộ trên kênh độ chói L (không gian LAB) để cứu biển số bị tối hoặc chói đèn."""
    lab = cv2.cvtColor(vung_bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(4, 4))
    return cv2.cvtColor(cv2.merge((clahe.apply(l_chan), a_chan, b_chan)), cv2.COLOR_LAB2BGR)


def sim_bs(a, b):
    if not a and not b:
        return 1.0
    return 1 - levenshtein(a, b) / max(len(a), len(b))


def _doc_imgsz_metadata(duong_mo_hinh, mac_dinh=IMGSZ):
    """Đọc kích thước imgsz đã xuất trong metadata.yaml của gói NCNN (ví dụ 320 hoặc 416 cho m_ky_tu)."""
    meta = os.path.join(duong_mo_hinh, "metadata.yaml")
    if not os.path.isfile(meta):
        return mac_dinh
    try:
        with open(meta, encoding="utf-8") as fp:
            noi_dung = fp.read()
        m = re.search(r"imgsz\s*:\s*\[?\s*(\d{2,4})", noi_dung)
        if m:
            val = int(m.group(1))
            if 128 <= val <= 1280:
                return val
    except OSError:
        pass
    return mac_dinh


# ------------------------------------------------------------- pipeline
class NhanDienBienSo:
    def __init__(self, imgsz_ky_tu=None):
        from ultralytics import YOLO
        if imgsz_ky_tu is None:
            try:
                import config as _cf
                imgsz_ky_tu = getattr(_cf, "IMGSZ_KY_TU", None)
            except Exception:
                imgsz_ky_tu = None
        self.imgsz_bien = IMGSZ
        self.imgsz_ky_tu = int(imgsz_ky_tu) if imgsz_ky_tu else _doc_imgsz_metadata(MO_HINH_KY_TU, IMGSZ)
        self._bat_clahe = True
        try:
            import config as _cf_c
            self._bat_clahe = bool(getattr(_cf_c, "BAT_CLAHE_BIEN_TOI", True))
        except Exception:
            self._bat_clahe = True
        self._khoa_chay = threading.Lock()
        self.m_bien = YOLO(MO_HINH_BIEN, task="detect")
        self.m_ky_tu = YOLO(MO_HINH_KY_TU, task="detect")
        ten = {v: k for k, v in self.m_bien.names.items()}
        if "plate" not in ten:
            raise SystemExit(f"Không thấy lớp 'plate' trong {self.m_bien.names}")
        self.lop_bien = ten["plate"]
        print(f"Lớp ký tự ({len(self.m_ky_tu.names)} lớp, imgsz_ky_tu={self.imgsz_ky_tu}):",
              list(self.m_ky_tu.names.values()))
        # khởi động (lần chạy đầu luôn chậm)
        gia = np.zeros((480, 640, 3), np.uint8)
        self.m_bien(gia, imgsz=self.imgsz_bien, verbose=False)
        self.m_ky_tu(gia, imgsz=self.imgsz_ky_tu, verbose=False)

    def chay(self, anh):
        with self._khoa_chay:
            return self._chay_noi_bo(anh)

    def _chay_noi_bo(self, anh):
        t = {}
        s = time.perf_counter()
        r = self.m_bien(anh, imgsz=self.imgsz_bien, conf=CONF_BIEN, classes=[self.lop_bien], verbose=False)[0]
        t["phat_hien_bien_ms"] = (time.perf_counter() - s) * 1000
        if len(r.boxes) == 0:
            return {"thay_bien": False, **t}

        k = int(r.boxes.conf.argmax())
        x1, y1, x2, y2 = r.boxes.xyxy[k].tolist()
        conf_bien = float(r.boxes.conf[k])
        h, w = anh.shape[:2]
        dx, dy = (x2 - x1) * LE_CAT, (y2 - y1) * LE_CAT
        x1, y1 = max(0, int(x1 - dx)), max(0, int(y1 - dy))
        x2, y2 = min(w, int(x2 + dx)), min(h, int(y2 + dy))
        vung = anh[y1:y2, x1:x2]
        if vung.size == 0:
            return {"thay_bien": False, **t}

        def _giai_ma_ky_tu(anh_vung):
            s_m = time.perf_counter()
            rk_i = self.m_ky_tu(anh_vung, imgsz=self.imgsz_ky_tu, conf=CONF_KY_TU, agnostic_nms=True, verbose=False)[0]
            hop_i = rk_i.boxes.xyxy.cpu().numpy() if len(rk_i.boxes) else np.zeros((0, 4))
            nhan_i = [self.m_ky_tu.names[int(c)] for c in rk_i.boxes.cls] if len(rk_i.boxes) else []
            conf_tb_i = float(rk_i.boxes.conf.mean()) if len(rk_i.boxes) else 0.0
            conf_min_i = float(rk_i.boxes.conf.min()) if len(rk_i.boxes) else 0.0
            ocr_ms_i = (time.perf_counter() - s_m) * 1000
            s_h = time.perf_counter()
            tho_i = xep_ky_tu(hop_i, nhan_i)
            sua_i = hau_ky(tho_i)
            hop_le_i = dung_dinh_dang(sua_i)
            hk_ms_i = (time.perf_counter() - s_h) * 1000
            return nhan_i, conf_tb_i, conf_min_i, tho_i, sua_i, hop_le_i, ocr_ms_i, hk_ms_i

        nhan, conf_kt, _conf_min, tho, sua, hop_le, ocr_ms, hk_ms = _giai_ma_ky_tu(vung)
        bien1 = "".join(sua)
        dung_clahe = False

        # Chỉ kích hoạt nhánh cứu sáng LAB-CLAHE khi lượt đầu chưa khớp định dạng biển VN NHƯNG đã thấy nền tảng
        # tối thiểu 5 ký tự (biển thật bị tối/lóa một phần). Khi biển bị che kín/bùn bẩn (L1, < 5 ký tự),
        # tuyệt đối không ép CLAHE sinh biển ảo làm chặn cứng chiều RA trước khi xét FaceID dự phòng.
        if (self._bat_clahe and not hop_le and len(bien1) >= 5
                and vung.ndim == 3 and vung.shape[2] == 3 and vung.dtype == np.uint8):
            s_cl = time.perf_counter()
            vung_cl = _tang_tuong_phan_bien_clahe(vung)
            cl_ms = (time.perf_counter() - s_cl) * 1000
            nhan2, conf_kt2, conf_min2, tho2, sua2, hop_le2, ocr_ms2, hk_ms2 = _giai_ma_ky_tu(vung_cl)
            ocr_ms += cl_ms + ocr_ms2
            hk_ms += hk_ms2
            bien2 = "".join(sua2)
            dong_thuan = sim_bs(bien1, bien2) >= 0.55 and conf_kt2 >= 0.55 and conf_min2 >= 0.35
            if dong_thuan and (hop_le2 or (min(len(nhan2), 9), conf_kt2) > (min(len(nhan), 9), conf_kt)):
                nhan, conf_kt, tho, sua, hop_le = nhan2, conf_kt2, tho2, sua2, hop_le2
                dung_clahe = True

        t["nhan_dang_ky_tu_ms"] = ocr_ms
        t["hau_ky_ms"] = hk_ms
        bien = "".join(sua)

        return {"thay_bien": True, "bien_so": bien, "chuoi_tho": "-".join(tho),
                "dong": sua, "dung_dinh_dang": hop_le,
                "tin_cay_bien": round(conf_bien, 3),
                "tin_cay_ky_tu_tb": round(conf_kt, 3),
                "so_ky_tu": len(nhan), "khung": (x1, y1, x2, y2),
                "clahe_rescued": dung_clahe, **t}


def luu_anh(anh, kq, duong_dan):
    out = anh.copy()
    if kq.get("thay_bien"):
        x1, y1, x2, y2 = kq["khung"]
        cv2.rectangle(out, (x1, y1), (x2, y2), (0, 200, 0), 2)
        cv2.putText(out, kq["bien_so"], (x1, max(20, y1 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 200, 0), 2)
    cv2.imwrite(duong_dan, out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="0", help="0 = camera, hoặc đường dẫn ảnh/thư mục")
    ap.add_argument("--n", type=int, default=10, help="số lượt đo")
    ap.add_argument("--so-sanh", default=None, help="biển số lúc vào để tính Sim_BS")
    ap.add_argument("--luu", default="ket_qua_anh", help="thư mục lưu ảnh kết quả")
    a = ap.parse_args()

    os.makedirs(a.luu, exist_ok=True)
    nd = NhanDienBienSo()

    cap, ds_anh = None, []
    if a.source.isdigit():
        cap = CameraNen(int(a.source))
    elif os.path.isdir(a.source):
        ds_anh = sorted(glob.glob(os.path.join(a.source, "*.jpg")) +
                        glob.glob(os.path.join(a.source, "*.png")))[: a.n]
    else:
        ds_anh = [a.source]

    tong = []
    so_luot = a.n if cap is not None else len(ds_anh)
    for i in range(so_luot):
        s = time.perf_counter()
        anh = cap.chup() if cap is not None else cv2.imread(ds_anh[i])
        t_chup = (time.perf_counter() - s) * 1000
        kq = nd.chay(anh)
        kq["chup_anh_ms"] = t_chup
        kq["tong_ms"] = (time.perf_counter() - s) * 1000
        tong.append(kq["tong_ms"])

        if kq["thay_bien"]:
            dong = (f"[{i+1}] {kq['bien_so']:<11} thô={kq['chuoi_tho']:<11} "
                    f"định dạng={'đúng' if kq['dung_dinh_dang'] else 'SAI'} "
                    f"tin cậy biển={kq['tin_cay_bien']} ký tự={kq['tin_cay_ky_tu_tb']}")
            if a.so_sanh:
                dong += f" Sim_BS={sim_bs(kq['bien_so'], a.so_sanh.upper()):.3f}"
        else:
            dong = f"[{i+1}] KHÔNG THẤY BIỂN SỐ"
        dong += (f" | chụp {kq['chup_anh_ms']:.0f} + biển {kq['phat_hien_bien_ms']:.0f}"
                 f" + ký tự {kq.get('nhan_dang_ky_tu_ms', 0):.0f} + hậu kỳ {kq.get('hau_ky_ms', 0):.0f}"
                 f" = {kq['tong_ms']:.0f} ms")
        print(dong)
        luu_anh(anh, kq, os.path.join(a.luu, f"kq_{i+1:03d}.jpg"))

    if tong:
        tong = np.array(tong)
        print(f"\nTổng {len(tong)} lượt: trung bình {tong.mean():.0f} ms, "
              f"P95 {np.percentile(tong, 95):.0f} ms, lớn nhất {tong.max():.0f} ms")
    if cap is not None:
        cap.dong()


if __name__ == "__main__":
    main()
