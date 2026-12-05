"""
CƠ CHẾ CHỊU LỖI của trạm (Lecture 4 – bước 2 cô lập, bước 3 che giấu lỗi, tự phục hồi).

- CameraTuPhucHoi : bọc CameraNen. Camera treo/rút cáp (không có khung mới > 2 s) → đánh dấu hỏng,
                    đóng VideoCapture, tự mở lại mỗi 2 s. chup() ném CameraLoi (Exception thường)
                    thay cho SystemExit, để luồng xử lý không chết.
- GiamSat         : luồng nền 0,5 s/lần xem camera + đầu đọc thẻ, ghi MASKED_FAULT / FAILURE / FIXED.
- CameraDuPhong   : chế độ tại trạm – camera chính hỏng thì lấy khung camera còn lại (che giấu thật sự).
- KetNoiServer    : luồng nền ping /api/health mỗi 5 s TRÊN CÙNG POOL KẾT NỐI với luồng gửi sự kiện (giữ
                    socket HTTPS luôn ấm), /api/ping-db mỗi GIU_AM_DB_GIAY (giữ Neon không ngủ); mất mạng → trạm
                    chuyển sang quyết định cục bộ (MASKED_FAULT "mang"), có mạng lại → gửi bù hàng đợi
                    offline_queue.db (FIXED). Lượt server trả lỗi cố định (4xx, hoặc 5xx quá 5 lần) được đưa
                    ra khỏi hàng đợi (da_gui=2) để không chặn các lượt sau.
"""
import csv
import json
import os
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime

import config as cf
import nhat_ky_loi as nk
from luu_tru import doc_json, ghi_json

CAMERA_MAT_KHUNG_GIAY = 2.0     # không có khung mới quá thời gian này = camera hỏng
CAMERA_THU_LAI_GIAY = 2.0
PING_GIAY = 5.0                 # chu kỳ kiểm tra server
PING_TIMEOUT = 4.0
SO_LAN_LOI_TOI_DA = 5           # 1 lượt gửi bù bị server trả 5xx quá số lần này → bỏ khỏi hàng đợi


class CameraLoi(Exception):
    pass


# ============================================================ camera
class CameraTuPhucHoi:
    def __init__(self, ten, chi_so, cam=None):
        self.ten, self.chi_so, self.cam = ten, chi_so, cam
        self.hong = cam is None
        self.luc_hong = time.time() if cam is None else None     # lúc mất khung hình cuối cùng
        self._khoa = threading.Lock()
        self._dung = threading.Event()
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
        while self.chay_tiep and not self._dung.wait(0.5):
            if not self.hong:
                self.ok                                 # noqa: B018 – kiểm tra khung cũ
                continue
            with self._khoa:
                cu, self.cam = self.cam, None
            if cu is not None:
                try:
                    cu.dong()
                except Exception:                       # noqa: BLE001
                    pass
            if self._dung.wait(CAMERA_THU_LAI_GIAY):
                break
            try:
                moi = CameraNen(self.chi_so, doi_giay=getattr(cf, "CAMERA_MO_LAI_DOI_GIAY", 0.4))
            except BaseException as e:                  # noqa: BLE001
                if isinstance(e, KeyboardInterrupt):
                    raise
                continue
            with self._khoa:
                if not self.chay_tiep:
                    moi.dong()
                    break
                self.cam, self.hong, self.luc_hong = moi, False, None
            print(f"[CAMERA] {self.ten} đã mở lại", flush=True)

    def dong(self):
        self.chay_tiep = False
        self._dung.set()
        with self._khoa:
            cu, self.cam = self.cam, None
        if cu is not None:
            cu.dong()


class CameraDuPhong:
    """Dư thừa không gian cho chế độ tại trạm (demo.py gọi thẳng cam_bien/cam_mat): camera chính hỏng thì
    lấy khung của camera còn lại, đúng với MASKED_FAULT mà GiamSat ghi. Cả 2 hỏng → CameraLoi."""

    def __init__(self, chinh, du_phong):
        self.chinh, self.du_phong = chinh, du_phong

    def chup(self):
        try:
            return self.chinh.chup()
        except CameraLoi:
            return self.du_phong.chup()

    def dong(self):
        self.chinh.dong()                               # mỗi bản bọc đóng camera chính của nó


# ============================================================ giám sát thiết bị
class GiamSat:
    """Gom trạng thái thiết bị → nhật ký lỗi. Hệ thống 2 camera là dư thừa không gian:
    hỏng 1 camera = MASKED_FAULT (camera còn lại làm thay), hỏng cả 2 = FAILURE."""

    def __init__(self, cam_bien, cam_mat, hai_cam, dau_doc):
        self.cam_bien, self.cam_mat, self.hai_cam, self.dau_doc = cam_bien, cam_mat, hai_cam, dau_doc
        self._dung = threading.Event()
        threading.Thread(target=self._chay, daemon=True).start()

    def _chay(self):
        while not self._dung.is_set():
            try:
                self.kiem_tra()
            except Exception as e:                      # noqa: BLE001
                print(f"[GIÁM SÁT] lỗi: {e}", flush=True)
            self._dung.wait(0.5)

    def dong(self):
        self._dung.set()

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
_khoa_tao_bang = threading.Lock()
_bang_da_tao = set()


@contextmanager
def _db_hang_doi():
    co_san = os.path.exists(FILE_HANG_DOI) and os.path.getsize(FILE_HANG_DOI) > 0
    c = sqlite3.connect(FILE_HANG_DOI, timeout=5)
    try:
        with _khoa_tao_bang:
            if not co_san or FILE_HANG_DOI not in _bang_da_tao:  # tạo lại cả khi file DB bị xoá giữa chừng
                c.execute("""CREATE TABLE IF NOT EXISTS hang_doi (
                    event_id TEXT PRIMARY KEY, ts REAL, payload TEXT,
                    ket_qua_cuc_bo TEXT, ket_qua_server TEXT, da_gui INTEGER DEFAULT 0,
                    so_lan_loi INTEGER DEFAULT 0)""")
                if "so_lan_loi" not in {r[1] for r in c.execute("PRAGMA table_info(hang_doi)")}:
                    c.execute("ALTER TABLE hang_doi ADD COLUMN so_lan_loi INTEGER DEFAULT 0")   # DB từ bản cũ
                c.commit()
                _bang_da_tao.add(FILE_HANG_DOI)
        yield c
        c.commit()
    finally:
        c.close()


def _tom_tat_tin_cay():
    """Tổng hợp nhanh MTTF, MTTR, Availability (%) từ phiên hiện tại trong ft_log.db
    và phân rã thời gian xử lý trung bình (% exe time) từ do_tre.csv để đẩy lên Web Admin."""
    out = {
        "masked_faults": 0,
        "failures": 0,
        "mttf_s": None,
        "mttr_s": None,
        "availability_pct": None,
        "service_availability_pct": None,
        "stage_ms": {},
    }
    if not os.path.exists(nk.FILE_DB):
        return out
    try:
        with closing(sqlite3.connect(nk.FILE_DB, timeout=2)) as db:
            r_ph = db.execute("SELECT id, bat_dau, ket_thuc FROM phien ORDER BY id DESC LIMIT 1").fetchone()
            if not r_ph:
                return out
            wb = float(r_ph[1])
            we = max(wb, float(r_ph[2] or time.time()))
            T = we - wb
            su_kien = db.execute(
                "SELECT ts, thanh_phan, loai FROM su_kien WHERE loai != 'INFO' AND ts <= ? ORDER BY ts, id",
                (we,),
            ).fetchall()

        khoang = []
        dang_mo = {}
        for ts, tp, loai in su_kien:
            if tp in dang_mo:
                t0, l0 = dang_mo.pop(tp)
                khoang.append((t0, max(t0, ts), tp, l0))
            if loai in ("FAILURE", "MASKED_FAULT"):
                dang_mo[tp] = (ts, loai)
        for tp, (t0, l0) in dang_mo.items():
            khoang.append((t0, max(t0, we), tp, l0))

        khoang = [(max(b, wb), min(e, we), tp, l) for b, e, tp, l in khoang if e > wb and b < we]
        that_bai = sorted(k for k in khoang if k[3] == "FAILURE")
        che_giau = [k for k in khoang if k[3] == "MASKED_FAULT"]
        out["masked_faults"] = len(che_giau)
        out["failures"] = len(that_bai)

        hop = []
        for b, e, *_ in that_bai:
            if hop and b <= hop[-1][1]:
                hop[-1][1] = max(hop[-1][1], e)
            else:
                hop.append([b, e])
        n_ngung = len(hop)
        s_ttr = sum(e - b for b, e in hop)
        s_ttf = max(0.0, T - s_ttr)
        if T > 0:
            out["availability_pct"] = round((s_ttf / T) * 100.0, 4)
            out["mttf_s"] = round(s_ttf / n_ngung if n_ngung else s_ttf, 2)
            out["mttr_s"] = round(s_ttr / n_ngung, 2) if n_ngung else 0.0

        if os.path.exists(cf.FILE_DO_TRE):
            luot = []
            with open(cf.FILE_DO_TRE, encoding="utf-8") as fp:
                for d in csv.DictReader(fp):
                    try:
                        ts_l = datetime.fromisoformat(d["thoi_gian"]).timestamp()
                    except (KeyError, ValueError, TypeError):
                        continue
                    if wb - 1 <= ts_l <= we + 1:
                        luot.append(d)
            if luot:
                khong_pv = sum(1 for d in luot if d.get("auth_method") == "KHONG" or d.get("ket_qua") == "LOI")
                out["service_availability_pct"] = round(((len(luot) - khong_pv) / len(luot)) * 100.0, 2)
                gan_day = luot[-30:]
                stage_avg = {}
                for k in ("chup_ms", "bien_ms", "ky_tu_ms", "mat_ms", "mang_ms"):
                    vals = []
                    for d in gan_day:
                        try:
                            if d.get(k) not in (None, ""):
                                vals.append(float(d[k]))
                        except (TypeError, ValueError):
                            pass
                    if vals:
                        stage_avg[k] = round(sum(vals) / len(vals), 1)
                spec_vals = [int(d["spec_hit"]) for d in gan_day if str(d.get("spec_hit", "")).isdigit()]
                if spec_vals:
                    stage_avg["spec_hit_rate"] = round((sum(spec_vals) / len(spec_vals)) * 100.0, 1)
                out["stage_ms"] = stage_avg
    except Exception:                                   # noqa: BLE001
        pass
    return out


class KetNoiServer:
    def __init__(self, session, url_su_kien, post_fn, gate_id=1, lay_trang_thai_fn=None, on_cache_sync=None):
        # Session riêng cho luồng nền (ping + gửi bù + sync cache) vì requests.Session không an toàn khi 2 luồng
        # dùng chung, NHƯNG dùng chung HTTPAdapter (pool urllib3, an toàn đa luồng) với session chính.
        import requests
        self.session = requests.Session()
        self.session.headers.update(session.headers)
        for tien_to in ("https://", "http://"):
            self.session.mount(tien_to, session.get_adapter(tien_to))
        self.url_su_kien, self.post = url_su_kien, post_fn
        self.gate_id = gate_id
        self.lay_trang_thai_fn = lay_trang_thai_fn
        self.on_cache_sync = on_cache_sync
        goc = url_su_kien.rsplit("/api/", 1)[0]
        self.url_health = goc + "/api/health"
        self.url_ping_db = goc + "/api/ping-db"
        self.url_cache_sync = goc + "/api/edge/cache-sync"
        self.url_heartbeat = goc + "/api/edge/heartbeat"
        self._khoa_tt = threading.Lock()
        # Khớp với ft_log.db: nếu phiên trước chết lúc đang mất mạng thì giữ False để đóng MASKED_FAULT khi có mạng lại
        self.online = nk.trang_thai_mo("mang") is None
        self.luc_hoat_dong = time.time()
        self._luc_ping_db = 0.0
        self._luc_dong_bo = 0.0
        self._cache_etag = None
        cu_cache = doc_json(getattr(cf, "FILE_EDGE_CACHE", "edge_cache_server.json"))
        self._profile_hash = cu_cache.get("profile_hash") if isinstance(cu_cache, dict) else None
        self._ban_cong = threading.Event()              # Priority Scheduling: nhường đường khi có xe quẹt thẻ
        self._dang_gui = threading.Lock()
        self._dung = threading.Event()
        threading.Thread(target=self._chay, daemon=True).start()

    @contextmanager
    def uu_tien_cong(self):
        """Đặt cờ ưu tiên cao khi xe đang đứng trước cổng để luồng gui_bu tạm nhường mạng & DB (Lecture 3.2)."""
        self._ban_cong.set()
        try:
            yield
        finally:
            self._ban_cong.clear()

    # ---------------------------------------------------- trạng thái
    def co_hoat_dong(self):
        """Gọi mỗi lượt quẹt: còn xe ra vào thì còn giữ ấm cơ sở dữ liệu."""
        self.luc_hoat_dong = time.time()

    def danh_dau_mat_mang(self, ly_do):
        with self._khoa_tt:
            chuyen = self.online
            self.online = False
        if chuyen or nk.trang_thai_mo("mang") is None:
            nk.che("mang", f"mất kết nối server ({ly_do}) → quyết định cục bộ, xếp hàng đợi")

    def _kiem_tra_server(self):
        try:
            r = self.session.get(self.url_health, timeout=PING_TIMEOUT)
            ly_do = f"HTTP {r.status_code}"
            ok = r.status_code == 200
            if ok:
                d = r.json()
                ok = isinstance(d, dict) and d.get("ok") is True
                if not ok:
                    ly_do = "health không hợp lệ"
            if ok and not self.online:
                # Vừa mất kết nối / lỗi DB → kiểm tra cả DB trước khi báo FIXED & gửi bù (tránh đốt lượt khi DB sập)
                rp = self.session.get(self.url_ping_db, timeout=PING_TIMEOUT)
                if rp.status_code == 200:
                    self._luc_ping_db = time.time()
                elif rp.status_code not in (401, 404):
                    ok, ly_do = False, f"ping-db HTTP {rp.status_code}"
        except Exception as e:                          # noqa: BLE001
            ok, ly_do = False, e.__class__.__name__
        return ok, ly_do

    def _chay(self):
        while not self._dung.is_set():
            ok, ly_do = self._kiem_tra_server()
            if self._dung.is_set():
                break
            if ok:
                with self._khoa_tt:
                    vua_co_lai = not self.online
                    self.online = True
                if vua_co_lai or nk.trang_thai_mo("mang") is not None:
                    nk.da_sua("mang", "có lại kết nối server")
                self._giu_am_db()
                da_xa = self.gui_bu()
                self._dong_bo_va_nhip_tim(ep=bool(vua_co_lai or da_xa or self._luc_dong_bo == 0.0))
            else:
                self.danh_dau_mat_mang(ly_do)
            self._dung.wait(PING_GIAY)

    def dong(self):
        self._dung.set()
        with self._dang_gui:                            # chờ gửi bù đang dở (nếu có) ghi xong SQLite
            pass
        self.session.close()

    def _giu_am_db(self):
        """Truy vấn nhẹ SELECT 1 qua /api/ping-db: Neon không ngủ + pool của server không bị làm mới → lượt quẹt
        đầu tiên sau lúc vắng xe không chậm thêm ~0,75 s. Chỉ khi trạm còn hoạt động (config.py)."""
        if self._ban_cong.is_set():
            return
        bay_gio = time.time()
        if (not cf.GIU_AM_DB_GIAY or bay_gio - self._luc_ping_db < cf.GIU_AM_DB_GIAY
                or bay_gio - self.luc_hoat_dong > cf.GIU_AM_DB_TRONG_GIAY):
            return
        self._luc_ping_db = bay_gio
        try:
            self.session.get(self.url_ping_db, timeout=PING_TIMEOUT)
        except Exception:                               # noqa: BLE001 – chỉ là giữ ấm, lỗi thì thôi
            pass

    def _canh_bao_hau_kiem(self, gioi_han=10):
        """Lấy các lượt offline cần hậu kiểm (lệch kết quả cục bộ vs server hoặc lỗi cố định da_gui=2)."""
        try:
            with _db_hang_doi() as c:
                dong = c.execute(
                    "SELECT event_id, ket_qua_cuc_bo, ket_qua_server, da_gui FROM hang_doi "
                    "WHERE da_gui = 2 OR (da_gui = 1 AND ket_qua_server IS NOT NULL AND ket_qua_server != ket_qua_cuc_bo) "
                    "ORDER BY ts DESC LIMIT ?",
                    (gioi_han,),
                ).fetchall()
            return [
                {
                    "event_id": eid,
                    "note": (f"Server từ chối nhận ({kq_sv}), cục bộ {kq_cb}" if dg == 2
                             else f"Lệch kết quả: cục bộ {kq_cb} ≠ server {kq_sv}"),
                }
                for eid, kq_cb, kq_sv, dg in dong
            ]
        except Exception:                               # noqa: BLE001
            return []

    def dong_bo_cache(self):
        """Đồng bộ danh sách thẻ, trạng thái khóa, biển số và vector khuôn mặt từ Neon về bộ đệm cục bộ bằng ETag."""
        if self._ban_cong.is_set():
            return False
        hdr = {"If-None-Match": self._cache_etag} if self._cache_etag else {}
        prm = {"known_profile_hash": self._profile_hash} if self._profile_hash else {}
        try:
            r = self.session.get(self.url_cache_sync, headers=hdr, params=prm, timeout=PING_TIMEOUT)
            if r.status_code == 304:
                self._cache_etag = r.headers.get("ETag") or self._cache_etag
                return False
            if r.status_code != 200:
                return False
            self._cache_etag = r.headers.get("ETag") or self._cache_etag
            d = r.json()
            if not isinstance(d, dict):
                return False
            tep_cache = getattr(cf, "FILE_EDGE_CACHE", "edge_cache_server.json")
        except Exception:                               # noqa: BLE001
            return False

        da_cap_nhat = False
        if d.get("profiles_modified") and isinstance(d.get("cards"), dict):
            self._profile_hash = d.get("profile_hash") or self._profile_hash
            ghi_json(tep_cache, {
                "profile_hash": self._profile_hash,
                "face_threshold": d.get("face_threshold", 35.0),
                "cards": d["cards"],
                "updated_at": time.time(),
            })
            da_cap_nhat = True
            if callable(self.on_cache_sync):
                try:
                    self.on_cache_sync()
                except Exception:                       # noqa: BLE001
                    pass

        # Khi hàng đợi offline đã rỗng và cổng đang rảnh, đồng bộ trạng thái xe trong bãi từ server về Pi
        if isinstance(d.get("inside_uids"), list) and self.so_cho_gui() == 0 and not self._ban_cong.is_set():
            try:
                cache_hien = doc_json(tep_cache)
                cards_map = (cache_hien.get("cards") if isinstance(cache_hien, dict) else None) or {}
                trong_moi = {
                    str(u).strip().upper(): (cards_map.get(str(u).strip().upper()) or {}).get("plate_number")
                    for u in d["inside_uids"] if u
                }
                if doc_json("trong_bai_server.json") != trong_moi:
                    ghi_json("trong_bai_server.json", trong_moi)
            except Exception:                           # noqa: BLE001
                pass
        return da_cap_nhat

    def gui_nhip_tim(self):
        """Đẩy trạng thái thiết bị, hàng đợi, MTTF/MTTR/Availability và cảnh báo hậu kiểm lên Web Admin (Bước 6–7)."""
        if self._ban_cong.is_set():
            return
        try:
            tt_hw = self.lay_trang_thai_fn() if callable(self.lay_trang_thai_fn) else {}
            cam_b = tt_hw.get("camera_bien", True)
            cam_m = tt_hw.get("camera_mat", None)
            rfid_ok = tt_hw.get("rfid", True)
            suy_giam = (cam_b is False) or (cam_m is False) or (rfid_ok is False)
            che_do = "OFFLINE" if not self.online else ("DEGRADED" if suy_giam else "ONLINE")
            tc = _tom_tat_tin_cay()
            payload = {
                "gate_id": self.gate_id,
                "online_mode": che_do,
                "camera_bien_ok": cam_b,
                "camera_mat_ok": cam_m,
                "rfid_ok": rfid_ok,
                "queue_depth": self.so_cho_gui(),
                "masked_faults": tc["masked_faults"],
                "failures": tc["failures"],
                "mttf_s": tc["mttf_s"],
                "mttr_s": tc["mttr_s"],
                "availability_pct": tc["availability_pct"],
                "service_availability_pct": tc["service_availability_pct"],
                "stage_ms": tc["stage_ms"],
                "audit_alerts": self._canh_bao_hau_kiem(),
            }
            self.session.post(self.url_heartbeat, json=payload, timeout=PING_TIMEOUT)
        except Exception:                               # noqa: BLE001
            pass

    def _dong_bo_va_nhip_tim(self, ep=False):
        if self._ban_cong.is_set():
            return
        chu_ky = getattr(cf, "DONG_BO_CACHE_GIAY", 60)
        bay_gio = time.time()
        if not ep:
            if not chu_ky or bay_gio - self._luc_dong_bo < chu_ky:
                return
            if bay_gio - self.luc_hoat_dong > cf.GIU_AM_DB_TRONG_GIAY:
                return
        self._luc_dong_bo = bay_gio
        self.dong_bo_cache()
        self.gui_nhip_tim()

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
        """Gửi lại các lượt đã xử lý cục bộ khi mất mạng. Cùng event_id → server không ghi trùng.
        Lỗi mạng → dừng, lần sau gửi tiếp. Server trả lỗi cố định cho 1 lượt (4xx trừ 401/408/429, hoặc 5xx
        quá SO_LAN_LOI_TOI_DA lần) → đánh dấu da_gui=2 (cần hậu kiểm) rồi gửi tiếp các lượt sau."""
        import requests
        if not self._dang_gui.acquire(blocking=False):
            return 0
        try:
            if self._ban_cong.is_set():
                return 0
            with _db_hang_doi() as c:
                cho = c.execute("SELECT event_id, payload, ket_qua_cuc_bo FROM hang_doi "
                                "WHERE da_gui=0 ORDER BY ts").fetchall()
            if not cho:
                return 0
            gui = lech = bo = 0
            for eid, pl, kq_cb in cho:
                if self._dung.is_set() or self._ban_cong.is_set():
                    break
                try:
                    data = self.post(self.session, json.loads(pl), so_lan=1)
                except PermissionError:
                    break
                except requests.exceptions.HTTPError as e:
                    ma = e.response.status_code if e.response is not None else 0
                    with _db_hang_doi() as c:
                        c.execute("UPDATE hang_doi SET so_lan_loi = so_lan_loi + 1 WHERE event_id=?", (eid,))
                        n = c.execute("SELECT so_lan_loi FROM hang_doi WHERE event_id=?", (eid,)).fetchone()[0]
                        if (400 <= ma < 500 and ma not in (401, 403, 404, 408, 429)) or n >= SO_LAN_LOI_TOI_DA:
                            c.execute("UPDATE hang_doi SET da_gui=2, ket_qua_server=? WHERE event_id=?",
                                      (f"HTTP {ma}", eid))
                            bo_qua = True
                        else:
                            bo_qua = False
                    if not bo_qua:
                        if ma >= 500:
                            self.danh_dau_mat_mang(f"gửi bù HTTP {ma}")
                        break                           # lỗi server/cấu hình tạm thời → để lần sau
                    bo += 1
                    nk.ghi("dong_bo", "INFO", f"Lượt {eid}: server trả HTTP {ma} sau {n} lần gửi – bỏ khỏi "
                                              f"hàng đợi, cần hậu kiểm (cục bộ {kq_cb})")
                    continue
                except Exception:                       # noqa: BLE001
                    break                               # mất mạng lại → để lần sau
                kq_sv = data.get("result", "?")
                with _db_hang_doi() as c:
                    c.execute("UPDATE hang_doi SET da_gui=1, ket_qua_server=? WHERE event_id=?", (kq_sv, eid))
                gui += 1
                if kq_sv != kq_cb:
                    lech += 1
                    # "ignored" = server ĐÃ xử lý lượt gốc (trạm hết giờ chờ sau khi server ghi xong) → barrier
                    # theo kết quả cục bộ nhưng server ghi kết quả khác: đúng là trường hợp cần hậu kiểm nhất
                    nk.ghi("dong_bo", "INFO", f"Lượt {eid}: cục bộ {kq_cb}, server {kq_sv}"
                           + (" (server đã xử lý lượt gốc)" if data.get("status") == "ignored" else "")
                           + " – cần hậu kiểm")
            if gui or bo:
                nk.ghi("dong_bo", "INFO", f"Đã gửi bù {gui}/{len(cho)} lượt offline lên server"
                       + (f", {lech} lượt lệch kết quả" if lech else "")
                       + (f", {bo} lượt bị server từ chối nhận" if bo else ""))
            return gui + bo
        finally:
            self._dang_gui.release()
