"""
TRẠM NHÀ XE IT – chương trình chính chạy trên Raspberry Pi.

Quẹt thẻ RFID → đọc biển số / khuôn mặt (logic demo.py) → báo kết quả → servo mở barrier.
Không có LCD: bản có cửa sổ là tram_gui.py (xem qua VNC); tram.py in thông báo ra terminal.

  python tram.py                 # phần cứng thật; linh kiện nào chưa cắm thì tự giả lập
  python tram.py --gia-lap       # giả lập RFID + servo: gõ mã thẻ + Enter (q = thoát)
  python tram.py --chieu vao     # trạm chỉ cho xe vào (mặc định: tự đoán theo bãi xe)
  python tram.py --cam 0 --cam-mat 2   # 2 webcam: biển số /dev/video0, khuôn mặt /dev/video2
  python tram.py --cam-mat none        # ép dùng 1 camera chung
  python tram.py --server              # server quyết định (cần export DEVICE_API_KEY=...)

2 webcam (mặc định trong config.py): camera biển chỉ đọc biển, camera mặt chỉ lấy vector mặt.
Camera mặt không mở được (chưa cắm, sai số) → tự chuyển về 1 camera chung và báo trong log.

Mã thẻ: UID của thẻ RFID được đổi sang mã cư dân qua the_rfid.json (gán bằng
`python tools/thu_rfid.py --gan 002`). UID chưa gán thì dùng chính UID làm mã thẻ.
Khoá thẻ (S-06): `python tools/khoa_the.py 002`, mở lại: `--mo`.
"""
import argparse
import csv
import os
import signal
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

# Luôn chạy trong thư mục dự án (systemd, cron hay gọi từ chỗ khác đều được)
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())

import config as cf                                   # noqa: E402
import nhat_ky_loi as nk                              # noqa: E402
import phan_cung as pc                                # noqa: E402
from luu_tru import (                                 # noqa: E402
    KHOA_TRONG_BAI,
    doc_json,
    don_vong_dem_tep,
    ghi_json,
    tang_phien_trong_bai,
    thu_muc_ramdisk,
)

FILE_THE_RFID = "the_rfid.json"
FILE_TRONG_BAI_SERVER = "trong_bai_server.json"   # chế độ --server + chiều tu_dong: thẻ nào đang ở trong
_TEP_KHOA_TRAM = None

# Lý do (demo.py) → dòng 2 của thông báo cho người gửi xe
LY_DO_HIEN = [
    ("thẻ không hợp lệ", "Thẻ không hợp lệ"),
    ("đang có xe trong bãi", "Thẻ đang có xe trong bãi"),
    ("không thấy mặt", "Nhìn vào camera rồi quẹt lại"),
    ("không đúng chủ thẻ", "Khuôn mặt không khớp chủ thẻ"),
    ("chưa có lượt vào", "Thẻ chưa có lượt vào"),
    ("khác xe đăng ký", "Biển xe ra khác xe đăng ký"),
    ("đều không đạt", "Biển số và khuôn mặt không khớp"),
]
CHO = "MỜI QUẸT THẺ"


def giu_khoa_don_thuc(duong="/tmp/nhaxe_tram.lock"):
    """Khóa độc quyền tiến trình trạm trên Linux (flock): nếu dịch vụ systemd đang chạy mà người dùng bấm
    nhầm thêm biểu tượng Desktop / chay_tram.sh, bản thứ hai thoát êm (mã 0) thay vì tranh camera/SPI."""
    global _TEP_KHOA_TRAM
    if os.name != "posix" or _TEP_KHOA_TRAM is not None:
        return
    try:
        import fcntl
        fp = open(duong, "a+", encoding="utf-8")
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            fp.close()
            print(f"[TRẠM] Đã có tiến trình trạm đang chạy (giữ {duong}) → thoát an toàn mã 0.", flush=True)
            raise SystemExit(0)
        fp.seek(0)
        fp.truncate()
        fp.write(f"{os.getpid()}\n")
        fp.flush()
        _TEP_KHOA_TRAM = fp
    except SystemExit:
        raise
    except Exception:                                 # noqa: BLE001
        pass


def ly_do_hien(ly_do):
    for khoa, chu in LY_DO_HIEN:
        if khoa in ly_do:
            return chu
    return ly_do


def kieu_cam(s):
    """--cam 0 | --cam /dev/v4l/by-id/... | --cam-mat none"""
    if s is None or str(s).lower() in ("none", "-", ""):
        return None
    return int(s) if str(s).isdigit() else str(s)


def ten_cam(c):
    return f"/dev/video{c}" if isinstance(c, int) else str(c)


def chon_cam_mat(cam_bien, cam_mat):
    """Thử mở camera mặt trước khi nạp AI. Không được thì dùng chung camera biển."""
    if cam_mat is None or cam_mat == cam_bien:
        return None
    import cv2
    backend = cv2.CAP_V4L2 if os.name == "posix" else cv2.CAP_ANY
    cap = cv2.VideoCapture(cam_mat, backend)
    ok = cap.isOpened() and cap.read()[0]
    cap.release()
    if not ok:
        print(f"[CAMERA] Không mở được camera mặt {ten_cam(cam_mat)} → dùng chung camera biển "
              f"{ten_cam(cam_bien)}. Xem lại: v4l2-ctl --list-devices")
        return None
    return cam_mat


def them_tuy_chon_server(ap):
    ap.add_argument("--server", action="store_true",
                    help="server quyết định (luồng main_edge.py); cần biến môi trường DEVICE_API_KEY")
    ap.add_argument("--gate-id", type=int, default=1, help="mã cổng trên server (1: làn vào, 2: làn ra)")


def _ghi_anh_nen_khoi_tao():
    """Luồng ghi ảnh chạy ưu tiên thấp (Linux): không giành CPU với mô hình AI của lượt kế tiếp."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
    except (AttributeError, OSError):
        pass


def tao_tram_ai(cam_bien, cam_mat):
    """Import trễ: demo.py kéo theo ultralytics/insightface (mất vài giây)."""
    import demo

    ram_dir = thu_muc_ramdisk("anh_tam", getattr(cf, "DUNG_RAMDISK", True))
    if ram_dir:
        demo.THU_MUC_ANH = ram_dir
        print(f"[RAMDISK] Lưu vòng đệm ảnh tạm tại {ram_dir} (tmpfs trên RAM – chống mòn thẻ microSD)")

    def ghi_anh(duong, anh):
        try:
            demo.cv2.imwrite(duong, anh)
            if ram_dir:
                don_vong_dem_tep(ram_dir, getattr(cf, "SO_ANH_RAM_TOI_DA", 120))
        except Exception as e:                            # noqa: BLE001
            print(f"[ẢNH] Không ghi được {duong}: {e}", flush=True)

    class TramAI(demo.Demo):
        """Giữ nguyên Demo, chỉ bắt thêm lý do cuối cùng để hiện lên màn hình."""
        ly_do_cuoi = ""
        _ghi_nen = None

        def luu_anh(self, ten, anh):
            """Ảnh bằng chứng được ghi ở luồng nền: xe không phải chờ mã hoá JPEG + ghi thẻ nhớ (2 ảnh lúc vào,
            1–2 ảnh lúc ra, ~10–30 ms/ảnh trên Pi) trước khi barrier mở. Đường dẫn trả về ngay như cũ."""
            duong = os.path.join(demo.THU_MUC_ANH, ten)
            if self._ghi_nen is None:
                self._ghi_nen = ThreadPoolExecutor(1, thread_name_prefix="ghi_anh",
                                                   initializer=_ghi_anh_nen_khoi_tao)
            self._ghi_nen.submit(ghi_anh, duong, anh)
            return duong

        def dong(self):
            if self._ghi_nen is not None:
                self._ghi_nen.shutdown(wait=True)              # ghi nốt ảnh còn trong hàng đợi
            super().dong()

        def ket_thuc(self, chieu, the, ten, bien_doc, bien_vao, s_bs, s_km, luong, kq, ly_do, t0):
            self.ly_do_cuoi, self.luong_cuoi = ly_do, luong
            return super().ket_thuc(chieu, the, ten, bien_doc, bien_vao, s_bs, s_km, luong, kq, ly_do, t0)

        def nap_lai_cu_dan(self):
            """Đăng ký/khoá thẻ trong lúc trạm đang chạy vẫn có hiệu lực, không cần khởi động lại."""
            st = os.stat(demo.FILE_CU_DAN) if os.path.exists(demo.FILE_CU_DAN) else None
            dau_vet = (st.st_mtime_ns, st.st_size, st.st_ino) if st else None
            if dau_vet != getattr(self, "_mtime_cd", None):
                self._mtime_cd = dau_vet
                self.cu_dan = demo.doc_json(demo.FILE_CU_DAN)
                self.mau = {t: demo.np.load(cd["vector_mau"]) for t, cd in self.cu_dan.items()
                            if os.path.exists(cd.get("vector_mau") or "")}

    return TramAI(cam_bien, cam_mat, cho_phuc_hoi_cam=True)


class BoDocTruocBienSo:
    """Đọc trước suy đoán có kiểm chứng thẻ khung (Speculation + Tag Verification – Lecture 3.2):
    khi trạm đang rảnh, barrier đã đóng ổn định và camera phát hiện xe vừa tiến vào vùng nhìn, chạy trước YOLO
    biển số và giữ trong TTL ~1,8 s. Lúc quẹt thẻ RFID, đối chiếu vùng biển số với khung hiện tại (< 0,3 ms):
    khớp vị trí thì commit ngay (0 ms suy luận trên đường găng), lệch xe (nối đuôi/đổi biển) thì squash để đọc lại."""

    def __init__(self, cam_bien, mo_hinh_bs, co_dang_ban, barrier=None):
        self.cam = cam_bien
        self.bs = mo_hinh_bs
        self.dang_ban = co_dang_ban
        self.barrier = barrier
        self._khoa = threading.Lock()
        self._dung = threading.Event()
        self._dem = None                # (mono_ts_chup, anh_bgr, kq_dict)
        self._roi_truoc = None
        self._vua_chuyen_dong = False
        threading.Thread(target=self._vong_lap, daemon=True, name="doc_truoc_bs").start()

    def _thiet_bi_san_sang(self):
        if not getattr(self.cam, "ok", True):
            return False
        if self.barrier is not None:
            if hasattr(self.barrier, "dang_mo") and self.barrier.dang_mo():
                return False
            luc_dong = getattr(self.barrier, "luc_dong_cuoi", 0.0)
            if luc_dong > 0 and (time.monotonic() - luc_dong) < 1.0:
                return False
        return True

    def _cong_ranh(self):
        return (not self.dang_ban.is_set()) and self._thiet_bi_san_sang()

    def lay(self, anh_hien_tai):
        ttl = float(getattr(cf, "DOC_TRUOC_TTL_GIAY", 1.8))
        sai_khac_max = float(getattr(cf, "DOC_TRUOC_SAI_KHAC_HOP_TOI_DA", 18.0))
        with self._khoa:
            if self._dem is None:
                return None, None
            ts, anh_san, kq = self._dem
            self._dem = None
        if (anh_hien_tai is None or anh_san is None or anh_hien_tai.shape != anh_san.shape
                or time.monotonic() - ts > ttl or not (kq.get("thay_bien") and kq.get("dung_dinh_dang"))):
            return None, None
        khung = kq.get("khung")
        if not khung or len(khung) != 4:
            return None, None
        x1, y1, x2, y2 = khung
        c_san = anh_san[y1:y2, x1:x2]
        c_moi = anh_hien_tai[y1:y2, x1:x2]
        if c_san.size == 0 or c_moi.size != c_san.size:
            return None, None
        import cv2
        import numpy as np
        g1 = cv2.cvtColor(cv2.resize(c_san, (64, 32)), cv2.COLOR_BGR2GRAY)
        g2 = cv2.cvtColor(cv2.resize(c_moi, (64, 32)), cv2.COLOR_BGR2GRAY)
        diff = cv2.absdiff(g1, g2)
        # Kiểm tra đồng thời độ lệch trung bình VÀ phân vị 95% cục bộ (bắt cả trường hợp 2 biển chỉ khác 1–2 chữ số)
        if float(np.mean(diff)) > min(sai_khac_max, 18.0) or float(np.percentile(diff, 95)) > 45.0:
            return None, None
        return anh_san, kq

    def xoa(self):
        with self._khoa:
            self._dem = None

    def dong(self):
        self._dung.set()

    def _vong_lap(self):
        import cv2
        import numpy as np
        chu_ky = float(getattr(cf, "DOC_TRUOC_CHU_KY_GIAY", 0.25))
        nguong = float(getattr(cf, "DOC_TRUOC_NGUONG_CHUYEN_DONG", 4.0))
        while not self._dung.wait(chu_ky):
            if not self._thiet_bi_san_sang():
                self.xoa()
                continue
            if self.dang_ban.is_set():
                continue
            try:
                ts_chup = time.monotonic()
                anh = self.cam.chup()
                h, w = anh.shape[:2]
                vung = anh[int(h * 0.15): int(h * 0.85), int(w * 0.15): int(w * 0.85)]
                nho = cv2.cvtColor(cv2.resize(vung, (160, 90)), cv2.COLOR_BGR2GRAY)
                if self._roi_truoc is None:
                    self._roi_truoc = nho
                    continue
                sai_khac = float(np.mean(cv2.absdiff(nho, self._roi_truoc)))
                self._roi_truoc = nho
                co_chuyen_dong = sai_khac >= nguong
                can_chay = co_chuyen_dong or self._vua_chuyen_dong
                self._vua_chuyen_dong = co_chuyen_dong
                if not can_chay or not self._cong_ranh():
                    continue
                kq = self.bs.chay(anh)
                if kq.get("thay_bien") and kq.get("dung_dinh_dang") and self._cong_ranh():
                    with self._khoa:
                        self._dem = (ts_chup, anh, kq)
            except Exception:                             # noqa: BLE001
                pass


class Tram:
    def __init__(self, a):
        self.chieu = a.chieu
        print("=== TRẠM NHÀ XE IT (V2) ===")
        self.tb = pc.tao_bang_thong_bao()
        self.tb.hien("NHÀ XE IT", "Đang khởi động...")
        self.barrier = pc.tao_barrier(a.gia_lap)            # đóng ngay khi khởi tạo
        self.dau_doc = pc.tao_dau_doc(a.gia_lap)
        print(f"RFID: {self.dau_doc.ten} | Barrier: {self.barrier.ten} | chiều: {self.chieu}")
        self.ai = None
        self.server = None
        self.bien_server = {}          # UID → biển đăng ký do server trả về (plate_registered): gợi ý bỏ qua mặt
        self._luc_cho_qua = {}         # UID → lúc được cho qua gần nhất (chống quẹt lặp)
        self._dang_xu_ly = threading.Event()
        self.bo_doc_truoc = None
        self.stage_cuoi = {}
        self._khoa_cache_sv = threading.Lock()
        self._cache_sv_cards = {}
        self._cache_sv_face_thresh = 35.0
        self._cache_sv_synced = False
        if getattr(a, "server", False):
            import main_edge as me                               # nạp trễ: chỉ chế độ server cần requests
            self.me = me
            self.server = me.tao_session()
            self.gate_id = a.gate_id
            print(f"[SERVER] Quyết định bởi server: {me.SERVER_URL} | cổng #{self.gate_id}")

    def khoi_dong_ai(self, a):
        cam_mat = chon_cam_mat(a.cam, a.cam_mat)
        self.hai_cam = cam_mat is not None
        print(f"[CAMERA] biển số: {ten_cam(a.cam)} | khuôn mặt: "
              + (ten_cam(cam_mat) if self.hai_cam else "dùng chung camera biển"))
        self.ai = tao_tram_ai(a.cam, cam_mat)
        self.ai.nap_lai_cu_dan()

        # ---- Chịu lỗi: camera tự phục hồi (bọc CameraNen), giám sát thiết bị, kết nối server
        import chiu_loi as cl
        self.cl = cl
        cb = cl.CameraTuPhucHoi("camera_bien", a.cam, self.ai.cam_bien)
        cm = cl.CameraTuPhucHoi("camera_mat", cam_mat, self.ai.cam_mat) if self.hai_cam else cb
        self.cam_bien, self.cam_mat = cb, cm                # camera thật: giao diện xem trước + giám sát
        if self.hai_cam and not self.server:
            # Chế độ tại trạm: demo.py gọi thẳng camera → bọc dư phòng để hỏng 1 camera vẫn phục vụ được
            # (chế độ server đã có chup_an_toan)
            self.ai.cam_bien, self.ai.cam_mat = cl.CameraDuPhong(cb, cm), cl.CameraDuPhong(cm, cb)
        else:
            self.ai.cam_bien, self.ai.cam_mat = cb, cm

        # Chạy mồi 1 lần: lần suy luận đầu tiên của NCNN/onnxruntime chậm hơn ~300–400 ms,
        # mồi trước để lượt quẹt thẻ đầu tiên của buổi demo không bị chậm (S-11); an toàn cả khi 1 hoặc 2 camera chưa cắm lúc bật máy
        import numpy as np
        t = time.perf_counter()
        anh_b_moi, anh_m_moi = None, None
        if cb.ok:
            try:
                anh_b_moi = cb.chup()
            except self.cl.CameraLoi:
                anh_b_moi = None
        if self.hai_cam and cm.ok:
            try:
                anh_m_moi = cm.chup()
            except self.cl.CameraLoi:
                anh_m_moi = None
        anh_bs = anh_b_moi if anh_b_moi is not None else (anh_m_moi if anh_m_moi is not None else np.zeros((480, 640, 3), np.uint8))
        anh_km = anh_m_moi if anh_m_moi is not None else anh_bs
        self.ai.bs.chay(anh_bs)
        self.ai.km.vector(anh_km)
        print(f"Đã chạy mồi mô hình ({(time.perf_counter() - t) * 1000:.0f} ms)")

        self.giam_sat = cl.GiamSat(cb, cm, self.hai_cam, self.dau_doc, barrier=self.barrier)
        if self.server:
            self.nap_cache_server()
            self.ket_noi = cl.KetNoiServer(
                self.server,
                self.me.SERVER_URL,
                self.me.post_gate_event,
                gate_id=self.gate_id,
                lay_trang_thai_fn=self.giam_sat.trang_thai,
                on_cache_sync=self.nap_cache_server,
            )
        else:
            self.ket_noi = None
        if getattr(cf, "DOC_TRUOC_BIEN_SO", True):
            self.bo_doc_truoc = BoDocTruocBienSo(self.ai.cam_bien, self.ai.bs, self._dang_xu_ly, barrier=self.barrier)
        # Trạm sẵn sàng: nếu lần trước tiến trình chết (chay_tram.sh ghi FAILURE) thì đây là FIXED
        nk.da_sua("tien_trinh", "trạm khởi động lại xong, sẵn sàng phục vụ")
        nk.mo_phien("server" if self.server else "tại trạm")

    def nap_cache_server(self):
        """Nạp bộ nhớ đệm cư dân đã đồng bộ từ Neon (edge_cache_server.json) lên RAM để quyết định Offline tức thì."""
        import numpy as np
        d = doc_json(getattr(cf, "FILE_EDGE_CACHE", "edge_cache_server.json"))
        if not isinstance(d, dict) or not isinstance(d.get("cards"), dict):
            return
        cards_ram = {}
        for uid, info in d["cards"].items():
            if not isinstance(info, dict):
                continue
            embs = []
            for raw_v in info.get("embeddings") or []:
                try:
                    arr = np.asarray(raw_v, dtype=np.float32)
                    if arr.shape == (512,):
                        embs.append(arr)
                except Exception:
                    pass
            cards_ram[str(uid).strip().upper()] = {
                "status": info.get("status", "active"),
                "full_name": info.get("full_name", uid),
                "apartment": info.get("apartment", ""),
                "plate_number": info.get("plate_number", ""),
                "embeddings": embs,
            }
        with self._khoa_cache_sv:
            self._cache_sv_cards = cards_ram
            self._cache_sv_synced = bool(d.get("synced_from_server") or ("profile_hash" in d))
            try:
                self._cache_sv_face_thresh = float(d.get("face_threshold", 35.0))
            except (TypeError, ValueError):
                self._cache_sv_face_thresh = 35.0

    def trang_thai(self):
        """Cho giao diện: ONLINE / OFFLINE (dự phòng) / thiết bị nào đang hỏng."""
        tt = self.giam_sat.trang_thai() if getattr(self, "giam_sat", None) else {}
        tt["online"] = self.ket_noi.online if getattr(self, "ket_noi", None) else None
        tt["cho_gui"] = self.ket_noi.so_cho_gui() if getattr(self, "ket_noi", None) else 0
        return tt

    # ------------------------------------------------------------ xe trong bãi (cho giao diện)
    def xe_trong_bai(self):
        """{mã hiển thị: biển số} – chế độ tại trạm lấy từ bai_xe.json, chế độ server từ bộ nhớ cục bộ."""
        if self.server:
            with KHOA_TRONG_BAI:
                return doc_json(FILE_TRONG_BAI_SERVER)
        return {t: l.get("bien_so") for t, l in list(self.ai.bai_xe.items())}   # luồng xử lý có thể đang sửa

    # ------------------------------------------------------------ tiện ích
    @staticmethod
    def _an_toan(viec, ham, *a):
        """Sổ sách SAU khi đã có kết quả (barrier có thể đã mở): lỗi ghi đĩa/thẻ nhớ không được ném ra ngoài,
        vì vòng lặp sẽ coi là lỗi lượt và đóng barrier ngay trước mặt xe vừa được cho qua."""
        try:
            ham(*a)
        except Exception as e:                            # noqa: BLE001
            print(f"[LƯU TRỮ] Lỗi khi {viec}: {type(e).__name__}: {e} (kết quả lượt này không đổi)", flush=True)

    @staticmethod
    def _bang_the_rfid():
        return {str(u).strip().upper(): str(m).strip() for u, m in doc_json(FILE_THE_RFID).items()}

    def quet_lap(self, uid):
        """Thẻ vừa được cho qua < CHONG_QUET_LAP_GIAY trước → bỏ qua (không xử lý thành chiều ngược lại)."""
        luc = self._luc_cho_qua.get(uid)
        if luc is not None and time.monotonic() - luc < cf.CHONG_QUET_LAP_GIAY:
            print(f"\n--- Bỏ qua quẹt lặp thẻ {uid} (vừa được cho qua {time.monotonic() - luc:.1f} s trước)")
            return True
        return False

    # ------------------------------------------------------------ 1 lượt quẹt
    def xu_ly(self, uid):
        uid = (uid or "").strip()
        if not uid:
            return
        bang = self._bang_the_rfid()
        if self.server:
            uid_hoa = uid.upper()
            theo_ma = {m.upper(): u for u, m in bang.items()}
            uid = theo_ma[uid_hoa] if uid_hoa not in bang and uid_hoa in theo_ma else uid_hoa
            if self.quet_lap(uid):
                return
            return self.xu_ly_server(uid, bang)
        uid_hoa = uid.upper()
        if uid_hoa in bang:
            uid = uid_hoa
        if self.quet_lap(uid):
            return
        t0 = time.perf_counter()
        the = bang.get(uid_hoa, uid)
        self.ai.nap_lai_cu_dan()
        cd = self.ai.cu_dan.get(the)
        chieu = self.chieu if self.chieu != "tu_dong" else ("ra" if the in self.ai.bai_xe else "vao")
        print(f"\n--- Quẹt thẻ UID {uid}" + (f" → mã {the}" if the != uid else "") + f" | chiều {chieu.upper()}")
        self.tb.hien("ĐANG XỬ LÝ...", "Xe vào" if chieu == "vao" else "Xe ra")

        self._dang_xu_ly.set()
        try:
            if cd is not None and cd.get("khoa"):               # S-06: thẻ bị khoá
                kq, ly_do = "TU_CHOI", "thẻ bị khoá"
                self.stage_cuoi = {}
                print(f"[{chieu.upper()}] Thẻ {the} – {cd['ten']} → TỪ CHỐI (thẻ bị khoá)")
                dong2 = "Thẻ bị khoá"
            else:
                try:
                    t_chup_b = time.perf_counter()
                    anh_hien_tai = self.ai.cam_bien.chup()
                    chup_bien_ms = (time.perf_counter() - t_chup_b) * 1000
                    _, kq_san = self.bo_doc_truoc.lay(anh_hien_tai) if self.bo_doc_truoc else (None, None)
                    kq = (self.ai.xe_vao(the, anh_bien_san=anh_hien_tai, kq_bien_san=kq_san) if chieu == "vao"
                          else self.ai.xe_ra(the, anh_bien_san=anh_hien_tai, kq_bien_san=kq_san))
                    st_ai = dict(getattr(self.ai, "stage_cuoi", {}) or {})
                    if st_ai:
                        st_ai["chup_ms"] = round(float(st_ai.get("chup_ms", 0.0)) + chup_bien_ms, 1)
                    self.stage_cuoi = st_ai
                except self.cl.CameraLoi as e:                   # camera đang tự mở lại
                    print(f"[CAMERA] {e}")
                    self.tb.hien("TỪ CHỐI", "Camera lỗi – liên hệ bảo vệ")
                    return self._an_toan("ghi do_tre.csv", self.ghi_do_tre,
                                         chieu, uid, the, "LOI", str(e), (time.perf_counter() - t0) * 1000, "KHONG")
                ly_do = self.ai.ly_do_cuoi
                dong2 = ly_do_hien(ly_do)
        finally:
            if self.bo_doc_truoc:
                self.bo_doc_truoc.xoa()
            self._dang_xu_ly.clear()

        if kq in ("CHO_VAO", "CHO_RA"):
            self.barrier.mo()
            ms = (time.perf_counter() - t0) * 1000           # S-11: quẹt thẻ → lệnh mở barrier
            self._luc_cho_qua[uid] = time.monotonic()
            ten = cd["ten"] if cd else the
            self.tb.hien("CHO VÀO" if kq == "CHO_VAO" else "CHO RA", ten)
        else:
            ms = (time.perf_counter() - t0) * 1000
            self.tb.hien("TỪ CHỐI", dong2)
        print(f"    quẹt thẻ → {'lệnh mở barrier' if kq != 'TU_CHOI' else 'quyết định'}: {ms:.0f} ms")
        self._an_toan("ghi do_tre.csv", self.ghi_do_tre, chieu, uid, the, kq, ly_do, ms, "TAI_TRAM", self.stage_cuoi)

    # ------------------------------------------------------------ chế độ server + dự phòng
    def chup_an_toan(self):
        """Dư thừa không gian: camera nào hỏng thì lấy khung của camera còn lại.
        Trả về (ảnh biển, ảnh mặt); cả 2 hỏng → (None, None)."""
        def chup(cam):
            try:
                return cam.chup()
            except self.cl.CameraLoi:
                return None
        anh = chup(self.ai.cam_bien)
        anh_mat = chup(self.ai.cam_mat) if self.hai_cam else anh
        return (anh if anh is not None else anh_mat), (anh_mat if anh_mat is not None else anh)

    def quyet_dinh_cuc_bo(self, uid, tt, bang=None):
        """MODULE DỰ PHÒNG khi mất server:
        - Nếu trạm đã từng đồng bộ với Neon (edge_cache_server.json có synced_from_server), dùng bộ đệm này làm
          nguồn chân lý duy nhất (thẻ đã xóa/thu hồi trên server sẽ bị từ chối ngay, KHÔNG rơi về cu_dan.json cũ).
        - Chỉ khi trạm chưa từng kết nối server lần nào mới dùng dữ liệu gán tĩnh (the_rfid.json → cu_dan.json)."""
        from khuon_mat import sim_km
        uid_hoa = str(uid).strip().upper()
        chieu_luot = tt.get("chieu")
        bien_doc = tt.get("plate") or ""

        with self._khoa_cache_sv:
            cd_sv = self._cache_sv_cards.get(uid_hoa)
            nguong_km_pct = self._cache_sv_face_thresh
            da_dong_bo_sv = getattr(self, "_cache_sv_synced", False)

        # Kiểm tra chống quay vòng thẻ (Anti-Passback) khi trạm cấu hình làn cố định (--chieu vao / --chieu ra)
        if self.chieu in ("vao", "ra"):
            with KHOA_TRONG_BAI:
                trong_hien = doc_json(FILE_TRONG_BAI_SERVER)
            if self.chieu == "vao" and uid_hoa in trong_hien:
                return {"result": "DENIED", "reason": "Xe đang được ghi nhận trong bãi (cục bộ)", "auth": "OFFLINE_CACHE"}
            if self.chieu == "ra" and da_dong_bo_sv and uid_hoa not in trong_hien:
                return {"result": "DENIED", "reason": "Thẻ chưa có lượt vào hợp lệ (cục bộ)", "auth": "OFFLINE_CACHE"}

        if cd_sv is not None:
            ten_cd = cd_sv["full_name"]
            can_ho = cd_sv.get("apartment") or ""
            if cd_sv.get("status") != "active":
                return {"result": "DENIED", "reason": "Thẻ đang bị khóa (cục bộ)", "user": ten_cd, "apartment": can_ho}
            bien_dk_sv = cd_sv.get("plate_number") or ""
            sim_bs_val = self.me.ty_le_bien(bien_dk_sv, bien_doc)
            if sim_bs_val >= self.me.NGUONG_BIEN_SERVER:
                return {"result": "ALLOWED", "reason": "Biển số khớp (cache biên)", "user": ten_cd,
                        "apartment": can_ho, "sim_bs": sim_bs_val, "auth": "OFFLINE_CACHE"}
            if (chieu_luot == "ra" and not tt.get("clahe_rescued") and bien_dk_sv and bien_doc
                    and self.me.la_bien_vn(bien_doc) and sim_bs_val < self.me.NGUONG_BIEN_XUNG_DOT):
                return {"result": "DENIED", "reason": f"Biển xe ra ({bien_doc}) khác xe đăng ký ({bien_dk_sv})",
                        "user": ten_cd, "apartment": can_ho, "sim_bs": sim_bs_val, "auth": "OFFLINE_CACHE"}
            v = tt["face_vec"]
            if v is None and tt.get("anh_mat") is not None:
                tt["face_vec"] = v = self.ai.km.vector(tt["anh_mat"])
                if "stage_ms" in tt:
                    tt["stage_ms"]["mat_ms"] = round(float(getattr(self.ai.km, "thoi_gian_ms", 0.0)), 1)
            embs = cd_sv.get("embeddings") or []
            if v is not None and embs:
                s_pct = round(float(max(sim_km(v, mau) for mau in embs)) * 100.0, 2)
                if s_pct >= nguong_km_pct:
                    return {"result": "ALLOWED", "reason": f"Khuôn mặt khớp (cache biên, {s_pct:.1f}%)",
                            "user": ten_cd, "apartment": can_ho, "sim_bs": sim_bs_val,
                            "sim_km": s_pct, "auth": "OFFLINE_CACHE"}
                return {"result": "DENIED", "reason": f"Biển số lệch ({sim_bs_val}%) & khuôn mặt không khớp ({s_pct:.1f}%)"}
            return {"result": "DENIED", "reason": f"Biển số không khớp ({sim_bs_val}%) và thiếu dữ liệu mặt"}

        if da_dong_bo_sv:
            return {"result": "DENIED", "reason": "Thẻ không hợp lệ hoặc đã thu hồi (cache biên)", "auth": "OFFLINE_CACHE"}

        # Dự phòng cấp 2: dữ liệu gán tĩnh trên Pi (chỉ dùng khi trạm chưa từng đồng bộ server lần nào)
        self.ai.nap_lai_cu_dan()
        ma = (bang if bang is not None else self._bang_the_rfid()).get(uid_hoa)
        cd = self.ai.cu_dan.get(ma) if ma else None
        if cd is None:
            return {"result": "DENIED", "reason": "Thẻ không hợp lệ (cục bộ)"}
        if cd.get("khoa"):
            return {"result": "DENIED", "reason": "Thẻ đang bị khóa (cục bộ)", "user": cd["ten"]}
        bien_dk_cb = cd.get("bien_so") or ""
        sim_bs = self.me.ty_le_bien(bien_dk_cb, bien_doc)               # cùng công thức Levenshtein với server
        if sim_bs >= self.me.NGUONG_BIEN_SERVER:
            return {"result": "ALLOWED", "reason": "Biển số khớp (cục bộ)", "user": cd["ten"],
                    "sim_bs": sim_bs, "auth": "OFFLINE_CACHE"}
        if (chieu_luot == "ra" and not tt.get("clahe_rescued") and bien_dk_cb and bien_doc
                and self.me.la_bien_vn(bien_doc) and sim_bs < self.me.NGUONG_BIEN_XUNG_DOT):
            return {"result": "DENIED", "reason": f"Biển xe ra ({bien_doc}) khác xe đăng ký ({bien_dk_cb})",
                    "user": cd["ten"], "sim_bs": sim_bs, "auth": "OFFLINE_CACHE"}
        v = tt["face_vec"]
        if v is None and tt.get("anh_mat") is not None:        # server mode chưa lấy mặt (biển rõ) → lấy bù & lưu vào tt
            tt["face_vec"] = v = self.ai.km.vector(tt["anh_mat"])
            if "stage_ms" in tt:
                tt["stage_ms"]["mat_ms"] = round(float(getattr(self.ai.km, "thoi_gian_ms", 0.0)), 1)
        mau = self.ai.mau.get(ma)
        if v is not None and mau is not None:
            s_pct = round(float(sim_km(v, mau)) * 100.0, 2)
            if s_pct >= 35.0:
                return {"result": "ALLOWED", "reason": f"Khuôn mặt khớp (cục bộ, {s_pct:.1f}%)", "user": cd["ten"],
                        "sim_bs": sim_bs, "sim_km": s_pct, "auth": "OFFLINE_CACHE"}
            return {"result": "DENIED", "reason": f"Biển số lệch ({sim_bs}%) & khuôn mặt không khớp ({s_pct:.1f}%)"}
        return {"result": "DENIED", "reason": f"Biển số không khớp ({sim_bs}%) và không thấy mặt"}

    def goi_y_bien(self, uid, ma):
        """Biển đăng ký của thẻ để đoán server có khớp biển không (bỏ qua tính mặt khi chắc khớp).
        Ưu tiên biển server trả về / đồng bộ trong cache biên, không có thì lấy cu_dan.json."""
        uid_hoa = str(uid).strip().upper()
        if uid_hoa in self.bien_server:
            return self.bien_server[uid_hoa]
        with self._khoa_cache_sv:
            cd_sv = self._cache_sv_cards.get(uid_hoa)
        if cd_sv and cd_sv.get("plate_number"):
            return cd_sv["plate_number"]
        if ma:
            self.ai.nap_lai_cu_dan()
            return (self.ai.cu_dan.get(ma) or {}).get("bien_so")
        return None

    def goi_server(self, uid, payload):
        data = self.me.gui_su_kien(self.server, payload, so_lan=1,
                                   timeout=(cf.SERVER_CONNECT_TIMEOUT_GIAY, cf.SERVER_TIMEOUT_GIAY))
        if "plate_registered" in data:
            self.bien_server[uid] = data["plate_registered"]
        return data

    def xu_ly_server(self, uid, bang=None):
        """Luồng chính: Pi đọc biển/mặt rồi gửi server, server quyết định (main_edge.py).
        Mất server → module dự phòng quyết_định_cục_bộ, xếp hàng đợi, gửi bù khi có mạng (Module A/B + Switch)."""
        t0 = time.perf_counter()
        ts_su_kien = time.time()
        self.ket_noi.co_hoat_dong()
        if self.chieu == "tu_dong" and not os.path.exists(FILE_TRONG_BAI_SERVER) and self.ket_noi.online:
            # Nếu người dùng vừa chạy rm -f trong_bai_server.json trước buổi test, đồng bộ nhanh trạng thái từ server
            # bằng chính session của luồng cổng (không tranh chấp self.session và không chờ luồng nền)
            try:
                self.ket_noi.dong_bo_cache(session_rieng=self.server)
            except Exception:
                pass
        with KHOA_TRONG_BAI:
            trong_dau = doc_json(FILE_TRONG_BAI_SERVER)
        chieu = self.chieu if self.chieu != "tu_dong" else ("ra" if uid in trong_dau else "vao")
        huong = "IN" if chieu == "vao" else "OUT"
        che_do_lan = "auto" if self.chieu == "tu_dong" else "fixed"
        bang = bang if bang is not None else self._bang_the_rfid()
        ten_the = bang.get(uid, "")
        if not ten_the:
            with self._khoa_cache_sv:
                ten_the = (self._cache_sv_cards.get(uid) or {}).get("full_name", "")
        print(f"\n--- Quẹt thẻ UID {uid}" + (f" ({ten_the})" if ten_the else "") + f" | chiều {chieu.upper()} | server")
        self.tb.hien("ĐANG XỬ LÝ...", ("Xe vào" if chieu == "vao" else "Xe ra")
                     + (" · đang hỏi server" if self.ket_noi.online else " · OFFLINE"))

        self._dang_xu_ly.set()
        try:
            with self.ket_noi.uu_tien_cong():
                t_chup = time.perf_counter()
                anh, anh_mat = self.chup_an_toan()
                chup_ms = (time.perf_counter() - t_chup) * 1000
                if anh is None:                                      # cả 2 camera hỏng: tuyệt đối không dùng khung cũ
                    self.tb.hien("TỪ CHỐI", "Camera lỗi – liên hệ bảo vệ")
                    return self._an_toan("ghi do_tre.csv", self.ghi_do_tre, chieu, uid, ten_the, "LOI",
                                         "cả 2 camera hỏng", (time.perf_counter() - t0) * 1000, "KHONG")
                _, kq_san = self.bo_doc_truoc.lay(anh) if self.bo_doc_truoc else (None, None)
                tt = self.me.thu_thap(
                    anh,
                    anh_mat,
                    self.ai.bs,
                    self.ai.km,
                    self.goi_y_bien(uid, ten_the),
                    kq_bien_san=kq_san,
                    pool_ai=getattr(self.ai, "_pool_ai", None),
                )
                tt["anh_mat"] = anh_mat
                tt["chieu"] = chieu
                payload = self.me.tao_payload(uid, huong, self.gate_id, tt, lane_mode=che_do_lan, occurred_at=ts_su_kien)

                data = None
                mang_ms = 0.0
                if self.ket_noi.online:
                    t_mang = time.perf_counter()
                    try:
                        data = self.goi_server(uid, payload)
                        bien_dk_sv = data.get("plate_registered") or ""
                        xung_dot_bien_ra = (
                            chieu == "ra"
                            and not tt.get("clahe_rescued")
                            and bien_dk_sv
                            and tt.get("plate")
                            and self.me.la_bien_vn(tt["plate"])
                            and self.me.ty_le_bien(bien_dk_sv, tt["plate"]) < self.me.NGUONG_BIEN_XUNG_DOT
                        )
                        if (tt.get("bo_mat") and data.get("result") == "DENIED" and not data.get("face_used")
                                and "plate_registered" in data and data.get("status") != "ignored"
                                and not xung_dot_bien_ra):
                            print("[FACE]  Server báo lệch biển và chưa có mặt → lấy vector mặt, gửi lại")
                            tt["face_vec"] = self.ai.km.vector(anh_mat)
                            tt["stage_ms"]["mat_ms"] = round(float(getattr(self.ai.km, "thoi_gian_ms", 0.0)), 1)
                            if tt["face_vec"] is not None:
                                payload = self.me.tao_payload(uid, huong, self.gate_id, tt,
                                                              lane_mode=che_do_lan, occurred_at=ts_su_kien)
                                data = self.goi_server(uid, payload)
                        mang_ms = (time.perf_counter() - t_mang) * 1000
                    except PermissionError as e:
                        print(f"[ERROR] {e}")
                        self.tb.hien("LỖI HỆ THỐNG", "Sai khoá thiết bị – liên hệ bảo vệ")
                        return self._an_toan("ghi do_tre.csv", self.ghi_do_tre, chieu, uid, ten_the, "LOI",
                                             "sai key", (time.perf_counter() - t0) * 1000, "KHONG")
                    except self.me.requests.exceptions.RequestException as e:
                        mang_ms = (time.perf_counter() - t_mang) * 1000
                        ma = getattr(getattr(e, "response", None), "status_code", None)
                        ly_do = e.__class__.__name__ + (f" HTTP {ma}" if ma else "")
                        print(f"[NET] Không gọi được server ({ly_do}) → quyết định cục bộ")
                        self.ket_noi.danh_dau_mat_mang(ly_do)
                        data = None
                if data is not None:
                    auth = "FACE_BACKUP" if data.get("face_used") else "ALPR_PRIMARY"
                else:
                    data = self.quyet_dinh_cuc_bo(uid, tt, bang)
                    print(f"[CỤC BỘ] {data['result']} | {data['reason']}")
                    auth = "OFFLINE_CACHE"
        finally:
            if self.bo_doc_truoc:
                self.bo_doc_truoc.xoa()
            self._dang_xu_ly.clear()

        st = dict(tt.get("stage_ms") or {})
        st["chup_ms"] = round(chup_ms, 1)
        st["mang_ms"] = round(mang_ms, 1)
        self.stage_cuoi = st

        ly_do_ket_qua = data.get("reason") or data.get("message") or ("Cho qua" if data["result"] == "ALLOWED" else "Server từ chối")
        nhan = " (DỰ PHÒNG)" if auth != "ALPR_PRIMARY" else ""
        if data["result"] == "ALLOWED":
            self.barrier.mo()
            ms = (time.perf_counter() - t0) * 1000
            self._luc_cho_qua[uid] = time.monotonic()
            kq = "CHO_VAO" if chieu == "vao" else "CHO_RA"
            ten = str(data.get("user") or ten_the or uid)
            self.tb.hien(("CHO VÀO" if chieu == "vao" else "CHO RA") + nhan,
                         ten + (f" · căn {data['apartment']}" if data.get("apartment") else ""))
        else:
            ms = (time.perf_counter() - t0) * 1000
            kq = "TU_CHOI"
            self.tb.hien("TỪ CHỐI" + (" (OFFLINE)" if auth == "OFFLINE_CACHE" else ""), ly_do_ket_qua)
        print(f"    quẹt thẻ → {'lệnh mở barrier' if kq != 'TU_CHOI' else 'quyết định'}: {ms:.0f} ms [{auth}]")

        # ---- sổ sách: làm SAU khi barrier đã mở (không ảnh hưởng độ trễ mở cổng)
        if kq == "TU_CHOI" or auth == "OFFLINE_CACHE":
            gio_anh = datetime.fromtimestamp(ts_su_kien).strftime("%Y%m%d_%H%M%S")
            self._an_toan("lưu ảnh bằng chứng", self.ai.luu_anh, f"{gio_anh}_{uid}_{chieu}_{kq.lower()}.jpg", anh)
        if auth == "OFFLINE_CACHE":
            if payload.get("face_embedding") is None and tt.get("face_vec") is not None:
                payload["face_embedding"] = tt["face_vec"].tolist()
            self._an_toan("xếp hàng đợi offline", self.ket_noi.xep_hang, payload, data["result"])

        def _cap_nhat_trong_bai():
            with KHOA_TRONG_BAI:
                tang_phien_trong_bai()
                trong_hien = doc_json(FILE_TRONG_BAI_SERVER)
                if auth != "OFFLINE_CACHE" and "is_inside" in data:
                    if data["is_inside"]:
                        trong_hien[uid] = tt["plate"] or data.get("plate_registered") or None
                    else:
                        trong_hien.pop(uid, None)
                    ghi_json(FILE_TRONG_BAI_SERVER, trong_hien)
                elif kq != "TU_CHOI":
                    if chieu == "vao":
                        trong_hien[uid] = tt["plate"] or None
                    else:
                        trong_hien.pop(uid, None)
                    ghi_json(FILE_TRONG_BAI_SERVER, trong_hien)

        self._an_toan(f"ghi {FILE_TRONG_BAI_SERVER}", _cap_nhat_trong_bai)
        self._an_toan("ghi do_tre.csv", self.ghi_do_tre, chieu, uid, ten_the, kq, ly_do_ket_qua, ms, auth, st)

    COT_DO_TRE = [
        "thoi_gian", "chieu", "uid", "the", "ket_qua", "ly_do", "ms_quet_den_barrier", "auth_method",
        "chup_ms", "bien_ms", "ky_tu_ms", "mat_ms", "mang_ms", "spec_hit",
    ]

    @classmethod
    def ghi_do_tre(cls, chieu, uid, the, kq, ly_do, ms, auth="TAI_TRAM", stage=None):
        """auth_method: ALPR_PRIMARY (biển số) / FACE_BACKUP (mặt) / OFFLINE_CACHE (mất server)
        / TAI_TRAM (chế độ trạm tự quyết) / KHONG (không phục vụ được – tính vào Availability theo lượt)."""
        if os.path.exists(cf.FILE_DO_TRE):
            with open(cf.FILE_DO_TRE, encoding="utf-8") as f:
                dong_dau = f.readline().strip().split(",")
            if dong_dau != cls.COT_DO_TRE:                            # đóng file trước khi đổi tên (an toàn cả trên Windows)
                os.replace(cf.FILE_DO_TRE, cf.FILE_DO_TRE.replace(".csv", f"_cu_{int(time.time())}.csv"))
        moi = not os.path.exists(cf.FILE_DO_TRE)
        st = stage or {}
        with open(cf.FILE_DO_TRE, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if moi:
                w.writerow(cls.COT_DO_TRE)
            w.writerow([
                datetime.now().isoformat(timespec="seconds"),
                chieu, uid, the, kq, ly_do, round(ms), auth,
                st.get("chup_ms", ""), st.get("bien_ms", ""), st.get("ky_tu_ms", ""),
                st.get("mat_ms", ""), st.get("mang_ms", ""), st.get("spec_hit", ""),
            ])

    # ------------------------------------------------------------ vòng lặp
    def chay(self):
        self.tb.hien("NHÀ XE IT", CHO)
        if isinstance(self.dau_doc, pc.DauDocTheGiaLap):
            print("Gõ mã thẻ (hoặc UID) rồi Enter để giả lập quẹt thẻ. q = thoát.")
        ve_cho_luc = None
        while True:
            uid = self.dau_doc.doc(0.1)
            if uid is None:
                if ve_cho_luc and time.monotonic() >= ve_cho_luc:
                    self.tb.hien("NHÀ XE IT", CHO)
                    ve_cho_luc = None
                continue
            if uid.lower() in ("q", "quit", "thoat"):
                break
            try:
                self.xu_ly(uid)
            except Exception:
                traceback.print_exc()
                self.barrier.dong()                          # lỗi thì barrier đứng yên ở trạng thái đóng
                self.tb.hien("LỖI HỆ THỐNG", "Quẹt lại thẻ")
            ve_cho_luc = time.monotonic() + cf.THONG_BAO_GIU_GIAY

    def dong(self, binh_thuong=True):
        # Dừng bộ đọc trước, giám sát & gửi bù TRƯỚC khi đóng phiên và tắt thiết bị (không ghi nhầm FAILURE lúc đang tắt)
        for dv in (getattr(self, "bo_doc_truoc", None), getattr(self, "giam_sat", None), getattr(self, "ket_noi", None)):
            if dv is not None and hasattr(dv, "dong"):
                try:
                    dv.dong()
                except Exception:
                    pass
        if getattr(self, "server", None) is not None and hasattr(self.server, "close"):
            try:
                self.server.close()
            except Exception:
                pass
        if binh_thuong and self.ai is not None:
            try:
                nk.dong_phien()
            except Exception:
                pass
        for buoc in (self.barrier.tat, lambda: self.tb.hien("NHÀ XE IT", "Tạm ngừng"),
                     self.dau_doc.dong, getattr(self.ai, "dong", lambda: None)):
            try:
                buoc()
            except Exception:
                pass


def main():
    ap = argparse.ArgumentParser(description="Trạm Nhà xe IT")
    ap.add_argument("--gia-lap", action="store_true", help="giả lập RFID (bàn phím) và servo (in ra)")
    ap.add_argument("--chieu", choices=["tu_dong", "vao", "ra"], default=cf.CHIEU)
    ap.add_argument("--cam", type=kieu_cam, default=cf.CAM_BIEN, help="camera biển số (số hoặc đường dẫn)")
    ap.add_argument("--cam-mat", type=kieu_cam, default=cf.CAM_MAT, help="camera khuôn mặt; none = dùng chung")
    them_tuy_chon_server(ap)
    a = ap.parse_args()
    giu_khoa_don_thuc()

    # systemctl stop gửi SIGTERM → đổi thành KeyboardInterrupt để chạy khối finally (đóng barrier)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    tram = None
    try:
        tram = Tram(a)
        tram.khoi_dong_ai(a)
        tram.chay()
    except KeyboardInterrupt:
        print("\nDừng trạm.")
    finally:
        if tram is not None:
            tram.dong()


if __name__ == "__main__":
    main()
