"""
NHẬT KÝ LỖI (fault log) cho thiết kế chịu lỗi – Lecture 4, bước 6–7 "Observe in the field /
use the logs of masked faults and postmortem reports".

Ghi vào SQLite cục bộ ft_log.db (vẫn ghi được khi mất mạng). Mỗi sự kiện:
    MASKED_FAULT – có lỗi nhưng đã che giấu được, xe vẫn được phục vụ (vd mất mạng → chạy cục bộ,
                   camera biển hỏng → dùng camera mặt). Không tính vào thời gian ngừng (TTR = 0).
    FAILURE      – lỗi KHÔNG che giấu được, trạm không phục vụ được (vd cả 2 camera hỏng,
                   đầu đọc thẻ hỏng, tiến trình chết). Tính vào thời gian ngừng cho tới FIXED.
    FIXED        – thành phần đã hoạt động lại (tự phục hồi hoặc người sửa).
    INFO         – ghi chú (bắt đầu/kết thúc phiên, đồng bộ hàng đợi, lượt lệch kết quả...).

Thành phần (thanh_phan): tien_trinh, camera_bien, camera_mat, camera (cả 2), rfid, mang, ai_bien_so.
Phiên (phien): khoảng thời gian trạm được kỳ vọng hoạt động = mẫu số của Availability.
Mở khi trạm sẵn sàng lần đầu, đóng khi tắt trạm bình thường (Esc/q). Tiến trình chết giữa chừng
KHÔNG đóng phiên – thời gian chết được tính là TTR.

Dùng được từ nhiều tiến trình cùng lúc (trạm + script chay_tram.sh): mỗi lần ghi mở 1 kết nối.
"""
import os
import sqlite3
import threading
from contextlib import contextmanager
import time
from datetime import datetime

FILE_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ft_log.db")
_khoa = threading.RLock()
_da_khoi_tao_db = set()
_dau_vet_db = None
_cache_mo = {}                  # thanh_phan -> (loai, ts_epoch, ts_mono_hoac_None)
_luc_nhip_song_mono = 0.0
_da_mo_phien = False            # chỉ cập nhật nhip_song SAU KHI mo_phien() đã kiểm tra xong phiên cũ
_moc_cu_truoc_boot = {}         # pid -> ts_cuoi chụp trước khi tiến trình hiện tại ghi thêm sự kiện mới
NHIP_SONG_CHU_KY_GIAY = 30.0
NGUONG_TAT_NGUON_GIAY = 300.0   # khoảng trống > 5 phút không nhịp sống = trạm đã tắt nguồn / nghỉ qua đêm

SQL_TAO = """
CREATE TABLE IF NOT EXISTS phien (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bat_dau REAL NOT NULL,          -- epoch giây
    ket_thuc REAL,                  -- NULL = đang chạy
    ghi_chu TEXT
);
CREATE TABLE IF NOT EXISTS su_kien (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,               -- epoch giây
    thoi_gian TEXT NOT NULL,        -- dễ đọc: 2026-12-02 22:31:05.123
    phien_id INTEGER,
    thanh_phan TEXT NOT NULL,
    loai TEXT NOT NULL CHECK (loai IN ('MASKED_FAULT','FAILURE','FIXED','INFO')),
    mo_ta TEXT,
    ms REAL                         -- độ trễ/thời gian liên quan (nếu có)
);
CREATE TABLE IF NOT EXISTS nhip_song (
    phien_id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    boot_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_su_kien_ts ON su_kien(ts);
CREATE INDEX IF NOT EXISTS idx_su_kien_tp_id ON su_kien(thanh_phan, id);
"""


def _boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="utf-8") as fp:
            return fp.read().strip()
    except OSError:
        return ""


def _dau_vet_tep():
    try:
        st = os.stat(FILE_DB)
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


@contextmanager
def _ket_noi():
    """Mở – commit – ĐÓNG kết nối sau mỗi lần dùng (chạy nhiều giờ không rò file descriptor)."""
    co_san = os.path.exists(FILE_DB) and os.path.getsize(FILE_DB) > 0
    c = sqlite3.connect(FILE_DB, timeout=5)
    try:
        if not co_san or FILE_DB not in _da_khoi_tao_db:
            c.executescript(SQL_TAO)
            _da_khoi_tao_db.add(FILE_DB)
        yield c
        c.commit()
    finally:
        c.close()


def _phien_dang_mo(c):
    r = c.execute("SELECT id FROM phien WHERE ket_thuc IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    return r[0] if r else None


def _dong_bo_cache_neu_can():
    global _dau_vet_db
    dv = _dau_vet_tep()
    if dv != _dau_vet_db:
        _cache_mo.clear()
        _dau_vet_db = dv


def ghi(thanh_phan, loai, mo_ta="", ms=None, ts=None):
    """Ghi 1 sự kiện. ts: thời điểm lỗi thật sự xảy ra (vd khung hình cuối cùng của camera) nếu
    biết – chính xác hơn thời điểm phát hiện. Không bao giờ ném lỗi ra ngoài."""
    global _dau_vet_db
    try:
        now_wall = time.time()
        now_mono = time.monotonic()
        bay_gio = float(ts) if ts is not None else now_wall
        with _khoa:
            with _ket_noi() as c:
                pid = _phien_dang_mo(c)
                if pid is not None and not _da_mo_phien and pid not in _moc_cu_truoc_boot:
                    ns_cu = c.execute("SELECT ts FROM nhip_song WHERE phien_id=?", (pid,)).fetchone()
                    if ns_cu:
                        _moc_cu_truoc_boot[pid] = float(ns_cu[0])
                    else:
                        sk_cu = c.execute("SELECT MAX(ts) FROM su_kien WHERE phien_id=?", (pid,)).fetchone()
                        bd_cu = c.execute("SELECT bat_dau FROM phien WHERE id=?", (pid,)).fetchone()
                        _moc_cu_truoc_boot[pid] = float((sk_cu and sk_cu[0]) or (bd_cu and bd_cu[0]) or now_wall)
                c.execute("INSERT INTO su_kien (ts, thoi_gian, phien_id, thanh_phan, loai, mo_ta, ms) "
                          "VALUES (?,?,?,?,?,?,?)",
                          (bay_gio, datetime.fromtimestamp(bay_gio).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                           pid, thanh_phan, loai, mo_ta, ms))
                if pid is not None and _da_mo_phien:
                    c.execute("INSERT OR REPLACE INTO nhip_song (phien_id, ts, boot_id) VALUES (?,?,?)",
                              (pid, now_wall, _boot_id()))
            _dau_vet_db = _dau_vet_tep()
            if loai in ("FAILURE", "MASKED_FAULT"):
                mono_goc = now_mono - max(0.0, now_wall - bay_gio)
                _cache_mo[thanh_phan] = (loai, bay_gio, mono_goc)
            elif loai == "FIXED":
                _cache_mo[thanh_phan] = None
        print(f"[FT] {loai:<12} {thanh_phan:<11} {mo_ta}", flush=True)
    except Exception as e:                                   # noqa: BLE001
        print(f"[FT] (không ghi được nhật ký lỗi: {e})", flush=True)


def _thong_tin_mo(thanh_phan):
    """Trả về (loai, ts_epoch, ts_mono_hoac_None) hoặc None nếu thành phần đang bình thường.
    Đọc từ bộ đệm RAM nếu FILE_DB không bị tiến trình ngoài sửa -> 0 truy vấn SQLite ở trạng thái khỏe."""
    with _khoa:
        _dong_bo_cache_neu_can()
        if thanh_phan in _cache_mo:
            return _cache_mo[thanh_phan]
        if not os.path.exists(FILE_DB):
            _cache_mo[thanh_phan] = None
            return None
        try:
            with _ket_noi() as c:
                r = c.execute("SELECT loai, ts FROM su_kien WHERE thanh_phan=? AND loai IN "
                              "('MASKED_FAULT','FAILURE','FIXED') ORDER BY id DESC LIMIT 1", (thanh_phan,)).fetchone()
            tt = (r[0], float(r[1]), None) if r and r[0] != "FIXED" else None
            _dau_vet_db = _dau_vet_tep()
            _cache_mo[thanh_phan] = tt
            return tt
        except Exception:                                    # noqa: BLE001
            return None


def trang_thai_mo(thanh_phan):
    """Loại sự kiện đang 'mở' của thành phần: 'FAILURE' / 'MASKED_FAULT' / None (đang bình thường).
    Đọc kết hợp bộ đệm RAM + CSDL nên vừa không mòn thẻ nhớ vừa đúng cả sau khi tiến trình khởi động lại."""
    tt = _thong_tin_mo(thanh_phan)
    return tt[0] if tt else None


def loi(thanh_phan, mo_ta="", ts=None):
    """FAILURE – chỉ ghi 1 lần cho tới khi FIXED (tránh ghi lặp mỗi vòng kiểm tra)."""
    with _khoa:
        if trang_thai_mo(thanh_phan) != "FAILURE":
            ghi(thanh_phan, "FAILURE", mo_ta, ts=ts)


def che(thanh_phan, mo_ta="", ts=None):
    """MASKED_FAULT – lỗi đã được che giấu. Nếu đang FAILURE thì giữ FAILURE."""
    with _khoa:
        if trang_thai_mo(thanh_phan) is None:
            ghi(thanh_phan, "MASKED_FAULT", mo_ta, ts=ts)


def da_sua(thanh_phan, mo_ta=""):
    """FIXED – chỉ ghi khi thành phần đang có lỗi mở. Trả về thời gian lỗi (giây) hoặc None."""
    with _khoa:
        tt = _thong_tin_mo(thanh_phan)
        if tt is None:
            return None
        _, ts_epoch, ts_mono = tt
        if ts_mono is not None:
            giay = max(0.0, time.monotonic() - ts_mono)
        else:
            giay = max(0.0, time.time() - ts_epoch) if ts_epoch else None
        ghi(thanh_phan, "FIXED", mo_ta + (f" (sau {giay:.1f} s)" if giay is not None else ""),
            ms=giay * 1000 if giay is not None else None)
        return giay


def cap_nhat_nhip_song(ep=False):
    """Cập nhật dấu thời gian sống cuối cùng của phiên đang mở (tối đa 30 s/lần để bảo vệ microSD).
    Chỉ chạy sau khi mo_phien() đã xử lý xong phiên trước để không xóa mất dấu vết tắt nguồn / Watchdog."""
    global _luc_nhip_song_mono, _dau_vet_db
    if not _da_mo_phien:
        return
    now_mono = time.monotonic()
    if not ep and _luc_nhip_song_mono > 0 and (now_mono - _luc_nhip_song_mono) < NHIP_SONG_CHU_KY_GIAY:
        return
    if not os.path.exists(FILE_DB):
        return
    try:
        with _khoa:
            with _ket_noi() as c:
                pid = _phien_dang_mo(c)
                if pid is not None:
                    c.execute("INSERT OR REPLACE INTO nhip_song (phien_id, ts, boot_id) VALUES (?,?,?)",
                              (pid, time.time(), _boot_id()))
            _dau_vet_db = _dau_vet_tep()
            _luc_nhip_song_mono = now_mono
    except Exception:                                        # noqa: BLE001
        pass


def mo_phien(ghi_chu=""):
    """Mở phiên nếu chưa có phiên nào đang mở.
    - Nếu phiên cũ bị bỏ ngỏ quá NGUONG_TAT_NGUON_GIAY (trạm tắt nguồn nghỉ qua đêm không bấm Esc),
      tự đóng phiên cũ tại mốc nhịp sống cuối cùng để không làm phồng mẫu số TTF giả tạo, rồi mở phiên mới.
    - Nếu phiên cũ ngắt đột ngột <= NGUONG_TAT_NGUON_GIAY do mất điện tức thời / Watchdog cứng reset mà chưa kịp
      ghi FAILURE tien_trinh, tự ghi bù cặp FAILURE (tại last_alive) -> FIXED (tại hiện tại) để tính đủ TTR."""
    global _dau_vet_db, _luc_nhip_song_mono, _da_mo_phien
    try:
        now_wall = time.time()
        boot_hien_tai = _boot_id()
        dong_cu = None
        watchdog_ttr = None
        with _khoa:
            with _ket_noi() as c:
                r = c.execute("SELECT id, bat_dau FROM phien WHERE ket_thuc IS NULL ORDER BY id DESC LIMIT 1").fetchone()
                if r is not None:
                    pid_cu, bd_cu = r[0], float(r[1])
                    ns = c.execute("SELECT ts, boot_id FROM nhip_song WHERE phien_id=?", (pid_cu,)).fetchone()
                    if ns:
                        ts_cuoi, boot_cu = float(ns[0]), (ns[1] or "")
                    elif pid_cu in _moc_cu_truoc_boot:
                        ts_cuoi, boot_cu = _moc_cu_truoc_boot.pop(pid_cu), ""
                    else:
                        sk = c.execute("SELECT MAX(ts) FROM su_kien WHERE phien_id=?", (pid_cu,)).fetchone()
                        ts_cuoi, boot_cu = float(sk[0] or bd_cu), ""
                    khoang_trong = max(0.0, now_wall - ts_cuoi)
                    if khoang_trong > NGUONG_TAT_NGUON_GIAY:
                        ket_cu = max(bd_cu, ts_cuoi)
                        c.execute("UPDATE phien SET ket_thuc=? WHERE id=?", (ket_cu, pid_cu))
                        for tp_mo in ("tien_trinh", "camera", "camera_bien", "camera_mat", "rfid", "mang"):
                            r_tp = c.execute(
                                "SELECT loai FROM su_kien WHERE thanh_phan=? AND loai IN ('MASKED_FAULT','FAILURE','FIXED') "
                                "ORDER BY id DESC LIMIT 1",
                                (tp_mo,),
                            ).fetchone()
                            if r_tp and r_tp[0] != "FIXED":
                                c.execute(
                                    "INSERT INTO su_kien (ts, thoi_gian, phien_id, thanh_phan, loai, mo_ta, ms) "
                                    "VALUES (?,?,?,?,?,?,?)",
                                    (ket_cu, datetime.fromtimestamp(ket_cu).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                                     pid_cu, tp_mo, "FIXED", "đóng tự động theo phiên cũ đã tắt nguồn", None),
                                )
                        dong_cu = (pid_cu, ket_cu)
                        pid = c.execute("INSERT INTO phien (bat_dau, ghi_chu) VALUES (?,?)", (now_wall, ghi_chu)).lastrowid
                        moi = True
                    else:
                        pid = pid_cu
                        moi = False
                        # Phát hiện reboot đột ngột (Watchdog bcm2835_wdt / sụt nguồn ngắn) khi ExecStopPost không kịp chạy
                        if boot_cu and boot_hien_tai and boot_cu != boot_hien_tai and khoang_trong >= 1.0:
                            co_loi_tt = c.execute(
                                "SELECT 1 FROM su_kien WHERE phien_id=? AND thanh_phan='tien_trinh' "
                                "AND loai='FAILURE' AND ts >= ? LIMIT 1",
                                (pid, ts_cuoi - 2.0),
                            ).fetchone()
                            if not co_loi_tt:
                                watchdog_ttr = (max(bd_cu, ts_cuoi), now_wall)
                else:
                    pid = c.execute("INSERT INTO phien (bat_dau, ghi_chu) VALUES (?,?)", (now_wall, ghi_chu)).lastrowid
                    moi = True
                c.execute("INSERT OR REPLACE INTO nhip_song (phien_id, ts, boot_id) VALUES (?,?,?)",
                          (pid, now_wall, boot_hien_tai))
            _cache_mo.clear()
            _dau_vet_db = _dau_vet_tep()
            _luc_nhip_song_mono = time.monotonic()
            _da_mo_phien = True

        if dong_cu:
            print(f"[FT] INFO         he_thong    Đóng tự động phiên cũ #{dong_cu[0]} tại mốc nhịp sống cuối", flush=True)
        if watchdog_ttr:
            t_sap, t_song = watchdog_ttr
            ttr_s = max(0.0, t_song - t_sap)
            ghi("tien_trinh", "FAILURE", "phát hiện khởi động lại hệ điều hành đột ngột (Watchdog / mất nguồn ngắn)", ts=t_sap)
            ghi("tien_trinh", "FIXED", f"hệ thống khởi động lại xong (sau {ttr_s:.1f} s)", ms=ttr_s * 1000.0, ts=t_song)
        if moi:
            ghi("he_thong", "INFO", f"Bắt đầu phiên #{pid} {ghi_chu}".strip())
        return pid
    except Exception as e:                                   # noqa: BLE001
        print(f"[FT] (không mở được phiên nhật ký lỗi: {e})", flush=True)
        return None


def dong_phien(ghi_chu="tắt trạm bình thường"):
    global _dau_vet_db, _da_mo_phien
    try:
        with _khoa, _ket_noi() as c:
            r = c.execute("SELECT id, bat_dau FROM phien WHERE ket_thuc IS NULL ORDER BY id DESC LIMIT 1").fetchone()
        if not r:
            _da_mo_phien = False
            return None
        pid, bat_dau = r
        ghi("he_thong", "INFO", f"Kết thúc phiên #{pid}: {ghi_chu}")
        with _khoa:
            with _ket_noi() as c:
                c.execute("UPDATE phien SET ket_thuc=? WHERE id=?", (max(bat_dau, time.time()), pid))
            _dau_vet_db = _dau_vet_tep()
            _da_mo_phien = False
        return pid
    except Exception as e:                                   # noqa: BLE001
        print(f"[FT] (không đóng được phiên nhật ký lỗi: {e})", flush=True)
        return None
