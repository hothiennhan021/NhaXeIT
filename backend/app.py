import os
import hmac
import json
import time
import math
import hashlib
import ipaddress
import threading
from collections import OrderedDict, deque
from contextlib import contextmanager
from psycopg2 import pool as pg_pool, OperationalError, InterfaceError
from psycopg2.errors import UniqueViolation
from psycopg2.extensions import connection as PgConnection
from psycopg2.extras import RealDictCursor
from fastapi import FastAPI, HTTPException, Header, Depends, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel
from typing import Optional, List
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")      # Neon connection string (pooled)
ADMIN_KEY = os.getenv("ADMIN_KEY", "")        # khóa cho trang web quản trị
DEVICE_KEY = os.getenv("DEVICE_API_KEY", "")  # khóa cho Raspberry Pi / đầu đọc thẻ


def _parse_face_threshold() -> float:
    raw = os.getenv("FACE_THRESHOLD", "35.0")
    try:
        val = float(raw)
        if not math.isfinite(val):
            return 35.0
    except (TypeError, ValueError):
        return 35.0
    return max(0.0, min(100.0, val))


def _parse_int_env(name: str, default: int, min_val: int = 1) -> int:
    try:
        return max(min_val, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


# Ngưỡng Sim_KM (%) cho buffalo_sc, chọn thực nghiệm trên Logitech C270 (báo cáo mục 4.4.1)
FACE_THRESHOLD = _parse_face_threshold()
FACE_DIM = 512
MAX_FACES = 5
_FLOAT32_MAX = 3.4028234e38
SCAN_BUFFER_TTL_S = 30.0
PLATE_CONFLICT_PCT = 55.0
VEHICLE_TYPES = ("xe máy", "ô tô", "xe đạp điện")
CARD_STATUSES = ("active", "locked", "lost")
ONLINE_MODES = ("ONLINE", "DEGRADED", "OFFLINE", "IDLE")


def _normalize_plate(p: Optional[str]) -> str:
    return "".join(ch for ch in (p or "").upper() if ("A" <= ch <= "Z") or ("0" <= ch <= "9"))


def _is_valid_vn_plate(p: Optional[str]) -> bool:
    """Kiểm tra biển số chuẩn hóa có khớp định dạng biển xe Việt Nam (^\\d{2}[A-Z][A-Z0-9]?\\d{4,5}$) hay không."""
    s = _normalize_plate(p)
    if len(s) not in (7, 8, 9):
        return False
    if not ("0" <= s[0] <= "9" and "0" <= s[1] <= "9" and "A" <= s[2] <= "Z"):
        return False
    duoi = s[3:] if len(s) == 7 else s[4:]
    return all("0" <= c <= "9" for c in duoi)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = curr
    return prev[-1]


def _plate_similarity_pct(a: Optional[str], b: Optional[str]) -> float:
    """Độ tương đồng biển số theo khoảng cách chỉnh sửa Levenshtein (thang 0–100%),
    đồng nhất với công thức 4.1 trong báo cáo và module edge-pi/nhan_dien_bien_so.py."""
    na, nb = _normalize_plate(a), _normalize_plate(b)
    if not na or not nb:
        return 0.0
    return round((1.0 - _levenshtein(na, nb) / max(len(na), len(nb))) * 100.0, 2)


def _parse_pgvector_text(raw: Optional[str]) -> Optional[List[float]]:
    if not raw:
        return None
    s = raw.strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1]
    if not s:
        return None
    try:
        vec = [round(float(x), 8) for x in s.split(",")]
    except ValueError:
        return None
    return vec if len(vec) == FACE_DIM else None


_TELEMETRY_DDL = """
CREATE TABLE IF NOT EXISTS edge_telemetry (
    gate_id INT PRIMARY KEY,
    updated_at DOUBLE PRECISION NOT NULL,
    online_mode VARCHAR(20) NOT NULL DEFAULT 'ONLINE',
    queue_depth INT NOT NULL DEFAULT 0,
    masked_faults INT NOT NULL DEFAULT 0,
    failures INT NOT NULL DEFAULT 0,
    mttf_s DOUBLE PRECISION,
    mttr_s DOUBLE PRECISION,
    availability_pct DOUBLE PRECISION,
    service_availability_pct DOUBLE PRECISION,
    detail_json TEXT
);
"""
_TELEMETRY_READY = False
_TELEMETRY_LOCK = threading.Lock()
DB_POOL_MAX = _parse_int_env("DB_POOL_MAX", 5, min_val=1)
DB_POOL_MIN = min(DB_POOL_MAX, _parse_int_env("DB_POOL_MIN", 1, min_val=1))
DB_POOL_WAIT_S = _parse_int_env("DB_POOL_WAIT_S", 5, min_val=1)
DB_IDLE_RECYCLE_S = _parse_int_env("DB_IDLE_RECYCLE_S", 240, min_val=10)

_TZ_SQL = "SET LOCAL TIME ZONE 'Asia/Ho_Chi_Minh';"
_POOL = None
_POOL_CREATED_AT = 0.0
_POOL_LOCK = threading.Lock()
_POOL_SEM = threading.BoundedSemaphore(DB_POOL_MAX)
_CONN_LAST_USED: dict[int, float] = {}

app = FastAPI(title="Smart Parking Management System", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Auth-Throttle", "Server-Timing", "ETag"],
)


@app.middleware("http")
async def add_server_timing(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    dur_ms = (time.perf_counter() - t0) * 1000.0
    response.headers["Server-Timing"] = f"app;dur={dur_ms:.1f}"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


_AUTH_FAIL_LOCK = threading.Lock()
_AUTH_FAIL_BUCKETS: "OrderedDict[tuple[str, str], deque[float]]" = OrderedDict()
_AUTH_OVERFLOW_FAILS: "deque[float]" = deque()
_AUTH_FAIL_WINDOW_S = 60.0
_AUTH_FAIL_LIMIT = 30
_AUTH_FAIL_MAX_BUCKETS = 2048


def _canon_ip(raw: str) -> Optional[str]:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        ip_obj = ipaddress.ip_address(s)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        return str(ip_obj)
    except ValueError:
        return None


_ON_VERCEL = bool(os.getenv("VERCEL"))
_TRUSTED_PROXIES = {
    cip for cip in (_canon_ip(ip) for ip in os.getenv("TRUSTED_PROXIES", "").split(",")) if cip is not None
}


def _client_ip(request: Optional[Request]) -> str:
    if request is None:
        return "local"
    raw_peer = str(request.client.host)[:64] if (request.client and request.client.host) else ""
    peer_ip = _canon_ip(raw_peer) or raw_peer
    if _ON_VERCEL:
        v_fwd = _canon_ip((request.headers.get("x-vercel-forwarded-for") or "").split(",")[0])
        if v_fwd:
            return v_fwd
        real_ip = _canon_ip(request.headers.get("x-real-ip") or "")
        if real_ip:
            return real_ip
    elif peer_ip and peer_ip in _TRUSTED_PROXIES:
        # Duyệt chuỗi X-Forwarded-For từ phải sang trái (từ proxy tin cậy đi vào) để bỏ qua các mục giả mạo phía trái do client tự chèn
        xff_parts = [p.strip() for p in (request.headers.get("x-forwarded-for") or "").split(",") if p.strip()]
        for cand in reversed(xff_parts):
            cip = _canon_ip(cand)
            if cip and cip not in _TRUSTED_PROXIES:
                return cip
        real_ip = _canon_ip(request.headers.get("x-real-ip") or "")
        if real_ip:
            return real_ip
    return peer_ip or "unknown"


def _verify_key_with_guard(scope: str, provided: str, expected: str, detail_401: str, request: Optional[Request]):
    """So khớp khóa hằng thời gian kèm giới hạn tốc độ cục bộ O(1) trên từng instance (không gọi CSDL để bảo vệ pool Neon):
    khóa hợp lệ luôn được phép qua ngay cả khi dùng chung NAT/proxy; chỉ các yêu cầu sai khóa mới bị tính hạn ngạch
    nguyên tử (>= 30 lần sai/60s trên mỗi (scope, IP) -> HTTP 429)."""
    ok = bool(expected) and hmac.compare_digest((provided or "").encode("utf-8"), expected.encode("utf-8"))
    if ok:
        return

    key_id = (scope, _client_ip(request))
    with _AUTH_FAIL_LOCK:
        now_m = time.monotonic()
        cutoff = now_m - _AUTH_FAIL_WINDOW_S
        cur = _AUTH_FAIL_BUCKETS.get(key_id)
        if cur is not None:
            while cur and cur[0] <= cutoff:
                cur.popleft()
            if len(cur) >= _AUTH_FAIL_LIMIT:
                raise HTTPException(
                    status_code=429,
                    detail="Quá nhiều lần xác thực sai, vui lòng đợi 60 giây",
                    headers={"X-Auth-Throttle": "1"},
                )
            cur.append(now_m)
            _AUTH_FAIL_BUCKETS.move_to_end(key_id)
            raise HTTPException(status_code=401, detail=detail_401)

        # OrderedDict giữ thứ tự tăng dần theo mốc lỗi mới nhất cur[-1]: chỉ cần thu hồi từ đầu hàng đợi trong O(1) mỗi mục hết hạn
        while len(_AUTH_FAIL_BUCKETS) >= _AUTH_FAIL_MAX_BUCKETS:
            oldest_key, oldest_dq = next(iter(_AUTH_FAIL_BUCKETS.items()))
            if not oldest_dq or oldest_dq[-1] <= cutoff:
                _AUTH_FAIL_BUCKETS.popitem(last=False)
            else:
                break

        if len(_AUTH_FAIL_BUCKETS) < _AUTH_FAIL_MAX_BUCKETS:
            _AUTH_FAIL_BUCKETS[key_id] = deque([now_m])
            raise HTTPException(status_code=401, detail=detail_401)

        # Tất cả 2.048 bucket đang còn hạn: kiểm tra & cập nhật hạn ngạch tràn trong O(1), không quét bảng
        while _AUTH_OVERFLOW_FAILS and _AUTH_OVERFLOW_FAILS[0] <= cutoff:
            _AUTH_OVERFLOW_FAILS.popleft()
        if len(_AUTH_OVERFLOW_FAILS) >= _AUTH_FAIL_LIMIT:
            raise HTTPException(
                status_code=429,
                detail="Quá nhiều lần xác thực sai, vui lòng đợi 60 giây",
                headers={"X-Auth-Throttle": "1"},
            )
        _AUTH_OVERFLOW_FAILS.append(now_m)
        raise HTTPException(status_code=401, detail=detail_401)


def require_admin(request: Request, x_admin_key: str = Header(default="")):
    _verify_key_with_guard("admin", x_admin_key, ADMIN_KEY, "Sai hoặc thiếu ADMIN KEY", request)


def require_device(request: Request, x_api_key: str = Header(default="")):
    _verify_key_with_guard("device", x_api_key, DEVICE_KEY, "Sai hoặc thiếu DEVICE API KEY", request)


class _TimedConnection(PgConnection):
    def __init__(self, dsn):
        super().__init__(dsn)
        self.created_at = time.monotonic()


def _get_pool():
    global _POOL, _POOL_CREATED_AT
    if _POOL is None:
        with _POOL_LOCK:
            if _POOL is None:
                pool = pg_pool.ThreadedConnectionPool(
                    DB_POOL_MIN,
                    DB_POOL_MAX,
                    DATABASE_URL,
                    connection_factory=_TimedConnection,
                    cursor_factory=RealDictCursor,
                    connect_timeout=5,
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=3,
                )
                _POOL_CREATED_AT = time.monotonic()
                _POOL = pool
    return _POOL


@contextmanager
def db():
    if not _POOL_SEM.acquire(timeout=DB_POOL_WAIT_S):
        raise HTTPException(status_code=503, detail="Hệ thống đang bận, vui lòng thử lại")
    pool = None
    conn = None
    try:
        pool = _get_pool()
        for _ in range(DB_POOL_MAX + 1):
            conn = pool.getconn()
            now = time.monotonic()
            conn_id = id(conn)
            with _POOL_LOCK:
                last_used = _CONN_LAST_USED.get(conn_id, _POOL_CREATED_AT)
                last_used = max(last_used, conn.created_at)
                if not conn.closed and now - last_used <= DB_IDLE_RECYCLE_S:
                    _CONN_LAST_USED[conn_id] = now
                    break
                _CONN_LAST_USED.pop(conn_id, None)
            pool.putconn(conn, close=True)
        else:
            raise OperationalError("No usable database connection in the pool")
        broken = False
        try:
            yield conn
        except (OperationalError, InterfaceError):
            broken = True
            raise
        finally:
            if conn is not None:
                if broken or conn.closed:
                    with _POOL_LOCK:
                        _CONN_LAST_USED.pop(id(conn), None)
                    pool.putconn(conn, close=True)
                else:
                    try:
                        conn.rollback()
                    except Exception:
                        with _POOL_LOCK:
                            _CONN_LAST_USED.pop(id(conn), None)
                        pool.putconn(conn, close=True)
                    else:
                        with _POOL_LOCK:
                            _CONN_LAST_USED[id(conn)] = time.monotonic()
                        pool.putconn(conn)
                        if conn.closed:
                            with _POOL_LOCK:
                                _CONN_LAST_USED.pop(id(conn), None)
    finally:
        _POOL_SEM.release()


def _call_read(fn):
    """Chạy tác vụ chỉ đọc; tự thử lại 1 lần với kết nối mới nếu pool gặp kết nối đứt."""
    for attempt in range(2):
        try:
            with db() as conn:
                return fn(conn)
        except (OperationalError, InterfaceError):
            if attempt == 1:
                raise


# Trang web: Vercel thường tự phục vụ public/index.html; route này là dự phòng
_BASE = os.path.dirname(os.path.abspath(__file__))

_INDEX_CANDIDATES = (
    os.path.join(_BASE, "public", "index.html"),
    os.path.join(_BASE, "index.html"),
    os.path.join(_BASE, "..", "frontend", "index.html"),   # cấu trúc repo hiện tại
)


@app.get("/", include_in_schema=False)
def serve_home():
    for p in _INDEX_CANDIDATES:
        if os.path.exists(p):
            return FileResponse(os.path.normpath(p))
    return PlainTextResponse("Không tìm thấy index.html (public/, backend/ hoặc ../frontend/)", status_code=404)


@app.get("/api/health", include_in_schema=False)
def health():
    return {
        "ok": True,
        "version": "2.0.0",
        "face_threshold": FACE_THRESHOLD,
    }


@app.get("/api/ping-db", include_in_schema=False, dependencies=[Depends(require_device)])
def ping_db():
    """Trạm gọi định kỳ (mỗi ~60 s khi còn hoạt động) để Neon không tự ngủ và pool không bị làm mới:
    lượt quẹt đầu tiên sau lúc vắng xe không phải chờ ~0,75 s đánh thức DB. Cần DEVICE_API_KEY."""
    def _run(conn):
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok;")
            return {"ok": cur.fetchone()["ok"] == 1}

    return _call_read(_run)


# Vector khuôn mặt: kiểm tra & chuyển sang dạng text "[...]" cho pgvector (float32)
def _is_valid_float32(x) -> bool:
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return False
    try:
        val = float(x)
    except OverflowError:
        return False
    return math.isfinite(val) and abs(val) <= _FLOAT32_MAX


def _is_valid_face_vector(v: Optional[List[float]]) -> bool:
    if not (v and len(v) == FACE_DIM and all(_is_valid_float32(x) for x in v)):
        return False
    norm_sq = sum(float(x) * float(x) for x in v)
    return math.isfinite(norm_sq) and 1e-12 < norm_sq < 1e30


def validate_face_vectors(faces: List[List[float]]):
    if len(faces) > MAX_FACES:
        raise HTTPException(status_code=400, detail=f"Chỉ được gửi tối đa {MAX_FACES} vector khuôn mặt!")
    for v in faces:
        if not _is_valid_face_vector(v):
            raise HTTPException(status_code=400, detail=f"Mỗi vector khuôn mặt phải có đúng {FACE_DIM} số hợp lệ!")


def to_pgvector(v: List[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in v) + "]"


# Models
class ResidentRegisterRequest(BaseModel):
    full_name: str
    apartment: str
    phone: Optional[str] = None
    uid_rfid: str
    plate_number: str
    vehicle_type: str = "xe máy"
    face_embeddings: Optional[List[List[float]]] = None  # tối đa 5 vector, mỗi vector 512 số


class ResidentUpdateRequest(BaseModel):
    full_name: str
    apartment: str
    phone: Optional[str] = None
    uid_rfid: str
    plate_number: str
    vehicle_type: str = "xe máy"


class GateEventRequest(BaseModel):
    event_id: str
    gate_id: int
    uid_rfid: str
    direction: str  # 'IN' hoặc 'OUT'
    plate_read: Optional[str] = None
    plate_clahe_only: bool = False          # True khi biển số chỉ đọc được nhờ nhánh thử lại LAB-CLAHE (lượt thô không hợp lệ)
    face_embedding: Optional[List[float]] = None
    lane_mode: Optional[str] = None         # 'auto' | 'fixed' (mặc định None -> tương thích ngược 'auto')
    occurred_at: Optional[float] = None     # epoch giây lúc quẹt thẻ tại biên (dùng khi gửi bù offline)
    offline_replay: bool = False            # True khi gửi bù từ offline_queue.db
    local_result: Optional[str] = None      # 'ALLOWED' | 'DENIED' đã quyết định cục bộ khi mất mạng


class FaceUpdateRequest(BaseModel):
    face_embeddings: List[List[float]]   # 1..5 vector, mỗi vector 512 số
    replace: bool = True                 # True: xóa vector cũ rồi lưu mới; False: thêm vào (tổng <= 5)


class CardStatusUpdateRequest(BaseModel):
    status: str                          # 'active' | 'locked' | 'lost'


class VehicleInsideUpdateRequest(BaseModel):
    is_inside: bool


class StageMetricsModel(BaseModel):
    chup_ms: Optional[float] = None
    bien_ms: Optional[float] = None
    ky_tu_ms: Optional[float] = None
    mat_ms: Optional[float] = None
    mang_ms: Optional[float] = None
    spec_hit_rate: Optional[float] = None


class EdgeAuditAlertModel(BaseModel):
    event_id: str
    note: str


class EdgeHeartbeatRequest(BaseModel):
    gate_id: int = 1
    online_mode: str = "ONLINE"          # 'ONLINE' | 'DEGRADED' | 'OFFLINE' | 'IDLE'
    camera_bien_ok: Optional[bool] = True
    camera_mat_ok: Optional[bool] = None
    rfid_ok: Optional[bool] = True
    barrier_ok: Optional[bool] = None
    queue_depth: int = 0
    masked_faults: int = 0
    failures: int = 0
    mttf_s: Optional[float] = None
    mttr_s: Optional[float] = None
    availability_pct: Optional[float] = None
    service_availability_pct: Optional[float] = None
    cpu_temp_c: Optional[float] = None
    cpu_freq_mhz: Optional[float] = None
    stage_ms: Optional[StageMetricsModel] = None
    audit_alerts: Optional[List[EdgeAuditAlertModel]] = None


def _read_edge_telemetry_rows(cur) -> list:
    cur.execute("SELECT to_regclass('public.edge_telemetry') IS NOT NULL AS has_tel;")
    chk = cur.fetchone()
    if not chk or not chk["has_tel"]:
        return []
    cur.execute("""
        SELECT gate_id, updated_at, online_mode, queue_depth, masked_faults, failures,
               mttf_s, mttr_s, availability_pct, service_availability_pct, detail_json
        FROM edge_telemetry
        ORDER BY gate_id ASC;
    """)
    now_ts = time.time()
    out = []
    for r in cur.fetchall():
        detail = {}
        if r.get("detail_json"):
            try:
                detail = json.loads(r["detail_json"])
            except Exception:
                detail = {}
        age_s = max(0.0, now_ts - float(r["updated_at"] or 0.0))
        stale_limit_s = 86400.0 if r["online_mode"] == "IDLE" else 120.0
        effective_mode = "STALE" if age_s > stale_limit_s else r["online_mode"]
        out.append({
            "gate_id": r["gate_id"],
            "updated_at": r["updated_at"],
            "age_s": round(age_s, 1),
            "online_mode": r["online_mode"],
            "effective_mode": effective_mode,
            "queue_depth": r["queue_depth"],
            "masked_faults": r["masked_faults"],
            "failures": r["failures"],
            "mttf_s": r["mttf_s"],
            "mttr_s": r["mttr_s"],
            "availability_pct": r["availability_pct"],
            "service_availability_pct": r["service_availability_pct"],
            "camera_bien_ok": detail.get("camera_bien_ok"),
            "camera_mat_ok": detail.get("camera_mat_ok"),
            "rfid_ok": detail.get("rfid_ok"),
            "barrier_ok": detail.get("barrier_ok"),
            "cpu_temp_c": detail.get("cpu_temp_c"),
            "cpu_freq_mhz": detail.get("cpu_freq_mhz"),
            "stage_ms": detail.get("stage_ms") or {},
            "audit_alerts": detail.get("audit_alerts") or [],
        })
    return out


@app.get("/api/dashboard/stats", dependencies=[Depends(require_admin)])
def get_dashboard_stats():
    def _run(conn):
        with conn.cursor() as cur:
            cur.execute(_TZ_SQL + """
                SELECT
                    (SELECT COUNT(*) FROM users WHERE role = 'resident') AS total_residents,
                    (SELECT COUNT(*) FROM cards WHERE status = 'active') AS active_cards,
                    (SELECT COUNT(*) FROM cards WHERE status <> 'active') AS locked_cards,
                    (SELECT COUNT(*) FROM vehicles WHERE is_inside = TRUE) AS vehicles_inside,
                    (SELECT COUNT(*) FROM parking_logs WHERE DATE(event_time) = CURRENT_DATE) AS today_events;
            """)
            counts = cur.fetchone()
            cur.execute("SELECT * FROM parking_logs ORDER BY event_time DESC LIMIT 10;")
            recent_logs = cur.fetchall()
            edge_gates = _read_edge_telemetry_rows(cur)
            return {
                "total_residents": counts["total_residents"],
                "active_cards": counts["active_cards"],
                "locked_cards": counts["locked_cards"],
                "vehicles_inside": counts["vehicles_inside"],
                "today_events": counts["today_events"],
                "recent_logs": recent_logs,
                "edge_gates": edge_gates,
            }

    return _call_read(_run)


# Residents list (chỉ lấy danh sách cư dân đăng ký gửi xe)
@app.get("/api/residents", dependencies=[Depends(require_admin)])
def get_residents():
    def _run(conn):
        with conn.cursor() as cur:
            cur.execute(_TZ_SQL + """
                SELECT u.user_id, u.full_name, u.apartment, u.phone, u.username, u.role, u.created_at,
                       c.card_id, c.uid_rfid, c.status AS card_status,
                       v.vehicle_id, v.plate_number, v.vehicle_type, v.is_inside,
                       (SELECT COUNT(*) FROM face_embeddings f WHERE f.user_id = u.user_id) AS face_count
                FROM users u
                LEFT JOIN cards c ON u.user_id = c.user_id
                LEFT JOIN vehicles v ON u.user_id = v.user_id
                WHERE u.role = 'resident'
                ORDER BY u.user_id DESC;
            """)
            return cur.fetchall()

    return _call_read(_run)


# API nhận mã thẻ từ đầu đọc (lưu DB vì serverless không giữ biến toàn cục)
@app.post("/api/scan-card", dependencies=[Depends(require_device)])
def receive_scanned_card(payload: dict):
    raw_uid = payload.get("uid")
    if raw_uid is not None and not isinstance(raw_uid, str):
        raise HTTPException(status_code=400, detail="UID phải là chuỗi")
    uid = (raw_uid or "").strip().upper()
    if not uid:
        return {"status": "error", "message": "UID trống"}
    if len(uid) > 50:
        raise HTTPException(status_code=400, detail="Mã UID quá dài (tối đa 50 ký tự)!")
    ts = time.time()
    for attempt in range(2):
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(_TZ_SQL + """
                        INSERT INTO scan_buffer (id, uid, ts) VALUES (1, %s, %s)
                        ON CONFLICT (id) DO UPDATE SET uid = EXCLUDED.uid, ts = EXCLUDED.ts
                        WHERE scan_buffer.ts <= EXCLUDED.ts;
                    """, (uid, ts))
                    conn.commit()
                    return {"status": "success", "uid": uid}
        except (OperationalError, InterfaceError) as e:
            if attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))


# API cho Website lấy mã thẻ vừa quẹt
@app.get("/api/latest-scanned-card", dependencies=[Depends(require_admin)])
def get_latest_scanned_card():
    def _run(conn):
        with conn.cursor() as cur:
            cur.execute(_TZ_SQL + " SELECT uid, ts FROM scan_buffer WHERE id = 1;")
            row = cur.fetchone()
            if not row or (time.time() - float(row["ts"] or 0.0)) > SCAN_BUFFER_TTL_S:
                return {"uid": "", "timestamp": 0}
            return {"uid": row["uid"], "timestamp": row["ts"]}

    return _call_read(_run)


def _validate_resident_fields(full_name: str, apartment: str, phone: Optional[str],
                              uid_rfid: str, plate: str, vehicle_type: str):
    if not (full_name and apartment and uid_rfid and plate and vehicle_type):
        raise HTTPException(status_code=400, detail="Họ tên, căn hộ, mã thẻ, biển số và loại xe không được để trống!")
    if len(full_name) > 100 or len(apartment) > 50 or (phone and len(phone) > 20) or len(uid_rfid) > 50 or len(plate) > 20:
        raise HTTPException(status_code=400, detail="Thông tin vượt quá độ dài tối đa cho phép!")
    if len(_normalize_plate(plate)) < 4:
        raise HTTPException(status_code=400, detail="Biển số xe không hợp lệ!")
    if vehicle_type not in VEHICLE_TYPES:
        raise HTTPException(status_code=400, detail="Loại xe không hợp lệ!")


# ĐĂNG KÝ GIỮ XE MỚI (Cư dân + Cấp thẻ RFID + Đăng ký biển số xe 1 bước)
@app.post("/api/register-parking", dependencies=[Depends(require_admin)])
def register_parking(data: ResidentRegisterRequest):
    # Vector khuôn mặt do tool host trên máy quản lý tính sẵn (không gửi ảnh lên server)
    faces = data.face_embeddings or []
    validate_face_vectors(faces)

    full_name = data.full_name.strip()
    apartment = data.apartment.strip()
    phone = (data.phone or "").strip() or None
    uid_rfid = data.uid_rfid.strip().upper()
    plate = data.plate_number.strip().upper()
    vehicle_type = data.vehicle_type.strip()
    _validate_resident_fields(full_name, apartment, phone, uid_rfid, plate, vehicle_type)

    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    # 1. Kiểm tra xem thẻ RFID đã tồn tại chưa (không phân biệt hoa/thường để tương thích dữ liệu cũ)
                    cur.execute(_TZ_SQL + " SELECT card_id FROM cards WHERE UPPER(TRIM(uid_rfid)) = %s;", (uid_rfid,))
                    if cur.fetchone():
                        raise HTTPException(status_code=400, detail="Mã thẻ RFID này đã được sử dụng!")

                    # 2. Kiểm tra xem biển số xe (chuẩn hóa chữ-số) đã tồn tại chưa
                    plate_norm = _normalize_plate(plate)
                    cur.execute(
                        "SELECT vehicle_id FROM vehicles WHERE REGEXP_REPLACE(UPPER(plate_number), '[^A-Z0-9]', '', 'g') = %s;",
                        (plate_norm,),
                    )
                    if cur.fetchone():
                        raise HTTPException(status_code=400, detail="Biển số xe này đã được đăng ký trước đó!")

                    wrote = True
                    # 3. Tạo thông tin Cư dân
                    cur.execute("""
                        INSERT INTO users (full_name, apartment, phone, role)
                        VALUES (%s, %s, %s, 'resident') RETURNING user_id;
                    """, (full_name, apartment, phone))
                    user_id = cur.fetchone()["user_id"]

                    # 4. Cấp Thẻ RFID
                    cur.execute("""
                        INSERT INTO cards (user_id, uid_rfid, status)
                        VALUES (%s, %s, 'active') RETURNING card_id;
                    """, (user_id, uid_rfid))
                    card_id = cur.fetchone()["card_id"]

                    # 5. Đăng ký Phương tiện gắn với thẻ
                    cur.execute("""
                        INSERT INTO vehicles (user_id, card_id, plate_number, vehicle_type, is_inside)
                        VALUES (%s, %s, %s, %s, FALSE) RETURNING vehicle_id;
                    """, (user_id, card_id, plate, vehicle_type))
                    vehicle_id = cur.fetchone()["vehicle_id"]

                    # 6. Lưu vector khuôn mặt (nếu có) vào face_embeddings
                    for v in faces:
                        cur.execute("INSERT INTO face_embeddings (user_id, embedding) VALUES (%s, %s::vector);",
                                    (user_id, to_pgvector(v)))

                    conn.commit()
                    return {
                        "status": "success",
                        "message": "Đăng ký giữ xe thành công!",
                        "face_vectors_saved": len(faces),
                        "user_id": user_id,
                        "card_id": card_id,
                        "vehicle_id": vehicle_id,
                    }
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except UniqueViolation as e:
            raise HTTPException(status_code=400, detail="Mã thẻ RFID hoặc biển số xe đã tồn tại!") from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


# SỬA THÔNG TIN CƯ DÂN (họ tên, căn hộ, SĐT, mã thẻ RFID, biển số, loại xe)
@app.put("/api/residents/{user_id}", dependencies=[Depends(require_admin)])
def update_resident(user_id: int, data: ResidentUpdateRequest):
    full_name = data.full_name.strip()
    apartment = data.apartment.strip()
    phone = (data.phone or "").strip() or None
    uid_rfid = data.uid_rfid.strip().upper()
    plate = data.plate_number.strip().upper()
    vehicle_type = data.vehicle_type.strip()
    _validate_resident_fields(full_name, apartment, phone, uid_rfid, plate, vehicle_type)

    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(_TZ_SQL + " SELECT user_id FROM users WHERE user_id = %s AND role = 'resident';", (user_id,))
                    if not cur.fetchone():
                        raise HTTPException(status_code=404, detail="Không tìm thấy cư dân!")

                    # Trùng với cư dân KHÁC thì từ chối (chuẩn hóa không phân biệt hoa/thường & dấu câu)
                    plate_norm = _normalize_plate(plate)
                    cur.execute("SELECT card_id FROM cards WHERE UPPER(TRIM(uid_rfid)) = %s AND user_id <> %s;", (uid_rfid, user_id))
                    if cur.fetchone():
                        raise HTTPException(status_code=400, detail="Mã thẻ RFID này đang được cư dân khác sử dụng!")
                    cur.execute(
                        "SELECT vehicle_id FROM vehicles WHERE REGEXP_REPLACE(UPPER(plate_number), '[^A-Z0-9]', '', 'g') = %s AND user_id <> %s;",
                        (plate_norm, user_id),
                    )
                    if cur.fetchone():
                        raise HTTPException(status_code=400, detail="Biển số xe này đã được cư dân khác đăng ký!")

                    wrote = True
                    cur.execute("UPDATE users SET full_name = %s, apartment = %s, phone = %s WHERE user_id = %s;",
                                (full_name, apartment, phone, user_id))
                    cur.execute("UPDATE cards SET uid_rfid = %s WHERE user_id = %s RETURNING card_id;", (uid_rfid, user_id))
                    card_row = cur.fetchone()
                    if card_row:
                        card_id = card_row["card_id"]
                    else:
                        cur.execute("INSERT INTO cards (user_id, uid_rfid, status) VALUES (%s, %s, 'active') RETURNING card_id;",
                                    (user_id, uid_rfid))
                        card_id = cur.fetchone()["card_id"]
                    cur.execute(
                        "UPDATE vehicles SET plate_number = %s, vehicle_type = %s, card_id = COALESCE(card_id, %s) "
                        "WHERE user_id = %s RETURNING vehicle_id;",
                        (plate, vehicle_type, card_id, user_id),
                    )
                    if not cur.fetchone():
                        cur.execute(
                            "INSERT INTO vehicles (user_id, card_id, plate_number, vehicle_type, is_inside) "
                            "VALUES (%s, %s, %s, %s, FALSE);",
                            (user_id, card_id, plate, vehicle_type),
                        )
                    conn.commit()
                    return {"status": "success", "message": "Đã cập nhật thông tin cư dân!"}
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except UniqueViolation as e:
            raise HTTPException(status_code=400, detail="Mã thẻ RFID hoặc biển số xe đã tồn tại!") from e
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


# HỦY ĐĂNG KÝ GIỮ XE (Xóa cư dân, thu hồi thẻ RFID & phương tiện)
@app.delete("/api/residents/{user_id}", dependencies=[Depends(require_admin)])
def delete_resident(user_id: int, force: bool = False):
    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(_TZ_SQL + " SELECT user_id, full_name FROM users WHERE user_id = %s AND role = 'resident' FOR UPDATE;", (user_id,))
                    resident = cur.fetchone()
                    if not resident:
                        raise HTTPException(status_code=404, detail="Không tìm thấy cư dân này!")

                    cur.execute("SELECT pg_advisory_xact_lock(hashtext(UPPER(TRIM(uid_rfid)))) FROM cards WHERE user_id = %s;", (user_id,))
                    cur.fetchall()

                    if not force:
                        cur.execute("SELECT plate_number FROM vehicles WHERE user_id = %s AND is_inside = TRUE LIMIT 1;", (user_id,))
                        inside_veh = cur.fetchone()
                        if inside_veh:
                            raise HTTPException(
                                status_code=409,
                                detail=f"Xe {inside_veh['plate_number']} đang được ghi nhận ở trong bãi! "
                                       "Hãy cho xe ra, đổi trạng thái sang 'Bên ngoài' hoặc dùng 'Khóa thẻ' thay vì xóa cư dân.",
                            )

                    wrote = True
                    # Thu hồi và xóa (do đã cấu hình ON DELETE CASCADE nên thẻ, xe, vector sẽ tự động xóa sạch)
                    cur.execute("DELETE FROM users WHERE user_id = %s AND role = 'resident';", (user_id,))
                    conn.commit()
                    return {"status": "success", "message": f"Đã hủy đăng ký giữ xe và thu hồi thẻ của cư dân {resident['full_name']} thành công!"}
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


# FACEID CHO CƯ DÂN ĐÃ ĐĂNG KÝ (vector do tool registration-tool tính sẵn trên máy quản lý)
@app.get("/api/residents/{user_id}/face", dependencies=[Depends(require_admin)])
def get_resident_face(user_id: int):
    def _run(conn):
        with conn.cursor() as cur:
            cur.execute(_TZ_SQL + " SELECT user_id, full_name FROM users WHERE user_id = %s AND role = 'resident';", (user_id,))
            resident = cur.fetchone()
            if not resident:
                raise HTTPException(status_code=404, detail="Không tìm thấy cư dân!")
            cur.execute("SELECT face_id, created_at FROM face_embeddings WHERE user_id = %s ORDER BY face_id;", (user_id,))
            rows = cur.fetchall()
            return {"user_id": user_id, "full_name": resident["full_name"], "face_count": len(rows), "faces": rows}

    return _call_read(_run)


@app.post("/api/residents/{user_id}/face", dependencies=[Depends(require_admin)])
def update_resident_face(user_id: int, data: FaceUpdateRequest):
    faces = data.face_embeddings
    if not faces:
        raise HTTPException(status_code=400, detail="Cần ít nhất 1 vector khuôn mặt!")
    validate_face_vectors(faces)

    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(_TZ_SQL + " SELECT user_id FROM users WHERE user_id = %s AND role = 'resident' FOR UPDATE;", (user_id,))
                    if not cur.fetchone():
                        raise HTTPException(status_code=404, detail="Không tìm thấy cư dân!")

                    if data.replace:
                        wrote = True
                        cur.execute("DELETE FROM face_embeddings WHERE user_id = %s;", (user_id,))
                    else:
                        cur.execute("SELECT COUNT(*) AS n FROM face_embeddings WHERE user_id = %s;", (user_id,))
                        n = cur.fetchone()["n"]
                        if n + len(faces) > MAX_FACES:
                            raise HTTPException(status_code=400,
                                                detail=f"Cư dân đã có {n} vector, thêm {len(faces)} sẽ vượt quá {MAX_FACES}!")
                        wrote = True

                    for v in faces:
                        cur.execute("INSERT INTO face_embeddings (user_id, embedding) VALUES (%s, %s::vector);",
                                    (user_id, to_pgvector(v)))
                    cur.execute("SELECT COUNT(*) AS n FROM face_embeddings WHERE user_id = %s;", (user_id,))
                    total = cur.fetchone()["n"]
                    conn.commit()
                    return {"status": "success", "message": "Đã cập nhật FaceID cho cư dân!",
                            "face_vectors_saved": len(faces), "face_count": total}
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/residents/{user_id}/face", dependencies=[Depends(require_admin)])
def delete_resident_face(user_id: int):
    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(_TZ_SQL + " SELECT user_id FROM users WHERE user_id = %s AND role = 'resident' FOR UPDATE;", (user_id,))
                    if not cur.fetchone():
                        raise HTTPException(status_code=404, detail="Không tìm thấy cư dân!")
                    wrote = True
                    cur.execute("DELETE FROM face_embeddings WHERE user_id = %s;", (user_id,))
                    deleted = cur.rowcount
                    conn.commit()
                    return {"status": "success", "message": f"Đã xóa {deleted} vector khuôn mặt", "deleted": deleted}
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


# KHÓA / MỞ KHÓA THẺ RFID (không cần xóa cư dân, bảo toàn toàn bộ lịch sử ra vào)
@app.patch("/api/cards/{card_id}/status", dependencies=[Depends(require_admin)])
def update_card_status(card_id: int, data: CardStatusUpdateRequest):
    new_status = (data.status or "").strip().lower()
    if new_status not in CARD_STATUSES:
        raise HTTPException(status_code=400, detail=f"Trạng thái thẻ không hợp lệ (chấp nhận: {', '.join(CARD_STATUSES)})!")
    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        _TZ_SQL + " SELECT card_id, pg_advisory_xact_lock(hashtext(UPPER(TRIM(uid_rfid)))) "
                        "FROM cards WHERE card_id = %s FOR UPDATE;",
                        (card_id,),
                    )
                    if not cur.fetchone():
                        raise HTTPException(status_code=404, detail="Không tìm thấy thẻ RFID!")
                    wrote = True
                    cur.execute(
                        "UPDATE cards SET status = %s WHERE card_id = %s RETURNING card_id, uid_rfid, status;",
                        (new_status, card_id),
                    )
                    row = cur.fetchone()
                    conn.commit()
                    return {
                        "status": "success",
                        "card_id": row["card_id"],
                        "uid_rfid": row["uid_rfid"],
                        "card_status": row["status"],
                        "message": "Đã mở khóa thẻ!" if new_status == "active" else "Đã khóa thẻ RFID!",
                    }
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


# CẬP NHẬT TRẠNG THÁI XE ĐANG TRONG BÃI / BÊN NGOÀI (gỡ lỗi kẹt trạng thái anti-passback)
@app.patch("/api/vehicles/{vehicle_id}/inside-state", dependencies=[Depends(require_admin)])
def update_vehicle_inside_state(vehicle_id: int, data: VehicleInsideUpdateRequest):
    new_inside = bool(data.is_inside)
    adm_eid = f"ADM-VEH-{vehicle_id}-{int(time.time() * 1000)}"
    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    # Giữ đúng thứ tự khóa toàn cục như process_gate_event: advisory_lock(uid) TRƯỚC khi khóa dòng vehicles
                    cur.execute(
                        _TZ_SQL + """
                        SELECT v.vehicle_id, c.uid_rfid
                        FROM vehicles v
                        LEFT JOIN cards c ON v.card_id = c.card_id
                        WHERE v.vehicle_id = %s;
                        """,
                        (vehicle_id,),
                    )
                    veh_info = cur.fetchone()
                    if not veh_info:
                        raise HTTPException(status_code=404, detail="Không tìm thấy phương tiện!")
                    if veh_info.get("uid_rfid"):
                        cur.execute("SELECT pg_advisory_xact_lock(hashtext(UPPER(TRIM(%s))));", (veh_info["uid_rfid"],))

                    wrote = True
                    cur.execute(
                        "UPDATE vehicles SET is_inside = %s WHERE vehicle_id = %s "
                        "RETURNING vehicle_id, card_id, plate_number, is_inside;",
                        (new_inside, vehicle_id),
                    )
                    row = cur.fetchone()
                    if not row:
                        raise HTTPException(status_code=404, detail="Không tìm thấy phương tiện!")
                    # Ghi nhận mốc điều chỉnh của quản trị viên vào parking_logs để các lượt gửi bù offline cũ hơn
                    # không thể ghi đè ngược lại trạng thái vừa được quản trị viên sửa tay.
                    cur.execute(
                        """
                        INSERT INTO parking_logs (event_id, gate_id, card_id, vehicle_id, direction, plate_read,
                                                  result, reason, event_time)
                        VALUES (%s, NULL, %s, %s, %s, %s, 'ALLOWED',
                                'Quản trị viên điều chỉnh vị trí phương tiện trên Web Admin',
                                (CLOCK_TIMESTAMP() AT TIME ZONE 'Asia/Ho_Chi_Minh'))
                        ON CONFLICT (event_id) DO NOTHING;
                        """,
                        (adm_eid, row["card_id"], row["vehicle_id"], "IN" if new_inside else "OUT", row["plate_number"]),
                    )
                    conn.commit()
                    return {
                        "status": "success",
                        "vehicle_id": row["vehicle_id"],
                        "plate_number": row["plate_number"],
                        "is_inside": row["is_inside"],
                        "message": "Đã chuyển trạng thái xe sang: " + ("Đang trong bãi" if row["is_inside"] else "Bên ngoài"),
                    }
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


# ĐỒNG BỘ BỘ NHỚ ĐỆM TRẠM BIÊN (Edge Cache Sync: kiểm tra dấu vân tay siêu nhẹ trước khi đọc vector 512 chiều)
@app.get("/api/edge/cache-sync", dependencies=[Depends(require_device)])
def sync_edge_cache(
    response: Response,
    if_none_match: Optional[str] = Header(default=None),
    known_profile_hash: Optional[str] = None,
):
    def _run(conn):
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY; " + _TZ_SQL + """
                SELECT c.card_id,
                       UPPER(TRIM(c.uid_rfid)) AS uid_rfid,
                       c.status,
                       u.user_id,
                       u.full_name,
                       u.apartment,
                       v.vehicle_id,
                       v.plate_number,
                       COALESCE(v.is_inside, FALSE) AS is_inside,
                       COALESCE(fm.face_cnt, 0) AS face_cnt,
                       COALESCE(fm.face_max_id, 0) AS face_max_id,
                       COALESCE(fm.face_sig, 0) AS face_sig
                FROM cards c
                JOIN users u ON c.user_id = u.user_id
                LEFT JOIN LATERAL (
                    SELECT vehicle_id, plate_number, is_inside
                    FROM vehicles v2
                    WHERE v2.card_id = c.card_id
                    ORDER BY v2.vehicle_id ASC
                    LIMIT 1
                ) v ON TRUE
                LEFT JOIN LATERAL (
                    SELECT COUNT(*) AS face_cnt,
                           COALESCE(MAX(f.face_id), 0) AS face_max_id,
                           COALESCE(BIT_XOR(hashtext(f.face_id::text || ':' || f.xmin::text)), 0) AS face_sig
                    FROM face_embeddings f
                    WHERE f.user_id = u.user_id
                ) fm ON TRUE
                WHERE u.role = 'resident'
                ORDER BY c.card_id ASC;
            """)
            rows = cur.fetchall()

            cards_meta = []
            inside_uids = []
            user_ids = []
            profile_hasher = hashlib.sha256()
            profile_hasher.update(f"v2.1|ft={FACE_THRESHOLD:.2f}|".encode("utf-8"))

            for r in rows:
                uid = r["uid_rfid"] or ""
                if not uid:
                    continue
                plate_norm = _normalize_plate(r["plate_number"])
                profile_hasher.update(
                    f"{uid}|{r['status']}|{r['full_name']}|{r['apartment']}|{plate_norm}|"
                    f"{r['face_cnt']}:{r['face_max_id']}:{r['face_sig']}|".encode("utf-8")
                )
                if r["is_inside"]:
                    inside_uids.append(uid)
                cards_meta.append((uid, r, plate_norm))
                if r["face_cnt"] > 0:
                    user_ids.append(r["user_id"])

            profile_hash = profile_hasher.hexdigest()[:24]
            state_hasher = hashlib.sha256(f"{profile_hash}|inside={','.join(inside_uids)}".encode("utf-8"))
            etag = f'"{state_hasher.hexdigest()[:24]}"'

            inm = (if_none_match or "").strip()
            if inm and inm == etag:
                return None, etag

            if known_profile_hash and known_profile_hash.strip() == profile_hash:
                return {
                    "profiles_modified": False,
                    "profile_hash": profile_hash,
                    "face_threshold": FACE_THRESHOLD,
                    "inside_uids": inside_uids,
                    "cards": None,
                }, etag

            embs_by_user: dict[int, list[list[float]]] = {}
            if user_ids:
                cur.execute(
                    "SELECT user_id, embedding::text AS emb_txt "
                    "FROM face_embeddings WHERE user_id = ANY(%s) ORDER BY user_id ASC, face_id ASC;",
                    (list(set(user_ids)),),
                )
                for fr in cur.fetchall():
                    parsed = _parse_pgvector_text(fr["emb_txt"])
                    if parsed is not None:
                        embs_by_user.setdefault(fr["user_id"], []).append(parsed)

        serialized_cards = {}
        for uid, r, plate_norm in cards_meta:
            serialized_cards[uid] = {
                "card_id": r["card_id"],
                "status": r["status"],
                "full_name": r["full_name"],
                "apartment": r["apartment"],
                "plate_number": plate_norm,
                "embeddings": embs_by_user.get(r["user_id"], []),
            }

        return {
            "profiles_modified": True,
            "profile_hash": profile_hash,
            "face_threshold": FACE_THRESHOLD,
            "inside_uids": inside_uids,
            "cards": serialized_cards,
        }, etag

    payload, etag = _call_read(_run)
    if payload is None:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return payload


# TELEMETRY CHỊU LỖI & HẬU KIỂM TỪ TRẠM BIÊN (Lecture 4 Bước 6–7: Observe & Feedback)
@app.post("/api/edge/heartbeat", dependencies=[Depends(require_device)])
def receive_edge_heartbeat(hb: EdgeHeartbeatRequest):
    global _TELEMETRY_READY
    gate_id = max(1, min(99, int(hb.gate_id)))
    mode = (hb.online_mode or "ONLINE").strip().upper()
    if mode not in ONLINE_MODES:
        mode = "ONLINE"

    def _safe_float(x: Optional[float], lo: float = 0.0, hi: float = 1e9) -> Optional[float]:
        if x is None:
            return None
        try:
            v = float(x)
        except (TypeError, ValueError):
            return None
        return round(max(lo, min(hi, v)), 4) if math.isfinite(v) else None

    stage_clean = {}
    if hb.stage_ms is not None:
        raw_stage = hb.stage_ms.model_dump() if hasattr(hb.stage_ms, "model_dump") else hb.stage_ms.dict()
        for k, v in raw_stage.items():
            hi = 100.0 if k == "spec_hit_rate" else 60000.0
            sv = _safe_float(v, 0.0, hi)
            if sv is not None:
                stage_clean[k] = round(sv, 1)

    alerts_clean = []
    for al in (hb.audit_alerts or [])[:20]:
        eid = str(al.event_id or "").strip()[:64]
        note = str(al.note or "").strip()[:240]
        if eid or note:
            alerts_clean.append({"event_id": eid, "note": note})

    def _in_range_float(x: Optional[float], lo: float, hi: float) -> Optional[float]:
        if x is None:
            return None
        try:
            v = float(x)
        except (TypeError, ValueError):
            return None
        return v if (math.isfinite(v) and lo <= v <= hi) else None

    cpu_temp = _in_range_float(hb.cpu_temp_c, -20.0, 130.0)
    cpu_freq = _in_range_float(hb.cpu_freq_mhz, 100.0, 5000.0)
    detail = {
        "camera_bien_ok": hb.camera_bien_ok,
        "camera_mat_ok": hb.camera_mat_ok,
        "rfid_ok": hb.rfid_ok,
        "barrier_ok": hb.barrier_ok,
        "cpu_temp_c": round(cpu_temp, 1) if cpu_temp is not None else None,
        "cpu_freq_mhz": int(round(cpu_freq)) if cpu_freq is not None else None,
        "stage_ms": stage_clean,
        "audit_alerts": alerts_clean,
    }
    detail_str = json.dumps(detail, ensure_ascii=False)
    while len(detail_str) > 8192 and detail["audit_alerts"]:
        detail["audit_alerts"].pop()
        detail_str = json.dumps(detail, ensure_ascii=False)
    ts = time.time()

    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                need_ddl = not _TELEMETRY_READY
                with conn.cursor() as cur:
                    if need_ddl:
                        cur.execute("SELECT pg_advisory_xact_lock(20261206);")
                        cur.execute(_TELEMETRY_DDL)
                    wrote = True
                    cur.execute(_TZ_SQL + """
                        INSERT INTO edge_telemetry (
                            gate_id, updated_at, online_mode, queue_depth, masked_faults, failures,
                            mttf_s, mttr_s, availability_pct, service_availability_pct, detail_json
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (gate_id) DO UPDATE SET
                            updated_at = EXCLUDED.updated_at,
                            online_mode = EXCLUDED.online_mode,
                            queue_depth = EXCLUDED.queue_depth,
                            masked_faults = EXCLUDED.masked_faults,
                            failures = EXCLUDED.failures,
                            mttf_s = EXCLUDED.mttf_s,
                            mttr_s = EXCLUDED.mttr_s,
                            availability_pct = EXCLUDED.availability_pct,
                            service_availability_pct = EXCLUDED.service_availability_pct,
                            detail_json = EXCLUDED.detail_json;
                    """, (
                        gate_id,
                        ts,
                        mode,
                        max(0, int(hb.queue_depth)),
                        max(0, int(hb.masked_faults)),
                        max(0, int(hb.failures)),
                        _safe_float(hb.mttf_s),
                        _safe_float(hb.mttr_s),
                        _safe_float(hb.availability_pct, 0.0, 100.0),
                        _safe_float(hb.service_availability_pct, 0.0, 100.0),
                        detail_str,
                    ))
                    conn.commit()
                if need_ddl:
                    with _TELEMETRY_LOCK:
                        _TELEMETRY_READY = True
                return {"ok": True, "gate_id": gate_id, "ts": ts}
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/edge/telemetry", dependencies=[Depends(require_admin)])
def get_edge_telemetry():
    def _run(conn):
        with conn.cursor() as cur:
            return _read_edge_telemetry_rows(cur)

    return _call_read(_run)


# Gate Events (Core Logic cho Edge Controller / Barrier)
# RT1: chạy SAU câu lệnh pg_advisory_xact_lock riêng để luôn đọc snapshot READ COMMITTED mới nhất
_GATE_LOCK_SQL = _TZ_SQL + " SELECT pg_advisory_xact_lock(hashtext(%(uid)s));"

_GATE_READ_SQL = """
WITH matched AS (
    SELECT c.card_id, c.status, c.user_id,
           (c.uid_rfid = %(uid_raw)s) AS is_exact
    FROM cards c
    WHERE UPPER(TRIM(c.uid_rfid)) = %(uid)s
), chosen AS (
    SELECT card_id, status, user_id
    FROM matched
    WHERE is_exact OR (SELECT COUNT(*) FROM matched) = 1
    ORDER BY is_exact DESC
    LIMIT 1
)
SELECT ex.result AS existing_result,
       ex.reason AS existing_reason,
       (SELECT COUNT(*) FROM gates) AS total_gates,
       (SELECT status FROM gates WHERE gate_id = %(gate)s) AS gate_status,
       cr.card_id, cr.status, cr.user_id, cr.full_name, cr.apartment,
       cr.vehicle_id, cr.plate_number, COALESCE(cr.is_inside, FALSE) AS is_inside, fs.face_sim
FROM (SELECT 1) AS one
LEFT JOIN LATERAL (
    SELECT result, reason FROM parking_logs WHERE event_id = %(eid)s LIMIT 1
) AS ex ON TRUE
LEFT JOIN (
    SELECT ch.card_id, ch.status, ch.user_id, u.full_name, u.apartment,
           v.vehicle_id, v.plate_number, v.is_inside
    FROM chosen ch
    JOIN users u ON ch.user_id = u.user_id
    LEFT JOIN vehicles v ON ch.card_id = v.card_id
    ORDER BY v.vehicle_id ASC
    LIMIT 1
) AS cr ON TRUE
LEFT JOIN LATERAL (
    SELECT MAX(NULLIF(1 - (f.embedding <=> %(vec)s::vector), 'NaN'::float8)) AS face_sim
    FROM face_embeddings f
    WHERE %(vec)s::text IS NOT NULL AND f.user_id = cr.user_id
) AS fs ON TRUE;
"""

_AUDIT_NO_MOVE_TAG = "[Hậu kiểm: cục bộ đã từ chối, xe chưa qua cổng]"

# RT2: ghi log chống trùng lặp + kiểm tra thẻ còn active + cập nhật is_inside nguyên tử (bảo vệ thứ tự thời gian khi replay)
_GATE_WRITE_SQL = """
WITH card_ok AS (
    SELECT card_id FROM cards WHERE card_id = %(card)s AND status = 'active'
), ins AS (
    INSERT INTO parking_logs (event_id, gate_id, card_id, vehicle_id, direction, plate_read,
                              sim_bs, sim_km, face_used, result, reason, event_time)
    SELECT %(eid)s, %(gate)s, %(card)s, %(veh)s, %(dir)s, %(plate)s,
           %(sim_bs)s, %(sim_km)s, %(face_used)s,
           CASE WHEN %(allowed)s AND NOT EXISTS (SELECT 1 FROM card_ok) THEN 'DENIED' ELSE %(result)s END,
           CASE WHEN %(allowed)s AND NOT EXISTS (SELECT 1 FROM card_ok) THEN 'Thẻ vừa bị khóa trong lúc xử lý' ELSE %(reason)s END,
           COALESCE(to_timestamp(%(ev_ts)s)::timestamp, (CLOCK_TIMESTAMP() AT TIME ZONE 'Asia/Ho_Chi_Minh'))
    ON CONFLICT (event_id) DO NOTHING
    RETURNING log_id, result, reason, event_time
), upd AS (
    UPDATE vehicles SET is_inside = %(inside)s
    WHERE vehicle_id = %(veh)s
      AND %(update_inside)s
      AND EXISTS (SELECT 1 FROM card_ok)
      AND EXISTS (SELECT 1 FROM ins WHERE result = 'ALLOWED')
      AND (
          NOT %(is_replay)s
          OR NOT EXISTS (
              SELECT 1 FROM parking_logs pl
              WHERE pl.vehicle_id = %(veh)s
                AND pl.result = 'ALLOWED'
                AND COALESCE(pl.reason, '') NOT LIKE %(no_move_like)s
                AND pl.log_id <> (SELECT log_id FROM ins)
                AND pl.event_time > (SELECT event_time FROM ins)
          )
      )
    RETURNING is_inside
)
SELECT (SELECT log_id FROM ins) AS log_id,
       (SELECT result FROM ins) AS final_result,
       (SELECT reason FROM ins) AS final_reason,
       COALESCE((SELECT is_inside FROM upd), (SELECT is_inside FROM vehicles WHERE vehicle_id = %(veh)s), FALSE) AS now_inside;
"""

_GATE_EARLY_DENY_SQL = """
INSERT INTO parking_logs (event_id, gate_id, card_id, vehicle_id, direction, plate_read, result, reason, event_time)
VALUES (%(eid)s, %(gate)s, %(card)s, %(veh)s, %(dir)s, %(plate)s, 'DENIED', %(reason)s,
        COALESCE(to_timestamp(%(ev_ts)s)::timestamp, (CLOCK_TIMESTAMP() AT TIME ZONE 'Asia/Ho_Chi_Minh')))
ON CONFLICT (event_id) DO NOTHING
RETURNING log_id;
"""


def _fetch_existing_event_info(cur, event_id: str) -> dict:
    cur.execute("SELECT result, reason FROM parking_logs WHERE event_id = %s;", (event_id,))
    row = cur.fetchone()
    res = row["result"] if row else "DENIED"
    rsn = (row["reason"] if row and row.get("reason") else None) or "Sự kiện trùng lặp đã xử lý trước đó"
    return {"status": "ignored", "message": "Event already processed", "result": res, "reason": rsn}


def _evaluate_gate_decision(
    direction: str,
    reg_plate_raw: Optional[str],
    read_plate_raw: Optional[str],
    has_valid_vec: bool,
    face_sim_raw: Optional[float],
    face_threshold: float,
    is_inside: bool = False,
    has_vehicle: bool = True,
    strict_anti_passback: bool = False,
    clahe_only: bool = False,
) -> tuple[str, bool, str, float, float, bool]:
    """Bảng quyết định xác thực đa tầng (RFID + Biển số 3 trạng thái + Khuôn mặt dự phòng + Anti-Passback).
    Trả về: (result, open_barrier, reason, sim_bs, sim_km, face_used)."""
    reg_plate = _normalize_plate(reg_plate_raw)
    read_plate = _normalize_plate(read_plate_raw)
    sim_bs = _plate_similarity_pct(reg_plate, read_plate)

    if strict_anti_passback:
        if direction == "IN" and is_inside:
            return ("DENIED", False, "Chống quay vòng thẻ: xe đang được ghi nhận ở trong bãi", sim_bs, 0.0, False)
        if direction == "OUT" and has_vehicle and not is_inside:
            return ("DENIED", False, "Chống quay vòng thẻ: xe chưa có lượt vào hợp lệ", sim_bs, 0.0, False)

    plate_match = sim_bs >= 85.0 if (reg_plate and read_plate) else False
    if plate_match:
        return ("ALLOWED", True, "Biển số khớp hoàn toàn", sim_bs, 0.0, False)

    # P0-01: Ở chiều RA, nếu camera đọc RÕ TRỰC TIẾP trên khung thô (not clahe_only) một biển số Việt Nam hợp lệ
    # nhưng khác hẳn biển đăng ký (< 55%), đây là xe khác -> từ chối cứng, không cho FaceID ghi đè.
    # Nếu biển chỉ suy ra từ nhánh thử lại LAB-CLAHE khi khung thô không hợp lệ, vẫn xét tiếp FaceID để bảo toàn kịch bản che/nhòe biển.
    if (direction == "OUT" and not clahe_only and reg_plate and read_plate
            and _is_valid_vn_plate(read_plate) and sim_bs < PLATE_CONFLICT_PCT):
        return (
            "DENIED",
            False,
            f"Biển số xe ra ({read_plate}) khác xe đăng ký ({reg_plate}, {sim_bs}%)",
            sim_bs,
            0.0,
            False,
        )

    if has_valid_vec:
        if face_sim_raw is not None and math.isfinite(float(face_sim_raw)):
            sim_km = round(float(face_sim_raw) * 100.0, 2)
            if sim_km >= face_threshold:
                return ("ALLOWED", True, f"Fallback FaceID thành công ({sim_km}%)", sim_bs, sim_km, True)
            return ("DENIED", False, f"Biển số lệch ({sim_bs}%) & Khuôn mặt không khớp ({sim_km}%)", sim_bs, sim_km, True)
        return ("DENIED", False, f"Biển số lệch ({sim_bs}%) & Cư dân chưa đăng ký FaceID", sim_bs, 0.0, True)

    return ("DENIED", False, f"Biển số không khớp ({sim_bs}%) và không có dữ liệu FaceID", sim_bs, 0.0, False)


@app.post("/api/gate-events", dependencies=[Depends(require_device)])
def process_gate_event(event: GateEventRequest):
    direction = (event.direction or "").strip().upper()
    if direction not in ("IN", "OUT"):
        raise HTTPException(status_code=400, detail="Chiều xe không hợp lệ (phải là IN hoặc OUT)!")
    event_id = (event.event_id or "").strip()[:64]
    if not event_id:
        raise HTTPException(status_code=400, detail="Thiếu event_id!")
    uid_raw = event.uid_rfid or ""
    uid_rfid = uid_raw.strip().upper()
    plate_log = event.plate_read[:20] if event.plate_read else None

    lane_mode = (event.lane_mode or "").strip().lower()
    strict_apb = (not event.offline_replay) and (
        lane_mode == "fixed" or os.getenv("STRICT_ANTI_PASSBACK", "0").strip() == "1"
    )
    # Chỉ dùng occurred_at khi gửi bù offline_replay (lượt trực tuyến luôn lấy giờ chuẩn LOCALTIMESTAMP của Server
    # vì Raspberry Pi 4 không có pin RTC phần cứng, tránh lệch giờ khi NTP chưa đồng bộ kịp sau khi bật máy).
    now_epoch = time.time()
    ev_ts = None
    if event.offline_replay and event.occurred_at is not None:
        try:
            cand_ts = float(event.occurred_at)
            # Kẹp trần <= now_epoch để đồng hồ Pi chạy nhanh hơn Server không tạo bản ghi tương lai chặn lượt trực tuyến kế tiếp
            if math.isfinite(cand_ts) and 946684800.0 <= cand_ts <= now_epoch + 300.0:
                ev_ts = min(cand_ts, now_epoch)
        except (TypeError, ValueError):
            ev_ts = None

    has_valid_vec = _is_valid_face_vector(event.face_embedding)
    vec_text = to_pgvector(event.face_embedding) if has_valid_vec else None

    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    # Khóa advisory theo UID trước, rồi đọc ở câu lệnh kế tiếp để lấy snapshot sau khóa mới nhất
                    cur.execute(_GATE_LOCK_SQL, {"uid": uid_rfid})
                    cur.execute(
                        _GATE_READ_SQL,
                        {"eid": event_id, "gate": event.gate_id, "uid": uid_rfid, "uid_raw": uid_raw, "vec": vec_text},
                    )
                    row = cur.fetchone()

                    # 1. Chống gửi trùng lặp event_id (trả kèm cả reason đã lưu để trạm biên không gặp KeyError)
                    if row["existing_result"] is not None:
                        conn.commit()
                        return {
                            "status": "ignored",
                            "message": "Event already processed",
                            "result": row["existing_result"],
                            "reason": row["existing_reason"] or "Sự kiện trùng lặp đã xử lý trước đó",
                        }

                    gate_db_id = event.gate_id if row["gate_status"] is not None else None
                    if row["gate_status"] is None and not event.offline_replay:
                        wrote = True
                        cur.execute(_GATE_EARLY_DENY_SQL, {
                            "eid": event_id,
                            "gate": None,
                            "card": row["card_id"],
                            "veh": row["vehicle_id"],
                            "dir": direction,
                            "plate": plate_log,
                            "reason": f"Mã cổng #{event.gate_id} chưa được đăng ký trong hệ thống",
                            "ev_ts": ev_ts,
                        })
                        ins = cur.fetchone()
                        if not ins:
                            dup_info = _fetch_existing_event_info(cur, event_id)
                            conn.commit()
                            return dup_info
                        conn.commit()
                        return {"result": "DENIED", "open_barrier": False, "reason": "Cổng chưa đăng ký"}

                    if row["gate_status"] is not None and row["gate_status"] != "active" and not event.offline_replay:
                        wrote = True
                        cur.execute(_GATE_EARLY_DENY_SQL, {
                            "eid": event_id,
                            "gate": gate_db_id,
                            "card": row["card_id"],
                            "veh": row["vehicle_id"],
                            "dir": direction,
                            "plate": plate_log,
                            "reason": "Cổng đang tạm ngưng hoạt động hoặc bảo trì",
                            "ev_ts": ev_ts,
                        })
                        ins = cur.fetchone()
                        if not ins:
                            dup_info = _fetch_existing_event_info(cur, event_id)
                            conn.commit()
                            return dup_info
                        conn.commit()
                        return {"result": "DENIED", "open_barrier": False, "reason": "Cổng đang bảo trì"}

                    # 2. Kiểm tra thẻ chưa đăng ký / bị khóa
                    if row["card_id"] is None:
                        wrote = True
                        cur.execute(_GATE_EARLY_DENY_SQL, {
                            "eid": event_id,
                            "gate": gate_db_id,
                            "card": None,
                            "veh": None,
                            "dir": direction,
                            "plate": plate_log,
                            "reason": "Thẻ RFID chưa được đăng ký trong hệ thống",
                            "ev_ts": ev_ts,
                        })
                        ins = cur.fetchone()
                        if not ins:
                            dup_info = _fetch_existing_event_info(cur, event_id)
                            conn.commit()
                            return dup_info
                        conn.commit()
                        return {"result": "DENIED", "open_barrier": False, "reason": "Thẻ không hợp lệ"}

                    if row["status"] != "active":
                        wrote = True
                        cur.execute(_GATE_EARLY_DENY_SQL, {
                            "eid": event_id,
                            "gate": gate_db_id,
                            "card": row["card_id"],
                            "veh": row["vehicle_id"],
                            "dir": direction,
                            "plate": plate_log,
                            "reason": "Thẻ RFID đang bị khóa",
                            "ev_ts": ev_ts,
                        })
                        ins = cur.fetchone()
                        if not ins:
                            dup_info = _fetch_existing_event_info(cur, event_id)
                            conn.commit()
                            return dup_info
                        conn.commit()
                        return {"result": "DENIED", "open_barrier": False, "reason": "Thẻ đang bị khóa"}

                    # 3. Đánh giá quyết định (Biển số 3 trạng thái + Khuôn mặt dự phòng + Anti-Passback)
                    result, open_barrier, reason, sim_bs, sim_km, face_used = _evaluate_gate_decision(
                        direction=direction,
                        reg_plate_raw=row["plate_number"],
                        read_plate_raw=event.plate_read,
                        has_valid_vec=has_valid_vec,
                        face_sim_raw=row["face_sim"],
                        face_threshold=FACE_THRESHOLD,
                        is_inside=bool(row["is_inside"]),
                        has_vehicle=row["vehicle_id"] is not None,
                        strict_anti_passback=strict_apb,
                        clahe_only=bool(event.plate_clahe_only),
                    )

                    local_res = (event.local_result or "").strip().upper()
                    update_inside = (result == "ALLOWED") and (not event.offline_replay or local_res != "DENIED")
                    if event.offline_replay and local_res == "DENIED" and result == "ALLOWED":
                        reason = f"{reason} {_AUDIT_NO_MOVE_TAG}"[:250]

                    # RT2: Ghi Parking Logs + cập nhật is_inside nguyên tử
                    wrote = True
                    cur.execute(_GATE_WRITE_SQL, {
                        "eid": event_id,
                        "gate": gate_db_id,
                        "card": row["card_id"],
                        "veh": row["vehicle_id"],
                        "dir": direction,
                        "plate": plate_log,
                        "sim_bs": sim_bs,
                        "sim_km": sim_km,
                        "face_used": face_used,
                        "result": result,
                        "reason": reason,
                        "ev_ts": ev_ts,
                        "inside": direction == "IN",
                        "allowed": result == "ALLOWED",
                        "update_inside": update_inside,
                        "is_replay": bool(event.offline_replay),
                        "no_move_like": f"%{_AUDIT_NO_MOVE_TAG}%",
                    })
                    ins = cur.fetchone()
                    if not ins or ins["log_id"] is None:
                        dup_info = _fetch_existing_event_info(cur, event_id)
                        conn.commit()
                        return dup_info

                    final_res = ins["final_result"] or result
                    final_reason = ins["final_reason"] or reason
                    final_open = (final_res == "ALLOWED") and (not event.offline_replay)

                    # RT3: Commit
                    conn.commit()
                    return {
                        "result": final_res,
                        "open_barrier": final_open,
                        "reason": final_reason,
                        "user": row["full_name"],
                        "apartment": row["apartment"],
                        "plate_registered": row["plate_number"],
                        "sim_bs": sim_bs,
                        "sim_km": sim_km,
                        "face_used": face_used,
                        "is_inside": bool(ins["now_inside"]),
                    }
        except (OperationalError, InterfaceError) as e:
            if not wrote and attempt == 0:
                continue
            raise HTTPException(status_code=500, detail=str(e))
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


# Logs Tra cứu
@app.get("/api/logs", dependencies=[Depends(require_admin)])
def get_logs(limit: int = 50):
    limit = max(1, min(limit, 500))

    def _run(conn):
        with conn.cursor() as cur:
            cur.execute(_TZ_SQL + """
                SELECT l.*, u.full_name, u.apartment, c.uid_rfid, v.plate_number AS registered_plate, g.name AS gate_name
                FROM parking_logs l
                LEFT JOIN cards c ON l.card_id = c.card_id
                LEFT JOIN users u ON c.user_id = u.user_id
                LEFT JOIN vehicles v ON l.vehicle_id = v.vehicle_id
                LEFT JOIN gates g ON l.gate_id = g.gate_id
                ORDER BY l.event_time DESC LIMIT %s;
            """, (limit,))
            return cur.fetchall()

    return _call_read(_run)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=int(os.getenv("API_PORT", 8080)), reload=True)
