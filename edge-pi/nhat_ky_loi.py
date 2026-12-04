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
CREATE INDEX IF NOT EXISTS idx_su_kien_ts ON su_kien(ts);
"""


@contextmanager
def _ket_noi():
    """Mở – commit – ĐÓNG kết nối sau mỗi lần dùng (chạy nhiều giờ không rò file descriptor)."""
    c = sqlite3.connect(FILE_DB, timeout=5)
    try:
        c.executescript(SQL_TAO)
        yield c
        c.commit()
    finally:
        c.close()


def _phien_dang_mo(c):
    r = c.execute("SELECT id FROM phien WHERE ket_thuc IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    return r[0] if r else None


def ghi(thanh_phan, loai, mo_ta="", ms=None, ts=None):
    """Ghi 1 sự kiện. ts: thời điểm lỗi thật sự xảy ra (vd khung hình cuối cùng của camera) nếu
    biết – chính xác hơn thời điểm phát hiện. Không bao giờ ném lỗi ra ngoài."""
    try:
        bay_gio = ts or time.time()
        with _khoa, _ket_noi() as c:
            c.execute("INSERT INTO su_kien (ts, thoi_gian, phien_id, thanh_phan, loai, mo_ta, ms) "
                      "VALUES (?,?,?,?,?,?,?)",
                      (bay_gio, datetime.fromtimestamp(bay_gio).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                       _phien_dang_mo(c), thanh_phan, loai, mo_ta, ms))
        print(f"[FT] {loai:<12} {thanh_phan:<11} {mo_ta}", flush=True)
    except Exception as e:                                   # noqa: BLE001
        print(f"[FT] (không ghi được nhật ký lỗi: {e})", flush=True)


def trang_thai_mo(thanh_phan):
    """Loại sự kiện đang 'mở' của thành phần: 'FAILURE' / 'MASKED_FAULT' / None (đang bình thường).
    Đọc từ CSDL nên đúng cả sau khi tiến trình khởi động lại."""
    try:
        with _khoa, _ket_noi() as c:
            r = c.execute("SELECT loai FROM su_kien WHERE thanh_phan=? AND loai IN "
                          "('MASKED_FAULT','FAILURE','FIXED') ORDER BY id DESC LIMIT 1", (thanh_phan,)).fetchone()
        return r[0] if r and r[0] != "FIXED" else None
    except Exception:                                        # noqa: BLE001
        return None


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
        if trang_thai_mo(thanh_phan) is None:
            return None
        try:
            with _ket_noi() as c:
                r = c.execute("SELECT ts FROM su_kien WHERE thanh_phan=? AND loai IN ('MASKED_FAULT','FAILURE') "
                              "ORDER BY id DESC LIMIT 1", (thanh_phan,)).fetchone()
            giay = max(0.0, time.time() - r[0]) if r else None
        except Exception:                                    # noqa: BLE001
            giay = None
        ghi(thanh_phan, "FIXED", mo_ta + (f" (sau {giay:.1f} s)" if giay is not None else ""),
            ms=giay * 1000 if giay is not None else None)
        return giay


def mo_phien(ghi_chu=""):
    """Mở phiên nếu chưa có phiên nào đang mở. Trả về id phiên (hoặc None nếu lỗi đĩa)."""
    try:
        with _khoa, _ket_noi() as c:
            pid = _phien_dang_mo(c)
            if pid is None:
                pid = c.execute("INSERT INTO phien (bat_dau, ghi_chu) VALUES (?,?)", (time.time(), ghi_chu)).lastrowid
                moi = True
            else:
                moi = False
        if moi:
            ghi("he_thong", "INFO", f"Bắt đầu phiên #{pid} {ghi_chu}".strip())
        return pid
    except Exception as e:                                   # noqa: BLE001
        print(f"[FT] (không mở được phiên nhật ký lỗi: {e})", flush=True)
        return None


def dong_phien(ghi_chu="tắt trạm bình thường"):
    try:
        with _khoa, _ket_noi() as c:
            r = c.execute("SELECT id, bat_dau FROM phien WHERE ket_thuc IS NULL ORDER BY id DESC LIMIT 1").fetchone()
        if not r:
            return None
        pid, bat_dau = r
        ghi("he_thong", "INFO", f"Kết thúc phiên #{pid}: {ghi_chu}")
        with _khoa, _ket_noi() as c:
            c.execute("UPDATE phien SET ket_thuc=? WHERE id=?", (max(bat_dau, time.time()), pid))
        return pid
    except Exception as e:                                   # noqa: BLE001
        print(f"[FT] (không đóng được phiên nhật ký lỗi: {e})", flush=True)
        return None
