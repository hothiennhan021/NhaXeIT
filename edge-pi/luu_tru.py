"""
Đọc/ghi các file JSON trạng thái của trạm (cu_dan.json, the_rfid.json, bai_xe.json, trong_bai_server.json).

- ghi_json: ghi NGUYÊN TỬ (file tạm rồi os.replace). Luồng giao diện đọc file 10 lần/giây trong lúc luồng
  xử lý ghi; mất điện / kill giữa lúc ghi cũng chỉ còn bản cũ hoặc bản mới, không bao giờ là file dở dang.
- doc_json: file hỏng (ví dụ sửa tay dở dang) thì cất sang <tên>.hong-<thời gian> và trả {} thay vì làm
  trạm chết ở mọi lượt quẹt / vòng khởi động lại.
"""
import json
import os
import threading
import time

KHOA_TRONG_BAI = threading.RLock()
_phien_trong_bai = 0


def tang_phien_trong_bai():
    global _phien_trong_bai
    with KHOA_TRONG_BAI:
        _phien_trong_bai += 1
        return _phien_trong_bai


def lay_phien_trong_bai():
    with KHOA_TRONG_BAI:
        return _phien_trong_bai


def _fsync_thu_muc_cha(duong_dan):
    if os.name != "posix":
        return
    thu_muc = os.path.dirname(os.path.abspath(duong_dan)) or "."
    try:
        fd = os.open(thu_muc, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def doc_json(f):
    da_cho = False
    for lan in range(20):
        if not os.path.exists(f):
            return {}
        try:
            with open(f, encoding="utf-8") as fp:
                d = json.load(fp)
            if not isinstance(d, dict):
                raise ValueError(f"gốc JSON là {type(d).__name__}, cần dict")
            return d
        except PermissionError:               # chỉ gặp trên Windows (laptop): file đang được os.replace
            if lan == 19:
                raise
            time.sleep(0.01)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as e:
            if not da_cho:                    # có thể đang bị sửa tay: đợi 1 nhịp rồi đọc lại
                da_cho = True
                time.sleep(0.05)
                continue
            hong = f"{f}.hong-{int(time.time())}"
            try:
                os.replace(f, hong)
            except OSError:
                pass
            print(f"[LƯU TRỮ] {f} hỏng ({e}) → cất sang {hong}, tạm dùng dữ liệu rỗng", flush=True)
            return {}
    return {}


def ghi_json(f, d):
    tam = f"{f}.tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        with open(tam, "w", encoding="utf-8") as fp:
            json.dump(d, fp, ensure_ascii=False, indent=2)
            fp.flush()
            os.fsync(fp.fileno())
        for lan in range(20):
            try:
                os.replace(tam, f)            # đổi tên là nguyên tử trên cùng ổ đĩa
                _fsync_thu_muc_cha(f)
                break
            except PermissionError:           # chỉ gặp trên Windows (laptop) khi file đang được mở để đọc
                if lan == 19:
                    raise
                time.sleep(0.01)
    finally:
        if os.path.exists(tam):
            os.remove(tam)


def thu_muc_ramdisk(ten_con="anh_tam", bat=True):
    """Trên Linux (Raspberry Pi OS), trả về đường dẫn trên /dev/shm (tmpfs nằm trong LPDDR4 RAM)
    để ghi ảnh bằng chứng thường nhật và tệp tạm ở tốc độ bộ nhớ (~100 ns), tránh làm mòn chu kỳ
    xóa/ghi (ERASE/Program) của thẻ nhớ microSD NAND Flash (Lecture 5).
    Trên Windows hoặc khi tắt cờ bat, trả về None để dùng thư mục mặc định trên đĩa."""
    if not bat or os.name != "posix":
        return None
    goc_shm = "/dev/shm"
    if not (os.path.isdir(goc_shm) and os.access(goc_shm, os.W_OK)):
        return None
    dich = os.path.join(goc_shm, "nhaxe_it", ten_con)
    try:
        os.makedirs(dich, exist_ok=True)
        return dich
    except OSError:
        return None


def don_vong_dem_tep(thu_muc, toi_da=120):
    """Giữ tối đa `toi_da` tệp mới nhất trong thư mục RAMDISK (ring buffer), tự xóa tệp cũ nhất."""
    if not thu_muc or toi_da <= 0 or not os.path.isdir(thu_muc):
        return
    try:
        tep = []
        with os.scandir(thu_muc) as it:
            for e in it:
                if e.is_file():
                    try:
                        tep.append((e.stat().st_mtime, e.path))
                    except OSError:
                        pass
        if len(tep) <= toi_da:
            return
        tep.sort(key=lambda x: x[0])
        for _, duong in tep[: len(tep) - toi_da]:
            try:
                os.remove(duong)
            except OSError:
                pass
    except OSError:
        pass
