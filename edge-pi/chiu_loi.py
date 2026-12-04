"""
CƠ CHẾ CHỊU LỖI của trạm (Lecture 4 – bước 2 cô lập, bước 3 che giấu lỗi, tự phục hồi).

- CameraTuPhucHoi : bọc CameraNen. Camera treo/rút cáp (không có khung mới > 2 s) → đánh dấu hỏng,
                    đóng VideoCapture, tự mở lại mỗi 2 s. chup() ném CameraLoi (Exception thường)
                    thay cho SystemExit, để luồng xử lý không chết.
- GiamSat         : luồng nền 0,5 s/lần xem camera + đầu đọc thẻ, ghi MASKED_FAULT / FAILURE / FIXED.
- KetNoiServer    : luồng nền ping /api/health mỗi 5 s; mất mạng → trạm chuyển sang quyết định cục bộ
                    (MASKED_FAULT "mang"), có mạng lại → gửi bù hàng đợi offline_queue.db (FIXED).
"""
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

import nhat_ky_loi as nk

CAMERA_MAT_KHUNG_GIAY = 2.0     # không có khung mới quá thời gian này = camera hỏng
CAMERA_THU_LAI_GIAY = 2.0
PING_GIAY = 5.0                 # chu kỳ kiểm tra server
PING_TIMEOUT = 4.0


class CameraLoi(Exception):
    pass


# ============================================================ camera
class CameraTuPhucHoi:
    def __init__(self, ten, chi_so, cam=None):
        self.ten, self.chi_so, self.cam = ten, chi_so, cam
        self.hong = cam is None
        self.luc_hong = time.time() if cam is None else None     # lúc mất khung hình cuối cùng
        self._khoa = threading.Lock()
        self.chay_tiep = True
        threading.Thread(target=self._canh_gac, daemon=True).start()

    @property
    def ok(self):
        if self.hong or self.cam is None:
            return False
        if time.time() - getattr(self.cam, "luc_khung", time.time()) > CAMERA_MAT_KHUNG_GIAY:
            self._danh_dau_hong("không có khung hình mới > %.0f s" % CAMERA_MAT_KHUNG_GIAY)
            return False
        return True

    def _danh_dau_hong(self, ly_do):
        with self._khoa:
            if self.hong:
                return
            self.hong = True
            self.luc_hong = getattr(self.cam, "luc_khung", 0) or time.time()
        print(f"[CAMERA] {self.ten} hỏng: {ly_do} → tự mở lại", flush=True)

    def chup(self):
        if not self.ok:
            raise CameraLoi(f"{self.ten} đang hỏng")
        try:
            return self.cam.chup()
        except BaseException as e:                      # CameraNen ném SystemExit
            if isinstance(e, KeyboardInterrupt):
                raise
            self._danh_dau_hong(str(e))
            raise CameraLoi(f"{self.ten}: {e}") from None

    def _canh_gac(self):
        """Tự phục hồi: đóng camera hỏng, mở lại tới khi được."""
        from nhan_dien_bien_so import CameraNen
        while self.chay_tiep:
            time.sleep(0.5)
            if not self.hong:
                self.ok                                 # noqa: B018 – kiểm tra khung cũ
                continue
            cu, self.cam = self.cam, None
            if cu is not None:
                try:
                    cu.dong()
                except Exception:                       # noqa: BLE001
                    pass
            time.sleep(CAMERA_THU_LAI_GIAY)
            try:
                moi = CameraNen(self.chi_so)            # có 3 s chờ camera chỉnh sáng
            except BaseException as e:                  # noqa: BLE001
                if isinstance(e, KeyboardInterrupt):
                    raise
                continue
            self.cam, self.hong, self.luc_hong = moi, False, None
            print(f"[CAMERA] {self.ten} đã mở lại", flush=True)

    def dong(self):
        self.chay_tiep = False
        if self.cam is not None:
            self.cam.dong()


# ============================================================ giám sát thiết bị
class GiamSat:
    """Gom trạng thái thiết bị → nhật ký lỗi. Hệ thống 2 camera là dư thừa không gian:
    hỏng 1 camera = MASKED_FAULT (camera còn lại làm thay), hỏng cả 2 = FAILURE."""

    def __init__(self, cam_bien, cam_mat, hai_cam, dau_doc):
        self.cam_bien, self.cam_mat, self.hai_cam, self.dau_doc = cam_bien, cam_mat, hai_cam, dau_doc
        threading.Thread(target=self._chay, daemon=True).start()

    def _chay(self):
        while True:
            try:
                self.kiem_tra()
            except Exception as e:                      # noqa: BLE001
                print(f"[GIÁM SÁT] lỗi: {e}", flush=True)
            time.sleep(0.5)

    def kiem_tra(self):
        b = self.cam_bien.ok
        if self.hai_cam:
            m = self.cam_mat.ok
            for ten, ok, khac, cam in (("camera_bien", b, m, self.cam_bien), ("camera_mat", m, b, self.cam_mat)):
                if ok:
                    nk.da_sua(ten, "camera đã mở lại")
                elif khac:
                    nk.che(ten, "camera hỏng, dùng camera còn lại", ts=cam.luc_hong)
            if not b and not m:
                # hệ thống ngừng từ lúc camera thứ 2 mất khung hình
                nk.loi("camera", "cả 2 camera hỏng – không phục vụ được",
                       ts=max(self.cam_bien.luc_hong or 0, self.cam_mat.luc_hong or 0) or None)
            else:
                nk.da_sua("camera", "có lại ít nhất 1 camera")
        else:
            if b:
                nk.da_sua("camera", "camera đã mở lại")
            else:
                nk.loi("camera", "camera duy nhất hỏng – không phục vụ được", ts=self.cam_bien.luc_hong)
        ok_the = getattr(self.dau_doc, "ok", True)
        if ok_the:
            nk.da_sua("rfid", "đầu đọc thẻ hoạt động lại")
        else:
            nk.loi("rfid", "đầu đọc thẻ không phản hồi – bảo vệ dùng nút quẹt thẻ ảo")

    def trang_thai(self):
        return {"camera_bien": self.cam_bien.ok,
                "camera_mat": self.cam_mat.ok if self.hai_cam else None,
                "rfid": getattr(self.dau_doc, "ok", True)}


# ============================================================ server + hàng đợi offline
FILE_HANG_DOI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_queue.db")


@contextmanager
def _db_hang_doi():
    c = sqlite3.connect(FILE_HANG_DOI, timeout=5)
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS hang_doi (
            event_id TEXT PRIMARY KEY, ts REAL, payload TEXT,
            ket_qua_cuc_bo TEXT, ket_qua_server TEXT, da_gui INTEGER DEFAULT 0)""")
        yield c
        c.commit()
    finally:
        c.close()


class KetNoiServer:
    def __init__(self, session, url_su_kien, post_fn):
        # Session riêng cho luồng nền (ping + gửi bù): requests.Session không an toàn khi 2 luồng
        # dùng chung; luồng xử lý lượt xe vẫn dùng session chính.
        import requests
        self.session = requests.Session()
        self.session.headers.update(session.headers)
        self.url_su_kien, self.post = url_su_kien, post_fn
        self.url_health = url_su_kien.rsplit("/api/", 1)[0] + "/api/health"
        self.online = True                              # lạc quan lúc đầu; luồng ping sẽ sửa
        self._dang_gui = threading.Lock()
        threading.Thread(target=self._chay, daemon=True).start()

    # ---------------------------------------------------- trạng thái
    def danh_dau_mat_mang(self, ly_do):
        if self.online:
            self.online = False
            nk.che("mang", f"mất kết nối server ({ly_do}) → quyết định cục bộ, xếp hàng đợi")

    def _chay(self):
        while True:
            ly_do = ""
            try:
                r = self.session.get(self.url_health, timeout=PING_TIMEOUT)
                ok = r.status_code < 500
                ly_do = f"HTTP {r.status_code}"
            except Exception as e:                      # noqa: BLE001
                ok, ly_do = False, e.__class__.__name__
            if ok:
                if not self.online:
                    self.online = True
                    nk.da_sua("mang", "có lại kết nối server")
                self.gui_bu()
            else:
                self.danh_dau_mat_mang(ly_do)
            time.sleep(PING_GIAY)

    # ---------------------------------------------------- hàng đợi
    def xep_hang(self, payload, ket_qua_cuc_bo):
        with _db_hang_doi() as c:
            c.execute("INSERT OR IGNORE INTO hang_doi (event_id, ts, payload, ket_qua_cuc_bo) VALUES (?,?,?,?)",
                      (payload["event_id"], time.time(), json.dumps(payload), ket_qua_cuc_bo))

    def so_cho_gui(self):
        try:
            with _db_hang_doi() as c:
                return c.execute("SELECT COUNT(*) FROM hang_doi WHERE da_gui=0").fetchone()[0]
        except Exception:                               # noqa: BLE001
            return 0

    def gui_bu(self):
        """Gửi lại các lượt đã xử lý cục bộ khi mất mạng. Cùng event_id → server không ghi trùng."""
        if not self._dang_gui.acquire(blocking=False):
            return
        try:
            with _db_hang_doi() as c:
                cho = c.execute("SELECT event_id, payload, ket_qua_cuc_bo FROM hang_doi "
                                "WHERE da_gui=0 ORDER BY ts").fetchall()
            if not cho:
                return
            gui = lech = 0
            for eid, pl, kq_cb in cho:
                try:
                    data = self.post(self.session, json.loads(pl), so_lan=1)
                except PermissionError:
                    break
                except Exception:                       # noqa: BLE001
                    break                               # mất mạng lại → để lần sau
                kq_sv = data.get("result", "?")
                with _db_hang_doi() as c:
                    c.execute("UPDATE hang_doi SET da_gui=1, ket_qua_server=? WHERE event_id=?", (kq_sv, eid))
                gui += 1
                if kq_sv != kq_cb and data.get("status") != "ignored":
                    lech += 1
                    nk.ghi("dong_bo", "INFO", f"Lượt {eid}: cục bộ {kq_cb}, server {kq_sv} – cần hậu kiểm")
            if gui:
                nk.ghi("dong_bo", "INFO", f"Đã gửi bù {gui}/{len(cho)} lượt offline lên server"
                       + (f", {lech} lượt lệch kết quả" if lech else ""))
        finally:
            self._dang_gui.release()
