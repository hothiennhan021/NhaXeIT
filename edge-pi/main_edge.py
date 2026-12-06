"""
CỔNG EDGE GỬI LÊN SERVER (bản của nhóm, gộp từ edge_gateway).
Bản có GIAO DIỆN của chế độ này: `DISPLAY=:0 python tram_gui.py --server` (dùng chung xu_ly_su_kien bên dưới).
Chạy file này trực tiếp = bản không cửa sổ, in kết quả ra terminal.

Luồng mỗi xe:
  quẹt thẻ RFID → chụp webcam biển + webcam mặt (1 webcam: dùng chung 1 khung) → đọc biển số
  → [lấy vector mặt nếu chưa chắc server khớp biển – xem bien_chac_khop]
  → POST /api/gate-events → server trả ALLOWED/DENIED → mở barrier / từ chối

Khác bản gốc edge_gateway:
  - Bỏ phần Combros (combros_client.py, combros_config.json, biến vehicles_inside).
  - Dùng driver chung phan_cung.py thay cho drivers/ cũ: RST của RC522 đúng GPIO25
    (bản cũ đặt BCM trước nên thư viện mfrc522 tự chọn nhầm GPIO15 = chân 10), có chống
    quẹt lặp, không trả thẻ giả khi thiếu thư viện, servo dùng nguồn riêng theo config.py.
  - Thông báo 2 dòng (in ra terminal; sau sẽ hiện trên tram_gui.py qua VNC – nhóm không dùng LCD).
Giữ nguyên phần nhóm cập nhật 26/11: URL nha-xe-it.vercel.app, header X-API-Key từ biến môi trường
DEVICE_API_KEY, giữ kết nối HTTPS (Session), báo riêng lỗi 401 (sai key).
Chạy file này trực tiếp: timeout kết nối 2 s / đọc 10 s, gửi lại tối đa 3 lần cùng event_id.
Trạm (tram.py / tram_gui.py --server): 1 lần, kết nối 2 s / đọc 3 s (config.py) rồi chuyển sang cục bộ.

Chạy:
  echo 'DEVICE_API_KEY=<key backend đưa>' > thiet_bi.env && chmod 600 thiet_bi.env   # làm 1 lần
  python main_edge.py              # hoặc có giao diện: DISPLAY=:0 python tram_gui.py --server

Ghi chú:
  - Định dạng UID: phan_cung.py trả 4 byte = 8 ký tự hex in hoa (vd "3A5F2C1B").
    Bản cũ (SimpleMFRC522) gửi 5 byte gồm cả byte kiểm tra → thẻ đã nhập trên web theo
    bản cũ sẽ không khớp.
  - Vector mặt chỉ bỏ qua khi biển đọc được ĐÚNG ĐỊNH DẠNG và chắc chắn server sẽ khớp biển (so với
    biển đăng ký gợi ý, cùng công thức Levenshtein với server; không có gợi ý thì xét PLATE_CONF_MIN).
    Đoán sai (server từ chối vì biển lệch mà chưa có mặt) → lấy mặt rồi gửi lại 1 lần.
  - Ngưỡng khuôn mặt ở server là 35 % (FACE_THRESHOLD, cosine 0,35) – khớp trạm.
  - sim_bs / sim_km server trả về theo thang 0–100.
"""
import os
import sys
import time
import uuid

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

os.chdir(os.path.dirname(os.path.abspath(__file__)))   # để tìm được models/
sys.path.insert(0, os.getcwd())

import requests                                          # noqa: E402

import config as cf                                      # noqa: E402
import phan_cung as pc                                   # noqa: E402
from nhan_dien_bien_so import NhanDienBienSo, CameraNen, dung_dinh_dang, sim_bs  # noqa: E402
from tram import chon_cam_mat, ten_cam                   # noqa: E402
from khuon_mat import NhanDienKhuonMat                   # noqa: E402

# ─── Khoá thiết bị: đọc từ file thiet_bi.env (KHÔNG đưa lên git, .gitignore chặn *.env) ─
# Nội dung file, mỗi dòng KEY=giá_trị, ví dụ:
#   DEVICE_API_KEY=abc123...
#   SERVER_URL=https://nha-xe-it.vercel.app
# Biến môi trường đặt bằng `export` vẫn được ưu tiên hơn file.
if os.path.exists("thiet_bi.env"):
    with open("thiet_bi.env", encoding="utf-8") as _tep:
        for _dong in _tep:
            _dong = _dong.strip()
            if _dong and not _dong.startswith("#") and "=" in _dong:
                _k, _v = _dong.split("=", 1)
                os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

# ─── Cấu hình ─────────────────────────────────────────────────────────────────
_BASE_URL       = os.getenv("SERVER_URL", "https://nha-xe-it.vercel.app").rstrip("/")
SERVER_URL      = _BASE_URL if _BASE_URL.endswith("/api/gate-events") else _BASE_URL + "/api/gate-events"
DEVICE_API_KEY  = os.getenv("DEVICE_API_KEY", "")   # phải trùng DEVICE_API_KEY trên Vercel
REQUEST_TIMEOUT = 10        # giây (Neon có thể mất vài giây khi "thức dậy")
MAX_ATTEMPTS    = 3         # số lần gửi lại khi lỗi mạng (cùng event_id nên không bị ghi trùng)
GATE_ID        = 1          # 1: làn vào, 2: làn ra (khớp bảng gates trên server)
DIRECTION      = "IN"       # "IN" hoặc "OUT"
CAMERA_PLATE   = cf.CAM_BIEN   # webcam biển số
CAMERA_FACE    = cf.CAM_MAT    # webcam khuôn mặt; None hoặc không mở được → dùng chung webcam biển
PLATE_CONF_MIN = 0.85       # không có biển gợi ý: độ tin cậy khung biển dưới ngưỡng này → lấy thêm vector mặt
NGUONG_BIEN_SERVER = 85.0   # server cho qua bằng biển khi sim_bs (Levenshtein, thang 0–100) ≥ ngưỡng này
NGUONG_BIEN_XUNG_DOT = 55.0 # chiều RA đọc rõ biển VN hợp lệ nhưng sim_bs < 55% → từ chối cứng (chặn tráo xe)
# ──────────────────────────────────────────────────────────────────────────────


def post_gate_event(session, payload, so_lan=None, timeout=None):
    """Gửi sự kiện, thử lại khi lỗi mạng/timeout. Backend chống trùng theo event_id.
    so_lan: số lần thử (mặc định MAX_ATTEMPTS). Trạm có dự phòng cục bộ dùng so_lan=1 để chuyển nhanh.
    timeout: số giây hoặc (kết nối, đọc).
    Lỗi kết nối TỨC THÌ (không phải timeout) được gửi lại ngay 1 lần, không tính vào so_lan: thường là socket
    keep-alive cũ đã bị server/router đóng, gửi lại trên kết nối mới là được – tránh báo nhầm OFFLINE."""
    last_exc = None
    so_lan = so_lan or MAX_ATTEMPTS
    timeout = timeout or (cf.SERVER_CONNECT_TIMEOUT_GIAY, REQUEST_TIMEOUT)
    attempt, gui_lai_ngay = 0, True
    while attempt < so_lan:
        attempt += 1
        try:
            resp = session.post(SERVER_URL, json=payload, timeout=timeout)
            if resp.status_code == 401 or (resp.status_code == 429 and resp.headers.get("X-Auth-Throttle") == "1"):
                raise PermissionError(f"Sai DEVICE_API_KEY (HTTP {resp.status_code})")
            resp.raise_for_status()
            return resp.json()
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            last_exc = exc
            if gui_lai_ngay and not isinstance(exc, requests.exceptions.Timeout):
                gui_lai_ngay = False
                attempt -= 1
                print(f"[NET]   Kết nối bị đóng ({exc.__class__.__name__}) → gửi lại ngay (cùng event_id)")
                continue
            print(f"[NET]   Lần {attempt}/{so_lan} lỗi mạng: {exc.__class__.__name__}")
            if attempt < so_lan:
                time.sleep(1)
    raise last_exc


def tao_session():
    """Giữ kết nối HTTPS (keep-alive): chỉ bắt tay TCP+TLS lần đầu, các lần sau nhanh hơn."""
    session = requests.Session()
    session.headers.update({"X-API-Key": DEVICE_API_KEY})
    if not DEVICE_API_KEY:
        print("[WARN] Chưa có DEVICE_API_KEY (thiet_bi.env hoặc export) – server sẽ từ chối (401)")
    return session


def chuan_bien(b):
    return "".join(ch for ch in (b or "").upper() if ("A" <= ch <= "Z") or ("0" <= ch <= "9"))


def la_bien_vn(b):
    s = chuan_bien(b)
    return bool(s) and dung_dinh_dang([s])


def ty_le_bien(a, b):
    """sim_bs theo đúng khoảng cách chỉnh sửa Levenshtein (thang 0–100), đồng nhất với app.py & công thức 4.1."""
    a, b = chuan_bien(a), chuan_bien(b)
    return round(sim_bs(a, b) * 100.0, 2) if a and b else 0.0


def bien_chac_khop(kq, bien_goi_y=None):
    """True khi chắc server sẽ cho qua bằng biển số → khỏi tính vector mặt (~150–190 ms trên Pi).
    Biển sai định dạng / bị che / đọc nhầm / chỉ suy ra từ CLAHE khi chưa biết biển đăng ký thì luôn lấy thêm mặt."""
    if not (kq.get("thay_bien") and kq.get("dung_dinh_dang")):
        return False
    if bien_goi_y:
        return ty_le_bien(bien_goi_y, kq.get("bien_so")) >= NGUONG_BIEN_SERVER
    if kq.get("clahe_rescued"):
        return False
    return kq.get("tin_cay_bien", 0.0) >= PLATE_CONF_MIN


def thu_thap(frame, frame_face, plate_model, face_model, bien_goi_y=None, kq_bien_san=None, pool_ai=None):
    """Đọc biển số; chưa chắc server khớp biển (bien_chac_khop) thì lấy thêm vector mặt.
    - kq_bien_san: kết quả đọc trước suy đoán (Speculation) còn hạn TTL → bỏ qua chạy lại YOLO biển số (0 ms).
    - pool_ai: khi chưa biết bien_goi_y và chưa có kq_bien_san, chạy song song biển số + khuôn mặt trên 4 nhân Cortex-A72.
    AI 1 (biển số) lỗi → coi như không thấy biển, AI 2 (khuôn mặt) làm thay (che giấu lỗi)."""
    plate_number, plate_conf = "", 0.0
    spec_hit = kq_bien_san is not None
    face_vec = None
    mat_ms = 0.0

    def _chay_bien():
        if kq_bien_san is not None:
            return kq_bien_san
        try:
            return plate_model.chay(frame) if frame is not None else {}
        except Exception as e:                                # noqa: BLE001
            print(f"[PLATE] Lỗi mô hình biển số: {e} → chuyển sang khuôn mặt")
            try:
                import nhat_ky_loi as nk
                nk.ghi("ai_bien_so", "MASKED_FAULT", f"lỗi mô hình: {e} → dùng khuôn mặt")
                nk.da_sua("ai_bien_so", "lượt sau chạy lại bình thường")
            except Exception:                                 # noqa: BLE001
                pass
            return {}

    chay_song_song = (
        kq_bien_san is None
        and pool_ai is not None
        and getattr(cf, "SONG_SONG_AI", True)
        and not bien_goi_y
        and frame is not None
        and frame_face is not None
    )

    if chay_song_song:
        fut_b = pool_ai.submit(_chay_bien)
        fut_m = pool_ai.submit(face_model.vector, frame_face)
        kq = fut_b.result()
        face_vec = fut_m.result()
        mat_ms = float(getattr(face_model, "thoi_gian_ms", 0.0))
        bo_mat = False
    else:
        kq = _chay_bien()
        bo_mat = bien_chac_khop(kq, bien_goi_y)
        if not bo_mat and frame_face is not None:
            print("[FACE]  Chưa chắc khớp biển → lấy vector mặt...")
            face_vec = face_model.vector(frame_face)
            mat_ms = float(getattr(face_model, "thoi_gian_ms", 0.0))

    if kq.get("thay_bien"):
        plate_number = kq["bien_so"]
        plate_conf = kq["tin_cay_bien"]
        if spec_hit:
            print(f"[PLATE] '{plate_number}'  conf={plate_conf * 100:.1f}%  (0 ms – ĐỌC TRƯỚC SUY ĐOÁN)")
        else:
            print(f"[PLATE] '{plate_number}'  conf={plate_conf * 100:.1f}%  "
                  f"({kq.get('phat_hien_bien_ms', 0):.0f}+{kq.get('nhan_dang_ky_tu_ms', 0):.0f} ms)")
    else:
        print("[PLATE] Không thấy biển")

    if not bo_mat and frame_face is not None:
        if face_vec is not None:
            print(f"[FACE]  Vector {len(face_vec)} chiều  {mat_ms:.0f} ms"
                  + (" (song song)" if chay_song_song else ""))
        else:
            print("[FACE]  Không thấy mặt")

    stage_ms = {
        "bien_ms": 0.0 if spec_hit else round(float(kq.get("phat_hien_bien_ms", 0.0)), 1),
        "ky_tu_ms": 0.0 if spec_hit else round(float(kq.get("nhan_dang_ky_tu_ms", 0.0)), 1),
        "mat_ms": round(mat_ms, 1),
        "spec_hit": int(spec_hit),
    }
    return {
        "plate": plate_number,
        "plate_conf": plate_conf,
        "clahe_rescued": bool(kq.get("clahe_rescued", False)),
        "face_vec": face_vec,
        "bo_mat": bo_mat,
        "stage_ms": stage_ms,
    }


def tao_payload(uid_rfid, direction, gate_id, tt, lane_mode="auto", occurred_at=None):
    return {
        "event_id": f"EVT-{gate_id}-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}",
        "gate_id": gate_id,
        "uid_rfid": uid_rfid,
        "direction": direction,
        "plate_read": (tt["plate"][:20] if tt["plate"] else None),
        "plate_clahe_only": bool(tt.get("clahe_rescued", False)),
        "face_embedding": tt["face_vec"].tolist() if tt["face_vec"] is not None else None,
        "lane_mode": lane_mode,
        "occurred_at": round(float(occurred_at if occurred_at is not None else time.time()), 3),
    }


def gui_su_kien(session, payload, so_lan=None, timeout=None):
    data = post_gate_event(session, payload, so_lan, timeout)
    data.setdefault("result", "DENIED")
    data.setdefault("reason", "")
    print(f"[SERVER] {data['result']} | {data['reason']}")
    print(f"[SERVER] sim_plate={float(data.get('sim_bs', 0)):.1f}%  "
          f"sim_face={float(data.get('sim_km', 0)):.1f}%  "
          f"user='{data.get('user', '?')}'  apt='{data.get('apartment', '?')}'")
    return data


_BIEN_SERVER = {}


def xu_ly_su_kien(session, uid_rfid, direction, gate_id, frame, frame_face, plate_model, face_model):
    """1 lượt quẹt thẻ: thu thập biển/mặt → POST → trả JSON của server (dùng cho main_edge.py).
    Lỗi: PermissionError (sai key), requests.exceptions.RequestException (mạng/server)."""
    uid_norm = (uid_rfid or "").strip().upper()
    tt = thu_thap(frame, frame_face, plate_model, face_model, _BIEN_SERVER.get(uid_norm))
    data = gui_su_kien(session, tao_payload(uid_norm, direction, gate_id, tt))
    if "plate_registered" in data:
        _BIEN_SERVER[uid_norm] = data["plate_registered"]
    bien_dk_sv = data.get("plate_registered") or ""
    xung_dot_bien_ra = (
        str(direction).upper() == "OUT"
        and not tt.get("clahe_rescued")
        and bien_dk_sv
        and tt.get("plate")
        and la_bien_vn(tt["plate"])
        and ty_le_bien(bien_dk_sv, tt["plate"]) < NGUONG_BIEN_XUNG_DOT
    )
    if (tt.get("bo_mat") and data.get("result") == "DENIED" and not data.get("face_used")
            and "plate_registered" in data and data.get("status") != "ignored"
            and not xung_dot_bien_ra and frame_face is not None):
        print("[FACE]  Server báo lệch biển và chưa có mặt → lấy vector mặt, gửi lại")
        tt["face_vec"] = face_model.vector(frame_face)
        if tt["face_vec"] is not None:
            data = gui_su_kien(session, tao_payload(uid_norm, direction, gate_id, tt))
            if "plate_registered" in data:
                _BIEN_SERVER[uid_norm] = data["plate_registered"]
    data["_plate"] = tt["plate"]
    return data


def run_gate():
    session = tao_session()
    tb = pc.tao_bang_thong_bao()
    tb.hien("NHÀ XE IT", "Đang khởi động...")
    barrier = pc.tao_barrier()            # đóng ngay khi khởi tạo
    reader = pc.tao_dau_doc()             # không có RC522 → gõ UID ở bàn phím

    print("[INIT] Tải mô hình biển số (YOLO NCNN)...")
    plate_model = NhanDienBienSo()
    print("[INIT] Tải mô hình khuôn mặt (InsightFace buffalo_sc)...")
    face_model = NhanDienKhuonMat()
    cam_face = chon_cam_mat(CAMERA_PLATE, CAMERA_FACE)
    print(f"[INIT] Mở camera biển số {ten_cam(CAMERA_PLATE)}...")
    camera = CameraNen(CAMERA_PLATE)
    if cam_face is not None:
        print(f"[INIT] Mở camera khuôn mặt {ten_cam(cam_face)}...")
        camera_face = CameraNen(cam_face)
    else:
        print("[INIT] 1 camera: biển số và khuôn mặt dùng chung khung hình")
        camera_face = None

    print("=" * 60)
    print(f"[READY] Cổng #{GATE_ID}  Chiều={DIRECTION}")
    print(f"[READY] Server : {SERVER_URL}")
    print(f"[READY] RFID: {reader.ten} | Barrier: {barrier.ten}")
    print("=" * 60)
    tb.hien("NHÀ XE IT", "MỜI QUẸT THẺ")

    try:
        while True:
            # ── 1. Chờ quẹt thẻ ───────────────────────────────────────────
            uid_rfid = reader.doc(0.1)
            if not uid_rfid:
                continue
            if uid_rfid.lower() == "q":
                break
            print(f"\n[RFID]  Thẻ: {uid_rfid}")
            tb.hien("ĐANG XỬ LÝ...", "Xe vào" if DIRECTION == "IN" else "Xe ra")
            t0 = time.perf_counter()

            # ── 2. Chụp khung hình (1 webcam: dùng chung cho biển và mặt) ──
            # 2 camera: chụp cả 2 ngay lúc quẹt thẻ (chụp chỉ giải mã 1 khung, ~10-20 ms)
            frame = camera.chup()
            frame_face = camera_face.chup() if camera_face else frame

            try:
                data = xu_ly_su_kien(session, uid_rfid, DIRECTION, GATE_ID, frame, frame_face,
                                     plate_model, face_model)
                result, reason = data["result"], data["reason"]

                # ── 6. Barrier + thông báo─────────────────────────────────
                if result == "ALLOWED":
                    barrier.mo()                 # tự đóng sau cf.BARRIER_MO_GIAY
                    tb.hien("CHO VÀO" if DIRECTION == "IN" else "CHO RA", str(data.get("user", "")))
                else:
                    tb.hien("TỪ CHỐI", reason)
                print(f"[GATE]  quẹt thẻ → kết quả: {(time.perf_counter() - t0) * 1000:.0f} ms")
            except PermissionError as exc:
                print(f"[ERROR] {exc}")
                tb.hien("LỖI HỆ THỐNG", "Sai khoá thiết bị")
            except requests.exceptions.RequestException as exc:
                print(f"[ERROR] Không gọi được server: {SERVER_URL} ({exc.__class__.__name__})")
                tb.hien("LỖI KẾT NỐI", "Thử lại sau")
            except Exception as exc:
                print(f"[ERROR] {exc}")
                barrier.dong()
                tb.hien("LỖI HỆ THỐNG", "Quẹt lại thẻ")

            time.sleep(cf.THONG_BAO_GIU_GIAY)
            tb.hien("NHÀ XE IT", "MỜI QUẸT THẺ")

    except KeyboardInterrupt:
        print("\n[STOP] Dừng cổng edge...")
    finally:
        camera.dong()
        if camera_face:
            camera_face.dong()
        barrier.tat()
        tb.hien("NHÀ XE IT", "Tạm ngừng")
        reader.dong()


if __name__ == "__main__":
    run_gate()
