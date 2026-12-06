"""
Web UI cho trạm đăng ký khuôn mặt (chạy LOCAL trên laptop ban quản lý).

    python web_ui.py                 # mở http://127.0.0.1:8765 trên trình duyệt
    python web_ui.py --port 9000 --khong-mo

Hai cách lấy ảnh (ảnh chỉ đi từ trình duyệt -> tiến trình Python trên CHÍNH máy này):
  1. Ảnh raw từ webcam: chụp trực tiếp trong trình duyệt theo 20 tư thế / 6 phase.
  2. Nhập ảnh từ máy: chọn nhiều file ảnh hoặc cả thư mục.
Sau đó tính tối đa 5 vector 512 chiều (dùng lại tram_dang_ky.tinh_vector_tu_anh,
buffalo_sc, det_size 320) -> tải file JSON về (offline) hoặc gửi thẳng lên server.

Server chỉ nghe 127.0.0.1 nên máy khác trong mạng không truy cập được.
"""
import argparse
import base64
import json
import math
import os
import secrets
import socket
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

import tram_dang_ky as tdk

THU_MUC_TOOL = os.path.dirname(os.path.abspath(__file__))
TRANG_HTML = os.path.join(THU_MUC_TOOL, "web_ui.html")
GIOI_HAN_BODY = 80 * 1024 * 1024        # 80 MB / lần tính (khoảng 20-40 ảnh)
SO_ANH_TOI_DA = 60

_km = None
_khoa_km = threading.Lock()
_LOCAL_TOKEN = secrets.token_urlsafe(24)
_SERVER_PORT = 8765


def lay_km():
    """Nạp mô hình 1 lần; InsightFace không an toàn đa luồng nên dùng chung 1 khóa."""
    global _km
    if _km is None:
        _km = tdk.NhanDienKhuonMat()
    return _km


def giai_ma_anh(data_url):
    """'data:image/jpeg;base64,...' hoặc base64 thuần -> ảnh BGR (None nếu lỗi)."""
    if "," in data_url[:100]:
        data_url = data_url.split(",", 1)[1]
    try:
        buf = np.frombuffer(base64.b64decode(data_url), dtype=np.uint8)
    except (ValueError, TypeError):
        return None
    return cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None


def ten_an_toan(ten):
    ten = "".join(c if c.isalnum() or c in "-_" else "_" for c in (ten or "").strip())
    return ten[:50] or "nguoi"


class LoiYeuCau(Exception):
    def __init__(self, ma, thong_bao):
        super().__init__(thong_bao)
        self.ma = ma


# ============================================================ API
def api_trang_thai(_body):
    tdk.doc_env()
    return {
        "mo_hinh": tdk.GOI_MO_HINH,
        "det_size": list(tdk.DET_SIZE),
        "nguong": tdk.NGUONG,
        "so_vector_toi_da": tdk.SO_VECTOR_TOI_DA,
        "da_nap_mo_hinh": _km is not None,
        "co_server": bool(os.getenv("SERVER_URL") and os.getenv("ADMIN_KEY")),
        "server": os.getenv("SERVER_URL", "").rstrip("/"),
        "phase": [{"phase": p, "chuan_bi": cb, "tu_the": tt} for p, cb, tt in tdk.DS_ANH],
    }


def api_tinh(body):
    ds = body.get("anh") or []
    if not ds:
        raise LoiYeuCau(400, "Chưa có ảnh nào")
    if len(ds) > SO_ANH_TOI_DA:
        raise LoiYeuCau(400, f"Tối đa {SO_ANH_TOI_DA} ảnh mỗi lần")
    ten = ten_an_toan(body.get("ten"))
    so_vector = int(body.get("so_vector") or tdk.SO_VECTOR_TOI_DA)
    nhat_ky = []
    cap = [(a.get("ten") or f"anh_{i+1:02d}", giai_ma_anh(a.get("data") or "")) for i, a in enumerate(ds)]
    with _khoa_km:
        try:
            du_lieu = tdk.tinh_vector_tu_anh(cap, so_vector, lay_km(), ten, ghi=nhat_ky.append)
        except ValueError as e:
            raise LoiYeuCau(422, f"{e}\n" + "\n".join(nhat_ky))
    if body.get("luu_may"):
        duong_dan = os.path.join(THU_MUC_TOOL, "vector", f"{ten}.json")
        tdk.luu_json(du_lieu, duong_dan)
        nhat_ky.append(f"Đã lưu trên máy: {duong_dan}")
    return {"du_lieu": du_lieu, "nhat_ky": "\n".join(nhat_ky).strip()}


def _la_so_hop_le(x):
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return False
    try:
        v = float(x)
    except OverflowError:
        return False
    return math.isfinite(v) and abs(v) <= 3.4028234e38


def _vector_tu_body(body):
    vs = body.get("face_embeddings") or []
    if not vs or not all(
        isinstance(v, list)
        and len(v) == 512
        and all(_la_so_hop_le(x) for x in v)
        for v in vs
    ):
        raise LoiYeuCau(400, "Không có vector 512 chiều hợp lệ")
    if len(vs) > tdk.SO_VECTOR_TOI_DA:
        sys.stderr.write(f"[web] Cảnh báo: nhận {len(vs)} vector, chỉ giữ {tdk.SO_VECTOR_TOI_DA} vector đầu.\n")
    return vs[:tdk.SO_VECTOR_TOI_DA]


def api_residents(_body):
    return tdk.goi_api("GET", "/api/residents")


def api_tai_len(body):
    uid = int(body.get("user_id") or 0)
    if uid <= 0:
        raise LoiYeuCau(400, "Thiếu user_id")
    return tdk.goi_api("POST", f"/api/residents/{uid}/face",
                       {"face_embeddings": _vector_tu_body(body), "replace": bool(body.get("replace", True))})


def api_dang_ky_moi(body):
    if "uid_rfid" in body and not (isinstance(body["uid_rfid"], str) and body["uid_rfid"].strip()):
        raise LoiYeuCau(400, "uid_rfid phải là chuỗi hợp lệ")
    thieu = [k for k in ("full_name", "apartment", "uid_rfid", "plate_number") if not body.get(k)]
    if thieu:
        raise LoiYeuCau(400, "Thiếu: " + ", ".join(thieu))
    return tdk.goi_api("POST", "/api/register-parking", {
        "full_name": body["full_name"], "apartment": body["apartment"], "phone": body.get("phone") or None,
        "uid_rfid": body["uid_rfid"].strip().upper(), "plate_number": body["plate_number"],
        "vehicle_type": body.get("vehicle_type") or "xe máy",
        "face_embeddings": _vector_tu_body(body),
    })


TUYEN = {
    ("GET", "/api/trang-thai"): api_trang_thai,
    ("POST", "/api/tinh"): api_tinh,
    ("GET", "/api/residents"): api_residents,
    ("POST", "/api/tai-len"): api_tai_len,
    ("POST", "/api/dang-ky-moi"): api_dang_ky_moi,
}


class XuLy(BaseHTTPRequestHandler):
    server_version = "TramDangKy/1.0"

    def log_message(self, fmt, *args):          # gọn log, không in body (có ảnh/vector)
        sys.stderr.write(f"[web] {self.command} {self.path.split('?')[0]} -> {args[1] if len(args) > 1 else ''}\n")

    def _gui(self, ma, du_lieu, kieu="application/json; charset=utf-8"):
        raw = du_lieu if isinstance(du_lieu, bytes) else json.dumps(du_lieu, ensure_ascii=False).encode("utf-8")
        self.send_response(ma)
        self.send_header("Content-Type", kieu)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _host_hop_le(self):
        """Chặn DNS-rebinding: chỉ nhận Host là 127.0.0.1/localhost."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost")

    def _origin_hop_le(self):
        """Chặn CSRF / tiến trình lạ: bắt buộc POST có Origin khớp đúng cổng cục bộ và token phiên."""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return False
        try:
            p = urllib.parse.urlparse(origin)
        except ValueError:
            return False
        return p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost") and p.port == _SERVER_PORT

    def _token_hop_le(self):
        tok = (self.headers.get("X-Local-Token") or "").strip()
        return bool(tok) and secrets.compare_digest(tok, _LOCAL_TOKEN)

    def _xu_ly(self, phuong_thuc):
        if not self._host_hop_le():
            return self._gui(403, {"detail": "Chỉ truy cập qua 127.0.0.1"})
        duong = self.path.split("?")[0]
        if phuong_thuc == "GET" and duong in ("/", "/index.html"):
            with open(TRANG_HTML, "rb") as f:
                html_bytes = f.read().replace(b"__LOCAL_SESSION_TOKEN__", _LOCAL_TOKEN.encode("ascii"))
                return self._gui(200, html_bytes, "text/html; charset=utf-8")
        if not self._token_hop_le():
            return self._gui(403, {"detail": "Thiếu hoặc sai phiên cục bộ (hãy tải lại trang trên trình duyệt)"})
        if phuong_thuc == "POST" and not self._origin_hop_le():
            return self._gui(403, {"detail": "Origin không hợp lệ"})
        ham = TUYEN.get((phuong_thuc, duong))
        if not ham:
            return self._gui(404, {"detail": "Không có đường dẫn này"})
        try:
            body = {}
            if phuong_thuc == "POST":
                if "application/json" not in (self.headers.get("Content-Type") or ""):
                    raise LoiYeuCau(415, "Cần Content-Type: application/json")
                do_dai = int(self.headers.get("Content-Length") or 0)
                if do_dai < 0:
                    raise LoiYeuCau(400, "Content-Length không hợp lệ")
                if do_dai > GIOI_HAN_BODY:
                    raise LoiYeuCau(413, "Dữ liệu quá lớn")
                body = json.loads(self.rfile.read(do_dai) or b"{}")
                if not isinstance(body, dict):
                    raise LoiYeuCau(400, "Body JSON phải là đối tượng (object)")
            self._gui(200, ham(body))
        except LoiYeuCau as e:
            self._gui(e.ma, {"detail": str(e)})
        except SystemExit as e:                   # goi_api báo lỗi bằng SystemExit
            self._gui(502, {"detail": str(e)})
        except (ValueError, KeyError) as e:
            self._gui(400, {"detail": f"Dữ liệu không hợp lệ: {e}"})
        except Exception as e:                    # noqa: BLE001 - trả lỗi cho UI thay vì sập server
            self._gui(500, {"detail": f"Lỗi: {e}"})

    def do_GET(self):
        self._xu_ly("GET")

    def do_POST(self):
        self._xu_ly("POST")


def chon_cong(port, so_lan=20):
    """Windows cho phép bind 127.0.0.1:P dù đã có tiến trình nghe 0.0.0.0:P -> 2 server
    tranh nhau. Thử kết nối trước: có ai trả lời thì dùng cổng kế tiếp."""
    for p in range(port, port + so_lan):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise SystemExit(f"Không tìm được cổng trống từ {port} đến {port + so_lan - 1}")


def main():
    ap = argparse.ArgumentParser(description="Web UI trạm đăng ký khuôn mặt (local)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--khong-mo", action="store_true", help="không tự mở trình duyệt")
    a = ap.parse_args()

    global _SERVER_PORT
    port = chon_cong(a.port)
    _SERVER_PORT = port
    if port != a.port:
        print(f"! Cổng {a.port} đang có chương trình khác dùng -> chuyển sang {port}")
    may = ThreadingHTTPServer(("127.0.0.1", port), XuLy)
    url = f"http://127.0.0.1:{port}/"
    print(f"Trạm đăng ký đang chạy: {url}  (Ctrl+C để tắt)")
    def nap_truoc():
        with _khoa_km:
            lay_km()
        print("Đã nạp mô hình", tdk.GOI_MO_HINH)
    threading.Thread(target=nap_truoc, daemon=True).start()
    if not a.khong_mo:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        may.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        may.server_close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    main()
