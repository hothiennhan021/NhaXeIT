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
os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())

import config as cf                                   # noqa: E402
import nhat_ky_loi as nk                              # noqa: E402
import phan_cung as pc                                # noqa: E402
from luu_tru import doc_json, ghi_json, thu_muc_ramdisk, don_vong_dem_tep  # noqa: E402

FILE_THE_RFID = "the_rfid.json"
FILE_TRONG_BAI_SERVER = "trong_bai_server.json"   # chế độ --server + chiều tu_dong: thẻ nào đang ở trong

# Lý do (demo.py) → dòng 2 của thông báo cho người gửi xe
LY_DO_HIEN = [
    ("thẻ không hợp lệ", "Thẻ không hợp lệ"),
    ("đang có xe trong bãi", "Thẻ đang có xe trong bãi"),
    ("không thấy mặt", "Nhìn vào camera rồi quẹt lại"),
    ("chưa có lượt vào", "Thẻ chưa có lượt vào"),
    ("đều không đạt", "Biển số và khuôn mặt không khớp"),
]
CHO = "MỜI QUẸT THẺ"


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
    cap = cv2.VideoCapture(cam_mat, cv2.CAP_V4L2)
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

    return TramAI(cam_bien, cam_mat)


class BoDocTruocBienSo:
    """Đọc trước suy đoán (Speculation – Lecture 3.2): khi trạm đang rảnh và camera phát hiện xe vừa tiến vào
    vùng nhìn (ROI chuyển động rồi ổn định), chạy trước YOLO biển số và giữ kết quả trong TTL ~1,8 s.
    Lúc người lái vươn tay quẹt thẻ RFID, kết quả đã có sẵn trong bộ nhớ đệm (0 ms suy luận trên đường găng)."""

    def __init__(self, cam_bien, mo_hinh_bs, co_dang_ban):
        self.cam = cam_bien
        self.bs = mo_hinh_bs
        self.dang_ban = co_dang_ban
        self._khoa = threading.Lock()
        self._dung = threading.Event()
        self._dem = None                # (mono_ts, anh_bgr, kq_dict)
        self._roi_truoc = None
        self._vua_chuyen_dong = False
        threading.Thread(target=self._vong_lap, daemon=True, name="doc_truoc_bs").start()

    def lay(self):
        ttl = float(getattr(cf, "DOC_TRUOC_TTL_GIAY", 1.8))
        with self._khoa:
            if self._dem is None:
                return None, None
            ts, anh, kq = self._dem
            self._dem = None
        if time.monotonic() - ts <= ttl and kq.get("thay_bien") and kq.get("dung_dinh_dang"):
            return anh, kq
        return None, None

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
            if self.dang_ban.is_set() or not getattr(self.cam, "ok", True):
                continue
            try:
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
                if not can_chay or self.dang_ban.is_set():
                    continue
                kq = self.bs.chay(anh)
                if kq.get("thay_bien") and kq.get("dung_dinh_dang") and not self.dang_ban.is_set():
                    with self._khoa:
                        self._dem = (time.monotonic(), anh, kq)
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
        # mồi trước để lượt quẹt thẻ đầu tiên của buổi demo không bị chậm (S-11)
        t = time.perf_counter()
        anh = cb.chup()
        self.ai.bs.chay(anh)
        self.ai.km.vector(cm.chup() if self.hai_cam else anh)
        print(f"Đã chạy mồi mô hình ({(time.perf_counter() - t) * 1000:.0f} ms)")

        self.giam_sat = cl.GiamSat(cb, cm, self.hai_cam, self.dau_doc)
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
            self.bo_doc_truoc = BoDocTruocBienSo(self.ai.cam_bien, self.ai.bs, self._dang_xu_ly)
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
            anh_san, kq_san = self.bo_doc_truoc.lay() if self.bo_doc_truoc else (None, None)
            if cd is not None and cd.get("khoa"):               # S-06: thẻ bị khoá
                kq, ly_do = "TU_CHOI", "thẻ bị khoá"
                self.stage_cuoi = {}
                print(f"[{chieu.upper()}] Thẻ {the} – {cd['ten']} → TỪ CHỐI (thẻ bị khoá)")
                dong2 = "Thẻ bị khoá"
            else:
                try:
                    kq = (self.ai.xe_vao(the, anh_bien_san=anh_san, kq_bien_san=kq_san) if chieu == "vao"
                          else self.ai.xe_ra(the, anh_bien_san=anh_san, kq_bien_san=kq_san))
                    self.stage_cuoi = dict(getattr(self.ai, "stage_cuoi", {}) or {})
                except self.cl.CameraLoi as e:                   # camera đang tự mở lại
                    print(f"[CAMERA] {e}")
                    self.tb.hien("TỪ CHỐI", "Camera lỗi – liên hệ bảo vệ")
                    return self._an_toan("ghi do_tre.csv", self.ghi_do_tre,
                                         chieu, uid, the, "LOI", str(e), (time.perf_counter() - t0) * 1000, "KHONG")
                ly_do = self.ai.ly_do_cuoi
                dong2 = ly_do_hien(ly_do)
        finally:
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
        """MODULE DỰ PHÒNG khi mất server: ưu tiên bộ nhớ đệm đã đồng bộ tự động từ Neon (edge_cache_server.json),
        nếu thẻ chưa có trong bộ đệm đồng bộ thì rơi về dữ liệu cục bộ (the_rfid.json → cu_dan.json → vector_mau)."""
        from khuon_mat import sim_km
        uid_hoa = str(uid).strip().upper()

        with self._khoa_cache_sv:
            cd_sv = self._cache_sv_cards.get(uid_hoa)
            nguong_km_pct = self._cache_sv_face_thresh

        if cd_sv is not None:
            ten_cd = cd_sv["full_name"]
            can_ho = cd_sv.get("apartment") or ""
            if cd_sv.get("status") != "active":
                return {"result": "DENIED", "reason": "Thẻ đang bị khóa (cục bộ)", "user": ten_cd, "apartment": can_ho}
            sim_bs_val = self.me.ty_le_bien(cd_sv.get("plate_number"), tt["plate"])
            if sim_bs_val >= self.me.NGUONG_BIEN_SERVER:
                return {"result": "ALLOWED", "reason": "Biển số khớp (cache biên)", "user": ten_cd,
                        "apartment": can_ho, "sim_bs": sim_bs_val, "auth": "OFFLINE_CACHE"}
            v = tt["face_vec"]
            if v is None and tt.get("anh_mat") is not None:
                tt["face_vec"] = v = self.ai.km.vector(tt["anh_mat"])
                if "stage_ms" in tt:
                    tt["stage_ms"]["mat_ms"] = round(float(getattr(self.ai.km, "thoi_gian_ms", 0.0)), 1)
            embs = cd_sv.get("embeddings") or []
            if v is not None and embs:
                s = max(sim_km(v, mau) for mau in embs)
                if s * 100.0 >= nguong_km_pct:
                    return {"result": "ALLOWED", "reason": f"Khuôn mặt khớp (cache biên, {s * 100:.1f}%)",
                            "user": ten_cd, "apartment": can_ho, "sim_bs": sim_bs_val,
                            "sim_km": round(s * 100.0, 2), "auth": "OFFLINE_CACHE"}
                return {"result": "DENIED", "reason": f"Biển số lệch ({sim_bs_val}%) & khuôn mặt không khớp ({s * 100:.1f}%)"}
            return {"result": "DENIED", "reason": f"Biển số không khớp ({sim_bs_val}%) và thiếu dữ liệu mặt"}

        # Dự phòng cấp 2: dữ liệu gán tĩnh trên Pi (khi chưa từng kết nối server)
        self.ai.nap_lai_cu_dan()
        ma = (bang if bang is not None else self._bang_the_rfid()).get(uid_hoa)
        cd = self.ai.cu_dan.get(ma) if ma else None
        if cd is None:
            return {"result": "DENIED", "reason": "Thẻ không hợp lệ (cục bộ)"}
        if cd.get("khoa"):
            return {"result": "DENIED", "reason": "Thẻ đang bị khóa (cục bộ)", "user": cd["ten"]}
        sim_bs = self.me.ty_le_bien(cd.get("bien_so"), tt["plate"])     # cùng công thức Levenshtein với server
        if sim_bs >= self.me.NGUONG_BIEN_SERVER:
            return {"result": "ALLOWED", "reason": "Biển số khớp (cục bộ)", "user": cd["ten"],
                    "sim_bs": sim_bs, "auth": "OFFLINE_CACHE"}
        v = tt["face_vec"]
        if v is None and tt.get("anh_mat") is not None:        # server mode chưa lấy mặt (biển rõ) → lấy bù & lưu vào tt
            tt["face_vec"] = v = self.ai.km.vector(tt["anh_mat"])
            if "stage_ms" in tt:
                tt["stage_ms"]["mat_ms"] = round(float(getattr(self.ai.km, "thoi_gian_ms", 0.0)), 1)
        mau = self.ai.mau.get(ma)
        if v is not None and mau is not None:
            s = sim_km(v, mau)
            if s >= 0.35:
                return {"result": "ALLOWED", "reason": f"Khuôn mặt khớp (cục bộ, {s:.2f})", "user": cd["ten"],
                        "sim_bs": sim_bs, "sim_km": s * 100, "auth": "OFFLINE_CACHE"}
            return {"result": "DENIED", "reason": f"Biển số lệch ({sim_bs}%) & khuôn mặt không khớp ({s:.2f})"}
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
        self.ket_noi.co_hoat_dong()
        trong = doc_json(FILE_TRONG_BAI_SERVER)
        chieu = self.chieu if self.chieu != "tu_dong" else ("ra" if uid in trong else "vao")
        huong = "IN" if chieu == "vao" else "OUT"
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
                anh_san, kq_san = self.bo_doc_truoc.lay() if self.bo_doc_truoc else (None, None)
                t_chup = time.perf_counter()
                anh, anh_mat = self.chup_an_toan()
                chup_ms = (time.perf_counter() - t_chup) * 1000
                if anh is None and anh_san is not None:
                    anh = anh_mat = anh_san
                if anh is None:                                      # cả 2 camera hỏng: không che giấu được
                    self.tb.hien("TỪ CHỐI", "Camera lỗi – liên hệ bảo vệ")
                    return self._an_toan("ghi do_tre.csv", self.ghi_do_tre, chieu, uid, ten_the, "LOI",
                                         "cả 2 camera hỏng", (time.perf_counter() - t0) * 1000, "KHONG")
                tt = self.me.thu_thap(
                    anh_san if kq_san is not None else anh,
                    anh_mat,
                    self.ai.bs,
                    self.ai.km,
                    self.goi_y_bien(uid, ten_the),
                    kq_bien_san=kq_san,
                    pool_ai=getattr(self.ai, "_pool_ai", None),
                )
                tt["anh_mat"] = anh_mat
                payload = self.me.tao_payload(uid, huong, self.gate_id, tt)

                data = None
                mang_ms = 0.0
                if self.ket_noi.online:
                    t_mang = time.perf_counter()
                    try:
                        data = self.goi_server(uid, payload)
                        if (tt.get("bo_mat") and data.get("result") == "DENIED" and not data.get("face_used")
                                and "plate_registered" in data and data.get("status") != "ignored"):
                            print("[FACE]  Server báo lệch biển và chưa có mặt → lấy vector mặt, gửi lại")
                            tt["face_vec"] = self.ai.km.vector(anh_mat)
                            tt["stage_ms"]["mat_ms"] = round(float(getattr(self.ai.km, "thoi_gian_ms", 0.0)), 1)
                            if tt["face_vec"] is not None:
                                payload = self.me.tao_payload(uid, huong, self.gate_id, tt)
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
            self._dang_xu_ly.clear()

        st = dict(tt.get("stage_ms") or {})
        st["chup_ms"] = round(chup_ms, 1)
        st["mang_ms"] = round(mang_ms, 1)
        self.stage_cuoi = st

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
            self.tb.hien("TỪ CHỐI" + (" (OFFLINE)" if auth == "OFFLINE_CACHE" else ""),
                         data["reason"] or "Server từ chối")
        print(f"    quẹt thẻ → {'lệnh mở barrier' if kq != 'TU_CHOI' else 'quyết định'}: {ms:.0f} ms [{auth}]")

        # ---- sổ sách: làm SAU khi barrier đã mở
        if auth == "OFFLINE_CACHE":
            if payload.get("face_embedding") is None and tt.get("face_vec") is not None:
                payload["face_embedding"] = tt["face_vec"].tolist()
            self._an_toan("xếp hàng đợi offline", self.ket_noi.xep_hang, payload, data["result"])
        if kq != "TU_CHOI":
            if chieu == "vao":
                trong[uid] = tt["plate"] or None
            else:
                trong.pop(uid, None)
            self._an_toan(f"ghi {FILE_TRONG_BAI_SERVER}", ghi_json, FILE_TRONG_BAI_SERVER, trong)
        self._an_toan("ghi do_tre.csv", self.ghi_do_tre, chieu, uid, ten_the, kq, data["reason"], ms, auth, st)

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
                if ve_cho_luc and time.time() >= ve_cho_luc:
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
            ve_cho_luc = time.time() + cf.THONG_BAO_GIU_GIAY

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
