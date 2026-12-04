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


def doc_json(f):
    da_cho = False
    for lan in range(20):
        if not os.path.exists(f):
            return {}
        try:
            with open(f, encoding="utf-8") as fp:
                return json.load(fp)
        except PermissionError:               # chỉ gặp trên Windows (laptop): file đang được os.replace
            if lan == 19:
                raise
            time.sleep(0.01)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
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
                break
            except PermissionError:           # chỉ gặp trên Windows (laptop) khi file đang được mở để đọc
                if lan == 19:
                    raise
                time.sleep(0.01)
    finally:
        if os.path.exists(tam):
            os.remove(tam)
