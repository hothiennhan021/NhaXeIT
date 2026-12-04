import os
import hmac
import time
import math
import difflib
import threading
from contextlib import contextmanager
from psycopg2 import pool as pg_pool, OperationalError, InterfaceError
from psycopg2.errors import UniqueViolation
from psycopg2.extensions import connection as PgConnection
from psycopg2.extras import RealDictCursor
from fastapi import FastAPI, HTTPException, Header, Depends, Request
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
VEHICLE_TYPES = ("xe máy", "ô tô", "xe đạp điện")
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

app = FastAPI(title="Smart Parking Management System", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_server_timing(request: Request, call_next):
    t0 = time.perf_counter()
    response = await call_next(request)
    dur_ms = (time.perf_counter() - t0) * 1000.0
    response.headers["Server-Timing"] = f"app;dur={dur_ms:.1f}"
    return response


def require_admin(x_admin_key: str = Header(default="")):
    if not ADMIN_KEY or not hmac.compare_digest(x_admin_key.encode("utf-8"), ADMIN_KEY.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Sai hoặc thiếu ADMIN KEY")


def require_device(x_api_key: str = Header(default="")):
    if not DEVICE_KEY or not hmac.compare_digest(x_api_key.encode("utf-8"), DEVICE_KEY.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Sai hoặc thiếu DEVICE API KEY")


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
        "has_db_url": bool(DATABASE_URL),
        "has_admin_key": bool(ADMIN_KEY),
        "has_device_key": bool(DEVICE_KEY),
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
    face_embedding: Optional[List[float]] = None


class FaceUpdateRequest(BaseModel):
    face_embeddings: List[List[float]]   # 1..5 vector, mỗi vector 512 số
    replace: bool = True                 # True: xóa vector cũ rồi lưu mới; False: thêm vào (tổng <= 5)


@app.get("/api/dashboard/stats", dependencies=[Depends(require_admin)])
def get_dashboard_stats():
    def _run(conn):
        with conn.cursor() as cur:
            cur.execute(_TZ_SQL + """
                SELECT
                    (SELECT COUNT(*) FROM users WHERE role = 'resident') AS total_residents,
                    (SELECT COUNT(*) FROM cards WHERE status = 'active') AS active_cards,
                    (SELECT COUNT(*) FROM vehicles WHERE is_inside = TRUE) AS vehicles_inside,
                    (SELECT COUNT(*) FROM parking_logs WHERE DATE(event_time) = CURRENT_DATE) AS today_events;
            """)
            counts = cur.fetchone()
            cur.execute("SELECT * FROM parking_logs ORDER BY event_time DESC LIMIT 10;")
            recent_logs = cur.fetchall()
            return {
                "total_residents": counts["total_residents"],
                "active_cards": counts["active_cards"],
                "vehicles_inside": counts["vehicles_inside"],
                "today_events": counts["today_events"],
                "recent_logs": recent_logs,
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
            return {"uid": row["uid"], "timestamp": row["ts"]} if row else {"uid": "", "timestamp": 0}

    return _call_read(_run)


def _validate_resident_fields(full_name: str, apartment: str, phone: Optional[str],
                              uid_rfid: str, plate: str, vehicle_type: str):
    if not (full_name and apartment and uid_rfid and plate and vehicle_type):
        raise HTTPException(status_code=400, detail="Họ tên, căn hộ, mã thẻ, biển số và loại xe không được để trống!")
    if len(full_name) > 100 or len(apartment) > 50 or (phone and len(phone) > 20) or len(uid_rfid) > 50 or len(plate) > 20:
        raise HTTPException(status_code=400, detail="Thông tin vượt quá độ dài tối đa cho phép!")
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

                    # 2. Kiểm tra xem biển số xe đã tồn tại chưa
                    cur.execute("SELECT vehicle_id FROM vehicles WHERE UPPER(plate_number) = UPPER(%s);", (plate,))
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

                    # Trùng với cư dân KHÁC thì từ chối (không phân biệt hoa/thường)
                    cur.execute("SELECT card_id FROM cards WHERE UPPER(TRIM(uid_rfid)) = %s AND user_id <> %s;", (uid_rfid, user_id))
                    if cur.fetchone():
                        raise HTTPException(status_code=400, detail="Mã thẻ RFID này đang được cư dân khác sử dụng!")
                    cur.execute("SELECT vehicle_id FROM vehicles WHERE UPPER(plate_number) = UPPER(%s) AND user_id <> %s;", (plate, user_id))
                    if cur.fetchone():
                        raise HTTPException(status_code=400, detail="Biển số xe này đã được cư dân khác đăng ký!")

                    wrote = True
                    cur.execute("UPDATE users SET full_name = %s, apartment = %s, phone = %s WHERE user_id = %s;",
                                (full_name, apartment, phone, user_id))
                    cur.execute("UPDATE cards SET uid_rfid = %s WHERE user_id = %s;", (uid_rfid, user_id))
                    cur.execute("UPDATE vehicles SET plate_number = %s, vehicle_type = %s WHERE user_id = %s;",
                                (plate, vehicle_type, user_id))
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
def delete_resident(user_id: int):
    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    cur.execute(_TZ_SQL + " SELECT user_id, full_name FROM users WHERE user_id = %s AND role = 'resident';", (user_id,))
                    resident = cur.fetchone()
                    if not resident:
                        raise HTTPException(status_code=404, detail="Không tìm thấy cư dân này!")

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


# Gate Events (Core Logic cho Edge Controller / Barrier)
# RT1: gộp SET LOCAL + kiểm tra trùng event_id + tra thẻ/xe + tính MAX(cosine) khuôn mặt
_GATE_READ_SQL = _TZ_SQL + """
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
SELECT (SELECT result FROM parking_logs WHERE event_id = %(eid)s) AS existing_result,
       cr.card_id, cr.status, cr.user_id, cr.full_name, cr.apartment,
       cr.vehicle_id, cr.plate_number, cr.is_inside, fs.face_sim
FROM (SELECT 1) AS one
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

# RT2: ghi log chống trùng lặp + cập nhật trạng thái xe trong 1 round-trip
_GATE_WRITE_SQL = """
WITH ins AS (
    INSERT INTO parking_logs (event_id, gate_id, card_id, vehicle_id, direction, plate_read,
                              sim_bs, sim_km, face_used, result, reason)
    VALUES (%(eid)s, %(gate)s, %(card)s, %(veh)s, %(dir)s, %(plate)s,
            %(sim_bs)s, %(sim_km)s, %(face_used)s, %(result)s, %(reason)s)
    ON CONFLICT (event_id) DO NOTHING
    RETURNING log_id
), upd AS (
    UPDATE vehicles SET is_inside = %(inside)s
    WHERE vehicle_id = %(veh)s AND %(allowed)s AND EXISTS (SELECT 1 FROM ins)
    RETURNING vehicle_id
)
SELECT (SELECT log_id FROM ins) AS log_id;
"""

_GATE_EARLY_DENY_SQL = """
INSERT INTO parking_logs (event_id, gate_id, card_id, vehicle_id, direction, plate_read, result, reason)
VALUES (%(eid)s, %(gate)s, %(card)s, %(veh)s, %(dir)s, %(plate)s, 'DENIED', %(reason)s)
ON CONFLICT (event_id) DO NOTHING
RETURNING log_id;
"""


def _fetch_existing_event_result(cur, event_id: str) -> str:
    cur.execute("SELECT result FROM parking_logs WHERE event_id = %s;", (event_id,))
    row = cur.fetchone()
    return row["result"] if row else "DENIED"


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

    has_valid_vec = _is_valid_face_vector(event.face_embedding)
    vec_text = to_pgvector(event.face_embedding) if has_valid_vec else None

    for attempt in range(2):
        wrote = False
        try:
            with db() as conn:
                with conn.cursor() as cur:
                    # RT1 (chỉ đọc, an toàn để retry 1 lần nếu mất kết nối nhàn rỗi)
                    cur.execute(_GATE_READ_SQL, {"eid": event_id, "uid": uid_rfid, "uid_raw": uid_raw, "vec": vec_text})
                    row = cur.fetchone()

                    # 1. Chống gửi trùng lặp event_id
                    if row["existing_result"] is not None:
                        return {
                            "status": "ignored",
                            "message": "Event already processed",
                            "result": row["existing_result"],
                        }

                    # 2. Kiểm tra thẻ chưa đăng ký / bị khóa
                    if row["card_id"] is None:
                        wrote = True
                        cur.execute(_GATE_EARLY_DENY_SQL, {
                            "eid": event_id,
                            "gate": event.gate_id,
                            "card": None,
                            "veh": None,
                            "dir": direction,
                            "plate": plate_log,
                            "reason": "Thẻ RFID chưa được đăng ký trong hệ thống",
                        })
                        ins = cur.fetchone()
                        if not ins:
                            existing_res = _fetch_existing_event_result(cur, event_id)
                            conn.commit()
                            return {"status": "ignored", "message": "Event already processed", "result": existing_res}
                        conn.commit()
                        return {"result": "DENIED", "open_barrier": False, "reason": "Thẻ không hợp lệ"}

                    if row["status"] != "active":
                        wrote = True
                        cur.execute(_GATE_EARLY_DENY_SQL, {
                            "eid": event_id,
                            "gate": event.gate_id,
                            "card": row["card_id"],
                            "veh": row["vehicle_id"],
                            "dir": direction,
                            "plate": plate_log,
                            "reason": "Thẻ RFID đang bị khóa",
                        })
                        ins = cur.fetchone()
                        if not ins:
                            existing_res = _fetch_existing_event_result(cur, event_id)
                            conn.commit()
                            return {"status": "ignored", "message": "Event already processed", "result": existing_res}
                        conn.commit()
                        return {"result": "DENIED", "open_barrier": False, "reason": "Thẻ đang bị khóa"}

                    # 3. So khớp biển số xe (Decision Engine theo sơ đồ)
                    reg_plate = (row["plate_number"] or "").replace(".", "").replace("-", "").replace(" ", "").upper()
                    read_plate = (event.plate_read or "").replace(".", "").replace("-", "").replace(" ", "").upper()

                    sim_bs = 0.0
                    plate_match = False
                    if reg_plate and read_plate:
                        sim_bs = round(difflib.SequenceMatcher(None, reg_plate, read_plate).ratio() * 100, 2)
                        if sim_bs >= 85.0:
                            plate_match = True

                    result = "DENIED"
                    reason = ""
                    open_barrier = False
                    face_used = False
                    sim_km = 0.0

                    if plate_match:
                        result = "ALLOWED"
                        open_barrier = True
                        reason = "Biển số khớp hoàn toàn"
                    else:
                        # 4. Fallback nhận diện khuôn mặt nếu gửi kèm vector hợp lệ
                        if has_valid_vec:
                            face_used = True
                            if row["face_sim"] is not None and math.isfinite(float(row["face_sim"])):
                                sim_km = round(float(row["face_sim"]) * 100, 2)
                                if sim_km >= FACE_THRESHOLD:
                                    result = "ALLOWED"
                                    open_barrier = True
                                    reason = f"Fallback FaceID thành công ({sim_km}%)"
                                else:
                                    reason = f"Biển số lệch ({sim_bs}%) & Khuôn mặt không khớp ({sim_km}%)"
                            else:
                                reason = f"Biển số lệch ({sim_bs}%) & Cư dân chưa đăng ký FaceID"
                        else:
                            reason = f"Biển số không khớp ({sim_bs}%) và không có dữ liệu FaceID"

                    # RT2: Ghi Parking Logs + cập nhật is_inside nguyên tử
                    wrote = True
                    cur.execute(_GATE_WRITE_SQL, {
                        "eid": event_id,
                        "gate": event.gate_id,
                        "card": row["card_id"],
                        "veh": row["vehicle_id"],
                        "dir": direction,
                        "plate": plate_log,
                        "sim_bs": sim_bs,
                        "sim_km": sim_km,
                        "face_used": face_used,
                        "result": result,
                        "reason": reason,
                        "inside": direction == "IN",
                        "allowed": result == "ALLOWED",
                    })
                    ins = cur.fetchone()
                    if not ins or ins["log_id"] is None:
                        existing_res = _fetch_existing_event_result(cur, event_id)
                        conn.commit()
                        return {"status": "ignored", "message": "Event already processed", "result": existing_res}

                    # RT3: Commit
                    conn.commit()
                    return {
                        "result": result,
                        "open_barrier": open_barrier,
                        "reason": reason,
                        "user": row["full_name"],
                        "apartment": row["apartment"],
                        "plate_registered": row["plate_number"],
                        "sim_bs": sim_bs,
                        "sim_km": sim_km,
                        "face_used": face_used,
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
