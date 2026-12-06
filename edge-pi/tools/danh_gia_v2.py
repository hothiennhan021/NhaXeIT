"""
TESTBENCH ĐỒNG KIỂM CHỨNG & ĐÁNH GIÁ ĐỊNH LƯỢNG V1 vs V2 (Chương 3.4 & Chương 5).

Bám sát học liệu C302:
  - Lecture 2 (SoC Methodology) : Executable Specification & Automated Testbench.
  - Lecture 3.1 (HW/SW Testing) : V-Model & 7-Step HW Testing Cookbook (giả lập phần cứng thiếu, tự động hóa).
  - Lecture 3.2 (Performance)   : Định luật Amdahl, Caching (L = C_cache + P_miss * C_remote), Speculation.
  - Lecture 4 (Fault-Tolerance) : Đối sánh hệ thống M1 (Release V1) vs M2 (Release V2) trên cùng lịch tiêm
                                  6 nguồn lỗi (TTF, TTR, MTTF, MTTR, Availability, số "nines").

Chạy độc lập trên cả Laptop Windows lẫn Raspberry Pi 4 (không đòi hỏi cắm sẵn camera/RFID):
    python tools/danh_gia_v2.py
    python tools/danh_gia_v2.py --md bao_cao_danh_gia_v2.md
"""
import argparse
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import _goc  # noqa: F401
import config as cf
from khuon_mat import NhanDienKhuonMat, sim_km
from nhan_dien_bien_so import NhanDienBienSo, hau_ky, dung_dinh_dang, sim_bs, tach_dong

# Bổ sung đường dẫn backend để đối chứng chéo công thức giữa Edge và Cloud
_THU_MUC_GOC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _THU_MUC_GOC not in sys.path:
    sys.path.insert(0, _THU_MUC_GOC)


def _nap_backend_ast():
    """Trích xuất cây cú pháp AST của các hàm và hợp đồng route trong backend/app.py để kiểm chứng thực chất mã nguồn."""
    import ast
    from collections import OrderedDict, deque
    import hmac
    import ipaddress
    import os as _os
    import threading
    from typing import Optional

    tep_app = os.path.join(_THU_MUC_GOC, "backend", "app.py")
    with open(tep_app, encoding="utf-8") as fp:
        cay = ast.parse(fp.read(), filename=tep_app)

    class _HTTPExcGia(Exception):
        def __init__(self, status_code, detail, headers=None):
            self.status_code = status_code
            self.detail = detail
            self.headers = headers or {}

    ten_bien = {
        "_AUTH_FAIL_LOCK", "_AUTH_FAIL_BUCKETS", "_AUTH_OVERFLOW_FAILS",
        "_AUTH_FAIL_WINDOW_S", "_AUTH_FAIL_LIMIT", "_AUTH_FAIL_MAX_BUCKETS",
        "_ON_VERCEL", "_TRUSTED_PROXIES",
        "FACE_DIM", "_FLOAT32_MAX", "FACE_THRESHOLD", "_GATE_LOCK_SQL", "_GATE_READ_SQL", "_TZ_SQL",
    }
    ten_ham = {
        "_parse_face_threshold",
        "_normalize_plate", "_is_valid_vn_plate", "_levenshtein", "_plate_similarity_pct",
        "_is_valid_float32", "_is_valid_face_vector", "to_pgvector",
        "_evaluate_gate_decision", "_canon_ip", "_client_ip", "_verify_key_with_guard",
        "require_device", "require_admin",
    }
    ten_phu_thuoc_gate = []
    ten_header_thiet_bi = {}
    node_gate_route = None
    chon = []
    for node in cay.body:
        if isinstance(node, ast.Assign) and ({t.id for t in node.targets if isinstance(t, ast.Name)} & ten_bien):
            chon.append(node)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in ten_bien:
            chon.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name == "process_gate_event":
            # Trích xuất chính xác tên hàm phụ thuộc Depends(<fn_id>) gắn trên @app.post("/api/gate-events")
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call)
                        and isinstance(dec.func, ast.Attribute) and dec.func.attr == "post"
                        and any(isinstance(arg, ast.Constant) and arg.value == "/api/gate-events" for arg in dec.args)):
                    for kw in dec.keywords:
                        if kw.arg == "dependencies" and isinstance(kw.value, (ast.List, ast.Tuple)):
                            for elt in kw.value.elts:
                                if (isinstance(elt, ast.Call) and isinstance(elt.func, ast.Name)
                                        and elt.func.id == "Depends" and len(elt.args) == 1
                                        and isinstance(elt.args[0], ast.Name)):
                                    ten_phu_thuoc_gate.append(elt.args[0].id)
            node_gate_route = ast.FunctionDef(
                name="process_gate_event",
                args=node.args,
                body=node.body,
                decorator_list=[],
                returns=None,
            )
            chon.append(node_gate_route)
        elif isinstance(node, ast.FunctionDef) and node.name in ten_ham:
            if node.name in {"require_device", "require_admin"}:
                # Trích xuất đúng tên HTTP Header mà FastAPI sinh ra từ chữ ký Header(...) của tham số thứ 2
                arg2 = node.args.args[1]
                hdr_alias = arg2.arg.replace("_", "-").lower()
                if node.args.defaults:
                    def_node = node.args.defaults[-1]
                    if isinstance(def_node, ast.Call) and isinstance(def_node.func, ast.Name) and def_node.func.id == "Header":
                        for h_kw in def_node.keywords:
                            if h_kw.arg == "alias" and isinstance(h_kw.value, ast.Constant) and isinstance(h_kw.value.value, str):
                                hdr_alias = h_kw.value.value.lower()
                ten_header_thiet_bi[node.name] = hdr_alias
                node = ast.FunctionDef(
                    name=node.name,
                    args=ast.arguments(
                        posonlyargs=[],
                        args=[ast.arg(arg="request"), ast.arg(arg="key_val")],
                        kwonlyargs=[], kw_defaults=[], defaults=[],
                    ),
                    body=[
                        # Giữ nguyên thân hàm thật trong backend/app.py, chỉ ánh xạ tên tham số thứ 2 sang biến cục bộ thật
                        ast.Assign(
                            targets=[ast.Name(id=arg2.arg, ctx=ast.Store())],
                            value=ast.Name(id="key_val", ctx=ast.Load()),
                        ),
                        *node.body,
                    ],
                    decorator_list=[],
                    returns=None,
                )
            chon.append(node)
    mod = ast.Module(body=chon, type_ignores=[])
    ast.fix_missing_locations(mod)
    khong_gian = {
        "Optional": Optional, "List": list, "math": math, "PLATE_CONFLICT_PCT": 55.0,
        "DEVICE_KEY": "KEY_THAT_2026", "ADMIN_KEY": "ADM_THAT_2026",
        "GateEventRequest": object, "OperationalError": RuntimeError, "InterfaceError": RuntimeError,
        "threading": threading, "OrderedDict": OrderedDict, "deque": deque,
        "ipaddress": ipaddress, "os": _os, "hmac": hmac, "time": time,
        "Request": object, "HTTPException": _HTTPExcGia,
    }
    exec(compile(mod, tep_app, "exec"), khong_gian)  # noqa: S102 – thực thi trực tiếp AST thật của backend/app.py

    def _goi_gate_route_that(req_obj, req_headers, event_obj, db_ctx_fn):
        khong_gian["db"] = db_ctx_fn
        hdr_lower = {str(k).lower(): str(v) for k, v in (req_headers or {}).items()}
        for ten_dep in ten_phu_thuoc_gate:
            dep_fn = khong_gian.get(ten_dep)
            if dep_fn is None:
                raise RuntimeError(f"Unknown route dependency: {ten_dep}")
            expected_hdr = ten_header_thiet_bi.get(ten_dep, "")
            dep_fn(req_obj, hdr_lower.get(expected_hdr, ""))
        return khong_gian["process_gate_event"](event_obj)

    return (
        khong_gian["_plate_similarity_pct"],
        khong_gian["_is_valid_vn_plate"],
        khong_gian["_evaluate_gate_decision"],
        _goi_gate_route_that,
        _HTTPExcGia,
    )


# ===================================================================== 1. KIỂM THỬ HỢP ĐỒNG V-MODEL
def kiem_thu_hop_dong_v_model():
    """Kiểm chứng tự động các hợp đồng cốt lõi giữa Edge và Backend theo ma trận V-Model."""
    _plate_similarity_pct, _is_valid_vn_plate, _evaluate_gate_decision, _goi_gate_route_that, _HTTPExcGia = _nap_backend_ast()
    import main_edge as me
    from demo import chuan_hoa_bien, la_bien_vn

    ket_qua = []

    # Kịch bản T1: Đồng nhất chuẩn hóa & độ đo Levenshtein giữa Edge độc lập, Edge-Server và Backend Cloud
    cap_bien = [
        ("59P1-123.45", "59P1 12345", True),  # khớp tuyệt đối 100% bất chấp dấu chấm/gạch/khoảng trắng
        ("59P1/123_45", "59P112346", True),   # che/nhầm 1 ký tự + ký tự lạ: 8/9 = 88.89% >= 85% -> CHO QUA
        ("59P112345", "59P112999", False),    # lệch 3 ký tự: 6/9 = 66.67% < 85% -> chuyển FaceID
        ("29AB75341", "29AB7534", True),      # mất 1 ký tự cuối: 8/9 = 88.89% >= 85%
    ]
    dong_nhat_ok = True
    for dk, doc, ky_vong_dat in cap_bien:
        s_cloud = _plate_similarity_pct(dk, doc)
        s_edge_sv = me.ty_le_bien(dk, doc)
        s_edge_local = round(sim_bs(chuan_hoa_bien(dk), chuan_hoa_bien(doc)) * 100.0, 2)
        khop_ba_noi = (s_cloud == s_edge_sv == s_edge_local) and ((s_cloud >= 85.0) == ky_vong_dat)
        khop_vn = (_is_valid_vn_plate(dk) == me.la_bien_vn(dk) == la_bien_vn(dk))
        dong_nhat_ok = dong_nhat_ok and khop_ba_noi and khop_vn
    ket_qua.append(("V-01", "Đồng nhất chuẩn hóa biển số & Levenshtein (Backend = Edge Server = Edge Local)", dong_nhat_ok))

    # Kịch bản T2: Hậu kỳ ký tự theo vị trí & tách dòng nghiêng 25 độ (81 góc ma trận hóa có ràng buộc hình học)
    goc_nghieng = math.radians(25)
    diem_goc = [(20 + i * 30, 20) for i in range(4)] + [(15 + i * 26, 75) for i in range(5)]
    hop = []
    for x, y in diem_goc:
        xr = x * math.cos(goc_nghieng) - y * math.sin(goc_nghieng)
        yr = x * math.sin(goc_nghieng) + y * math.cos(goc_nghieng)
        hop.append([xr - 10, yr - 15, xr + 10, yr + 15])
    nhan_nhieu = ["5", "9", "0", "1", "7", "S", "3", "4", "I"]  # '0' ở vị trí chữ -> 'D', 'S'->'5', 'I'->'1'
    dong_tach = ["".join(nhan_nhieu[i] for i in d) for d in tach_dong(np.array(hop, dtype=float))]
    sau_hau_ky = hau_ky(dong_tach)
    ocr_ok = (sau_hau_ky == ["59D1", "75341"]) and dung_dinh_dang(sau_hau_ky)
    ket_qua.append(("V-02", "Tách biển 2 dòng xoay nghiêng 25° & sửa lỗi OCR theo vị trí", ocr_ok))

    # Kịch bản T3: So khớp Cosine 512 chiều cho khuôn mặt chủ thẻ vs người lạ (ngưỡng 0.35)
    rng = np.random.default_rng(42)
    v_goc = rng.normal(size=512).astype(np.float32)
    v_goc /= np.linalg.norm(v_goc)
    v_cung_nguoi = v_goc + 0.03 * rng.normal(size=512).astype(np.float32)
    v_cung_nguoi /= np.linalg.norm(v_cung_nguoi)
    v_nguoi_la = rng.normal(size=512).astype(np.float32)
    v_nguoi_la /= np.linalg.norm(v_nguoi_la)
    face_ok = (sim_km(v_goc, v_cung_nguoi) >= 0.35) and (sim_km(v_goc, v_nguoi_la) < 0.35)
    ket_qua.append(("V-03", "Phân tách Cosine 512-D chủ thẻ (>= 0.35) và người lạ (< 0.35)", face_ok))

    # Kịch bản T4: Quyết định Offline từ bộ nhớ đệm đồng bộ ETag (chặn thẻ khóa, chặn thẻ đã xóa không rơi về cu_dan.json)
    me_mod = me
    v_goc_arr = v_goc
    v_cung_arr = v_cung_nguoi

    class _MoHinhMatGia:
        thoi_gian_ms = 12.0

        @staticmethod
        def vector(_anh):
            return v_cung_arr

    class _TramGia:
        chieu = "tu_dong"
        _khoa_cache_sv = __import__("threading").Lock()
        _cache_sv_synced = True
        _cache_sv_face_thresh = 35.0
        _cache_sv_cards = {
            "AA11BB22": {
                "status": "active",
                "full_name": "Nguyễn Văn A",
                "apartment": "A-1204",
                "plate_number": "59P112345",
                "embeddings": [v_goc_arr],
            },
            "CC33DD44": {
                "status": "locked",
                "full_name": "Trần Thị B",
                "apartment": "B-0802",
                "plate_number": "59X199999",
                "embeddings": [v_goc_arr],
            },
        }
        me = me_mod
        ai = type(
            "AI",
            (),
            {
                "km": _MoHinhMatGia(),
                "nap_lai_cu_dan": lambda self: None,
                # Giả lập cu_dan.json cũ vẫn còn thẻ EE55FF66 đã bị thu hồi trên Server:
                "cu_dan": {"099": {"ten": "Cư dân cũ đã xóa", "bien_so": "59Z988888"}},
                "mau": {"099": v_goc_arr},
            },
        )()

    from tram import Tram, BoDocTruocBienSo
    kq_khoa = Tram.quyet_dinh_cuc_bo(_TramGia, "CC33DD44", {"plate": "59X199999", "face_vec": None, "anh_mat": None, "chieu": "vao"})
    kq_mat_dp = Tram.quyet_dinh_cuc_bo(_TramGia, "AA11BB22", {"plate": "", "face_vec": None, "anh_mat": True, "chieu": "ra"})
    kq_thu_hoi = Tram.quyet_dinh_cuc_bo(_TramGia, "EE55FF66", {"plate": "59Z988888", "face_vec": v_cung_arr, "anh_mat": True, "chieu": "vao"}, bang={"EE55FF66": "099"})

    # Kiểm chứng xuyên tầng: 429 do sai DEVICE_API_KEY từ _verify_key_with_guard -> post_gate_event -> Tram.xu_ly_server
    # KHÔNG truy cập CSDL, KHÔNG rơi sang quyet_dinh_cuc_bo mở barrier, và khóa đúng trên cùng IP vẫn qua ngay.
    import contextlib
    req_ip = type("Req", (), {"headers": {}, "client": type("C", (), {"host": "10.10.0.9"})()})()
    dem_db = {"n": 0}
    dem_offline = {"n": 0}
    dem_mo_cong = {"n": 0}
    log_do_tre = []

    class _PhanHoiHTTPGia:
        def __init__(self, code, headers=None, body=None):
            self.status_code = code
            self.headers = headers or {}
            self._body = body or {}
        def raise_for_status(self):
            if self.status_code >= 400:
                err = me_mod.requests.exceptions.HTTPError(f"HTTP {self.status_code}")
                err.response = self
                raise err
        def json(self):
            return self._body

    @contextlib.contextmanager
    def _db_dem_cuoc_goi():
        dem_db["n"] += 1
        class _CurGia:
            def execute(self, *_a, **_kw):
                pass
            def fetchone(self):
                return {"existing_result": "ALLOWED", "existing_reason": "OK"}
        class _ConnGia:
            def cursor(self):
                return contextlib.nullcontext(_CurGia())
            def commit(self):
                pass
        yield _ConnGia()

    class _PhienHTTPGia:
        def __init__(self, api_key):
            cu_key = me_mod.DEVICE_API_KEY
            try:
                me_mod.DEVICE_API_KEY = api_key
                sess_that = me_mod.tao_session()
                self.headers = dict(sess_that.headers)
                sess_that.close()
            finally:
                me_mod.DEVICE_API_KEY = cu_key
            self.lich_su_phan_hoi = []
        def post(self, _url, json=None, timeout=None):  # noqa: A002
            pl = json or {}
            ev_obj = type("Ev", (), {
                "direction": pl.get("direction", "IN"),
                "event_id": pl.get("event_id", "EVT-TEST-1"),
                "uid_rfid": pl.get("uid_rfid", "AA11BB22"),
                "plate_read": pl.get("plate_read"),
                "plate_clahe_only": pl.get("plate_clahe_only", False),
                "face_embedding": pl.get("face_embedding"),
                "lane_mode": pl.get("lane_mode", "auto"),
                "offline_replay": pl.get("offline_replay", False),
                "occurred_at": pl.get("occurred_at"),
                "local_result": pl.get("local_result"),
                "gate_id": pl.get("gate_id", 1),
            })()
            try:
                body_ok = _goi_gate_route_that(req_ip, self.headers, ev_obj, _db_dem_cuoc_goi)
            except _HTTPExcGia as exc:
                ph = _PhanHoiHTTPGia(exc.status_code, exc.headers, {"detail": exc.detail})
                self.lich_su_phan_hoi.append((ph.status_code, ph.headers.get("X-Auth-Throttle")))
                return ph
            ph_ok = _PhanHoiHTTPGia(200, {}, body_ok)
            self.lich_su_phan_hoi.append((200, None))
            return ph_ok

    phien_sai = _PhienHTTPGia("KEY_SAI")
    for _ in range(30):
        try:
            me_mod.post_gate_event(phien_sai, {}, so_lan=1)
        except PermissionError:
            pass
    db_truoc_31 = dem_db["n"]

    tram_429 = object.__new__(Tram)
    tram_429.chieu = "vao"
    tram_429.gate_id = 1
    tram_429.hai_cam = False
    tram_429.bo_doc_truoc = None
    tram_429.bien_server = {}
    tram_429._khoa_cache_sv = _TramGia._khoa_cache_sv
    tram_429._cache_sv_cards = _TramGia._cache_sv_cards
    tram_429._cache_sv_face_thresh = 35.0
    tram_429._cache_sv_synced = True
    tram_429._dang_xu_ly = __import__("threading").Event()
    tram_429._luc_cho_qua = {}
    tram_429.me = me_mod
    tram_429.cl = type("CL", (), {"CameraLoi": RuntimeError})()
    tram_429.server = phien_sai
    tram_429.tb = type("TB", (), {"hien": lambda self, *a: None})()
    tram_429.barrier = type("B", (), {"mo": lambda self: dem_mo_cong.__setitem__("n", dem_mo_cong["n"] + 1)})()
    tram_429.ket_noi = type("KN", (), {
        "online": True,
        "co_hoat_dong": lambda self: None,
        "uu_tien_cong": contextlib.nullcontext,
        "danh_dau_mat_mang": lambda self, *a: None,
    })()
    tram_429.ai = type("AI2", (), {
        "cam_bien": type("CB", (), {"chup": lambda self: np.zeros((60, 120, 3), np.uint8)})(),
        "bs": type("BS", (), {"chay": lambda self, _f: {"thay_bien": False}})(),
        "km": _MoHinhMatGia(),
        "_pool_ai": None,
        "nap_lai_cu_dan": lambda self: None,
        "cu_dan": {},
    })()
    tram_429.quyet_dinh_cuc_bo = lambda *a, **kw: dem_offline.__setitem__("n", dem_offline["n"] + 1) or {"result": "ALLOWED"}
    tram_429.ghi_do_tre = lambda *a, **kw: log_do_tre.append(a)

    # Lượt thứ 31 trả đúng HTTP 429 + X-Auth-Throttle=1 (sau 30 lượt 401): trạm dừng ở LOI/KHONG, 0 DB, 0 mở cổng offline
    import io as _io
    with contextlib.redirect_stdout(_io.StringIO()):
        tram_429.xu_ly_server("AA11BB22", bang={})
        db_sau_31 = dem_db["n"]
        phien_dung = _PhienHTTPGia("KEY_THAT_2026")
        kq_cung_ip_dung = me_mod.post_gate_event(phien_dung, {}, so_lan=1)
    # Kiểm chứng thêm KetNoiServer._kiem_tra_server: khi online=False và /api/ping-db trả 429 + X-Auth-Throttle=1,
    # trạm vẫn nhận biết mạng đã có lại (ok=True) để không bị kẹt vĩnh viễn ở chế độ OFFLINE mở cổng từ cache!
    from chiu_loi import KetNoiServer
    kn_429 = object.__new__(KetNoiServer)
    kn_429.online = False
    kn_429.url_health = "https://mock/api/health"
    kn_429.url_ping_db = "https://mock/api/ping-db"
    kn_429._luc_ping_db_mono = 0.0
    kn_429.session = type("SKN", (), {
        "get": lambda self, url, timeout=None: (
            _PhanHoiHTTPGia(200, {}, {"ok": True}) if url.endswith("/health")
            else _PhanHoiHTTPGia(429, {"X-Auth-Throttle": "1"}, {"detail": "throttle"})
        ),
    })()
    ping_429_ok, _ = KetNoiServer._kiem_tra_server(kn_429)

    auth_throttle_ok = (
        phien_sai.lich_su_phan_hoi[:30] == [(401, None)] * 30
        and phien_sai.lich_su_phan_hoi[30:] == [(429, "1")]
        and db_truoc_31 == 0 and db_sau_31 == 0 and dem_db["n"] == 1
        and dem_offline["n"] == 0
        and dem_mo_cong["n"] == 0
        and len(log_do_tre) == 1 and log_do_tre[0][3] == "LOI" and log_do_tre[0][6] == "KHONG"
        and kq_cung_ip_dung.get("result") == "ALLOWED"
        and ping_429_ok is True
    )

    cache_ok = (
        kq_khoa["result"] == "DENIED" and "khóa" in kq_khoa["reason"]
        and kq_mat_dp["result"] == "ALLOWED" and kq_mat_dp["auth"] == "OFFLINE_CACHE"
        and kq_thu_hoi["result"] == "DENIED"
        and auth_throttle_ok
    )
    ket_qua.append(("V-04", "Nguồn chân lý Edge Cache: chặn thẻ khóa, chặn thẻ đã xóa & duyệt FaceID khi che biển", cache_ok))

    # Kịch bản T5: Bảng quyết định biển số 3 trạng thái ở chiều RA (chặn tráo xe khác biển số dù đúng mặt chủ thẻ)
    res_che, _, _, _, _, face_che = _evaluate_gate_decision(
        direction="OUT", reg_plate_raw="59P112345", read_plate_raw="", has_valid_vec=True,
        face_sim_raw=0.72, face_threshold=35.0, is_inside=True, strict_anti_passback=True,
    )
    res_trao_cloud, _, _, _, _, _ = _evaluate_gate_decision(
        direction="OUT", reg_plate_raw="59P112345", read_plate_raw="29AB75341", has_valid_vec=True,
        face_sim_raw=0.78, face_threshold=35.0, is_inside=True, strict_anti_passback=True,
    )
    kq_trao_edge = Tram.quyet_dinh_cuc_bo(
        _TramGia, "AA11BB22", {"plate": "29AB75341", "face_vec": v_cung_arr, "anh_mat": True, "chieu": "ra"}
    )
    trao_xe_ok = (res_che == "ALLOWED" and face_che is True and res_trao_cloud == "DENIED" and kq_trao_edge["result"] == "DENIED")
    ket_qua.append(("V-05", "Chống tráo xe chiều RA: cho qua khi che biển + đúng mặt, chặn cứng biển VN của xe khác", trao_xe_ok))

    # Kịch bản T6: Kiểm chứng thẻ khung Đọc trước suy đoán (Speculation Commit khi cùng xe, Squash khi xe nối đuôi)
    ev_ban = __import__("threading").Event()
    ev_ban.set()
    bo_spec = BoDocTruocBienSo(type("Cam", (), {"ok": False})(), None, ev_ban)
    bo_spec.dong()
    time.sleep(0.02)
    khung_goc = np.full((120, 200, 3), 40, dtype=np.uint8)
    khung_goc[30:70, 50:150] = 210
    kq_spec_mau = {"thay_bien": True, "dung_dinh_dang": True, "bien_so": "59P112345", "khung": (50, 30, 150, 70)}
    bo_spec._dem = (time.monotonic(), khung_goc.copy(), kq_spec_mau)
    _, hit_cung_xe = bo_spec.lay(khung_goc.copy())
    khung_xe_khac = khung_goc.copy()
    khung_xe_khac[35:65, 130:142] = 30                      # chỉ đổi 1 chữ số nhỏ (~7% diện tích vùng biển, mean diff ~12 < 18 nhưng p95 > 45)
    bo_spec._dem = (time.monotonic(), khung_goc.copy(), kq_spec_mau)
    _, squash_xe_khac = bo_spec.lay(khung_xe_khac)
    bo_spec._dem = (time.monotonic(), khung_goc.copy(), kq_spec_mau)
    _, squash_mat_cam = bo_spec.lay(None)
    spec_ok = (hit_cung_xe is not None) and (squash_xe_khac is None) and (squash_mat_cam is None)
    ket_qua.append(("V-06", "Speculation Tag-Verify: commit khi xe đứng yên, tự hủy (squash) khi xe nối đuôi hoặc mất khung", spec_ok))

    # Kịch bản T7: Gom cụm đa góc trên mặt cầu đơn vị S^511 (Spherical k-Center + Voronoi FIQA) bất biến theo thứ tự tải ảnh
    tep_tdk = os.path.join(_THU_MUC_GOC, "registration-tool", "tram_dang_ky.py")
    kcenter_ok = None
    if os.path.isfile(tep_tdk):
        kcenter_ok = False
        import ast as _ast
        with open(tep_tdk, encoding="utf-8") as fp:
            cay_tdk = _ast.parse(fp.read(), filename=tep_tdk)
        chon_tdk = [
            n for n in cay_tdk.body
            if isinstance(n, _ast.FunctionDef) and n.name in {
                "chuan_hoa", "_khoa_thu_tu_chuan", "_sim_bo_mot_o_nd", "_loc_loo_nhom_neo",
                "_chon_nhom_dong_thuan", "_gom_cum_da_dang_mat_cau", "tinh_vector_tu_anh",
            }
        ]
        mod_tdk = _ast.Module(body=chon_tdk, type_ignores=[])
        _ast.fix_missing_locations(mod_tdk)
        import datetime as _dt
        from collections import OrderedDict as _OrderedDict
        ns_tdk = {
            "np": np, "os": os, "dt": _dt, "sim_km": sim_km, "OrderedDict": _OrderedDict,
            "NGUONG": 0.35, "SO_VECTOR_TOI_DA": 5, "GOI_MO_HINH": "buffalo_sc", "DET_SIZE": (320, 320),
            "NhanDienKhuonMat": NhanDienKhuonMat,
        }
        exec(compile(mod_tdk, tep_tdk, "exec"), ns_tdk)  # noqa: S102
        gom_cum = ns_tdk["_gom_cum_da_dang_mat_cau"]

        # Tạo 5 cụm tư thế của cùng 1 cư dân (mỗi cụm nghiêng lệch vừa phải quanh trục trung tâm, Sim_KM ~ 0,80 > 0,55)
        truc_chinh = rng.normal(size=512).astype(np.float32)
        truc_chinh /= np.linalg.norm(truc_chinh)
        tam_5_goc = []
        for g_i in range(5):
            huong_phu = np.zeros(512, dtype=np.float32)
            huong_phu[g_i * 20:(g_i + 1) * 20] = 0.16
            tg = truc_chinh + huong_phu
            tg /= np.linalg.norm(tg)
            tam_5_goc.append(tg)
        ds_20, w_20 = [], []
        for g_i in range(5):
            for m_j in range(4):
                v_m = tam_5_goc[g_i] + 0.015 * rng.normal(size=512).astype(np.float32)
                v_m /= np.linalg.norm(v_m)
                ds_20.append(v_m)
                w_20.append(1.2 if m_j == 0 else 0.95)
        # Thêm 1 ảnh nhiễu mờ đơn lẻ ở rìa (sim ~ 0,42) để kiểm chứng không bị chọn làm tâm đơn lẻ
        phu_vuong = rng.normal(size=512).astype(np.float32)
        phu_vuong -= np.dot(phu_vuong, truc_chinh) * truc_chinh
        phu_vuong /= np.linalg.norm(phu_vuong)
        v_nhieu_ria = 0.42 * truc_chinh + math.sqrt(1.0 - 0.42 ** 2) * phu_vuong
        ds_21 = ds_20 + [v_nhieu_ria.astype(np.float32)]
        w_21 = w_20 + [0.55]

        thu_tu_xao = rng.permutation(len(ds_21))
        ds_xao = [ds_21[idx] for idx in thu_tu_xao]
        w_xao = [w_21[idx] for idx in thu_tu_xao]
        rep_goc, _ = gom_cum(ds_21, w_21, 5)
        rep_xao, _ = gom_cum(ds_xao, w_xao, 5)
        phu_du_5_goc = all(max(sim_km(tg, r) for r in rep_xao) >= 0.96 for tg in tam_5_goc)
        khong_chon_nhieu = all(sim_km(v_nhieu_ria, r) < 0.75 for r in rep_xao)
        bat_bien_thu_tu = len(rep_goc) == len(rep_xao) == 5 and all(
            np.allclose(ra, rb, atol=1e-6) for ra, rb in zip(rep_goc, rep_xao)
        )

        # Kiểm chứng bất biến tuyệt đối ngay cả khi 4 vector đối xứng bằng điểm nhau hoàn toàn (symmetric tie)
        v_tie = []
        for truc_le, dau in ((3, 0.5), (3, -0.5), (4, 0.5), (4, -0.5)):
            vt = np.zeros(512, dtype=np.float32)
            vt[0] = vt[1] = vt[2] = 0.5
            vt[truc_le] = dau
            v_tie.append(vt)
        tie_a, _ = gom_cum(v_tie, [1.0, 1.0, 1.0, 1.0], 2)
        tie_b, _ = gom_cum([v_tie[2], v_tie[3], v_tie[1], v_tie[0]], [1.0, 1.0, 1.0, 1.0], 2)
        dong_diem_ok = len(tie_a) == len(tie_b) == 2 and all(
            np.allclose(xa, xb, atol=1e-6) for xa, xb in zip(tie_a, tie_b)
        )
        # Kiểm chứng gộp/loại mẫu lạc loài ở lô 3 mẫu (2 khớp + 1 người lạ cos=0,20), lô 5–6 mẫu và đồng điểm trọng số sát nhau
        v_la_020 = 0.20 * tam_5_goc[0] + math.sqrt(1.0 - 0.20 ** 2) * phu_vuong
        nho_3, _ = gom_cum([ds_20[0], ds_20[1], v_la_020.astype(np.float32)], [1.0, 1.0, 1.0], 5)
        nho_6, _ = gom_cum(ds_20[:5] + [v_nhieu_ria.astype(np.float32)], [1.0] * 5 + [0.6], 5)
        nho_5, _ = gom_cum(ds_20[:4] + [v_nhieu_ria.astype(np.float32)], [1.0] * 4 + [0.6], 5)
        w_sat_a = [np.float32(1.00000012), np.float32(1.00000036), np.float32(0.9)]
        w_sat_b = [np.float32(1.00000036), np.float32(1.00000012), np.float32(0.9)]
        dup_xuoi, _ = gom_cum([ds_20[0], ds_20[0], ds_20[4]], w_sat_a, 1)
        dup_nguoc, _ = gom_cum([ds_20[0], ds_20[0], ds_20[4]], w_sat_b, 1)
        k1_xuoi, _ = gom_cum(ds_20, w_20, 1)
        k1_nguoc, _ = gom_cum(list(reversed(ds_20)), list(reversed(w_20)), 1)
        lo_nho_ok = (
            all(sim_km(v_la_020, r) < 0.35 for r in nho_3)
            and all(sim_km(v_nhieu_ria, r) < 0.75 for r in nho_6)
            and all(sim_km(v_nhieu_ria, r) < 0.75 for r in nho_5)
            and np.array_equal(k1_xuoi[0], k1_nguoc[0])
            and np.array_equal(dup_xuoi[0], dup_nguoc[0])
        )
        # Kiểm chứng từ chối lô trộn 50/50 ([A,A,B,B]) & giữ đúng đa số 3/5 kể cả khi thiểu số B có FIQA cao hơn hoặc A cos=0,40
        tron_50_bi_chan = False
        try:
            gom_cum([tam_5_goc[0], tam_5_goc[0], phu_vuong, phu_vuong], [1.0, 1.0, 1.0, 1.0], 5)
        except ValueError:
            tron_50_bi_chan = True
        da_so_3_5, _ = gom_cum(
            [tam_5_goc[0], tam_5_goc[0], tam_5_goc[0], phu_vuong, phu_vuong],
            [0.8, 0.8, 0.8, 1.5, 1.5],
            5,
        )
        # Kiểm chứng qua đường đăng ký công khai tinh_vector_tu_anh:
        # (a) 3 ảnh A chất lượng thấp (norm=14,4) + 2 ảnh B chất lượng cao (norm=27,0)
        # (b) 3 ảnh A đa góc (cos đôi một = 0,40) + 2 ảnh B trực giao
        # (c) Lô lớn 1.025 ảnh gồm 3 cụm tư thế rời nhau và duy nhất 1 ảnh trung tâm nối cầu ở chỉ số 342
        tinh_vec_pub = ns_tdk["tinh_vector_tu_anh"]
        truc_b = rng.normal(size=512).astype(np.float32)
        for v_tru in (truc_chinh, phu_vuong):
            truc_b -= np.dot(truc_b, v_tru) * v_tru
        truc_b /= np.linalg.norm(truc_b)
        truc_c = rng.normal(size=512).astype(np.float32)
        for v_tru in (truc_chinh, phu_vuong, truc_b):
            truc_c -= np.dot(truc_c, v_tru) * v_tru
        truc_c /= np.linalg.norm(truc_c)
        # Ba vector A1, A2, A3 có tích vô hướng đôi một đúng bằng 0,60 - 0,5*0,40 = 0,40 và đều trực giao với phu_vuong
        he_chung = math.sqrt(0.60)
        he_rieng = math.sqrt(0.40)
        a1 = he_chung * truc_chinh + he_rieng * truc_b
        a2 = he_chung * truc_chinh - 0.5 * he_rieng * truc_b + (math.sqrt(3.0) / 2.0) * he_rieng * truc_c
        a3 = he_chung * truc_chinh - 0.5 * he_rieng * truc_b - (math.sqrt(3.0) / 2.0) * he_rieng * truc_c

        class _KMDangKyGia:
            def __init__(self, bang_v):
                self.bang_v = bang_v
            def vector_va_chat_luong(self, idx):
                v_i, norm_i = self.bang_v[idx]
                return v_i, {"embedding_norm": norm_i}

        kq_pub_w = tinh_vec_pub(
            [(f"w{i}.jpg", i) for i in range(5)],
            km=_KMDangKyGia({0: (tam_5_goc[0], 14.4), 1: (tam_5_goc[0], 14.4), 2: (tam_5_goc[0], 14.4),
                             3: (phu_vuong, 27.0), 4: (phu_vuong, 27.0)}),
            ghi=lambda _s: None,
        )
        kq_pub_cos04 = tinh_vec_pub(
            [(f"c{i}.jpg", i) for i in range(5)],
            km=_KMDangKyGia({0: (a1, 18.0), 1: (a2, 18.0), 2: (a3, 18.0), 3: (phu_vuong, 18.0), 4: (phu_vuong, 18.0)}),
            ghi=lambda _s: None,
        )
        # Lô 1.025 mẫu: 3 nhánh trực giao với nhau (cos giữa các nhánh = 0,25 < 0,35), chỉ mẫu trung tâm (cos = 0,50 >= 0,35) nối cả 3
        nhanh_1 = 0.5 * truc_chinh + math.sqrt(0.75) * phu_vuong
        nhanh_2 = 0.5 * truc_chinh + math.sqrt(0.75) * truc_b
        nhanh_3 = 0.5 * truc_chinh + math.sqrt(0.75) * truc_c
        lo_1025 = [nhanh_1.astype(np.float32)] * 342 + [truc_chinh] + [nhanh_2.astype(np.float32)] * 341 + [nhanh_3.astype(np.float32)] * 341
        rep_1025, _ = gom_cum(lo_1025, [1.0] * 1025, 3)

        # Kiểm chứng 2 mẫu hình tròn 8 góc biên: (d) chọn neo 210° giữ đủ 5/8 thay vì 225° rớt còn 4/8; (e) số ảnh báo cáo == số ảnh đóng góp
        def _vec_goc(do):
            rad = math.radians(do)
            vg = np.zeros(512, dtype=np.float32)
            vg[0], vg[1] = math.cos(rad), math.sin(rad)
            return vg

        kq_goc_210 = tinh_vec_pub(
            [(f"g{i}.jpg", i) for i in range(8)],
            km=_KMDangKyGia({
                i: (_vec_goc(g_do), w_i * 18.0)
                for i, (g_do, w_i) in enumerate(zip([210, 330, 150, 225, 225, 300, 285, 180], [1.5, 1, 0.5, 1.5, 1, 0.5, 0.5, 1]))
            }),
            ghi=lambda _s: None,
        )
        nho_dg = []
        kq_goc_dg = tinh_vec_pub(
            [(f"h{i}.jpg", i) for i in range(8)],
            km=_KMDangKyGia({
                i: (_vec_goc(g_do), w_i * 18.0)
                for i, (g_do, w_i) in enumerate(zip([320, 235, 290, 245, 210, 355, 345, 245], [0.5, 0.5, 0.5, 1, 1.5, 1.5, 1.5, 1.5]))
            }),
            ghi=nho_dg.append,
        )
        # Kiểm chứng tổng số ảnh trong các cụm Vector 1..k khớp chính xác với so_anh_dung
        import re as _re
        tong_trong_cum = sum(int(m.group(1)) for d_log in nho_dg for m in [_re.search(r"Vector \d+: gộp (\d+) ảnh", d_log)] if m)

        # Kiểm chứng lô 112 mẫu mà trong thứ tự chuẩn hóa có 2 mặt nạ 88 phần tử KHÁC NHAU nhưng trùng khít 5 trường
        # dấu vân tay rút gọn cũ (88, first=0, mid=44, last=99, hw=88.0): mặt nạ xét trước chỉ giữ 76, mặt nạ sau giữ đủ 88.
        def _vec_3d(v0_val, do_phang):
            r_phang = math.sqrt(max(0.0, 1.0 - v0_val * v0_val))
            rad = math.radians(do_phang)
            vg = np.zeros(512, dtype=np.float32)
            vg[0], vg[1], vg[2] = v0_val, r_phang * math.cos(rad), r_phang * math.sin(rad)
            return vg

        ds_112 = (
            [_vec_3d(-0.30, 58)] * 36
            + [_vec_3d(-0.20, 0)] * 23
            + [_vec_3d(-0.19, 358)]
            + [_vec_3d(-0.10, 315)] * 12
            + [_vec_3d(0.0, 122)] * 12
            + [_vec_3d(0.10, 0)] * 16
            + [_vec_3d(0.20, 180)] * 12
        )
        kq_112 = tinh_vec_pub(
            [(f"p{i:03d}.jpg", i) for i in range(112)],
            km=_KMDangKyGia({i: (v_i, 18.0) for i, v_i in enumerate(ds_112)}),
            ghi=lambda _s: None,
        )

        da_so_ok = (
            all(sim_km(tam_5_goc[0], r) > 0.99 and abs(sim_km(phu_vuong, r)) < 0.05 for r in da_so_3_5)
            and kq_pub_w["so_anh_dung"] == 3
            and kq_pub_cos04["so_anh_dung"] == 3
            and len(rep_1025) == 3
            and kq_goc_210["so_anh_dung"] == 5
            and kq_goc_dg["so_anh_dung"] == tong_trong_cum and tong_trong_cum >= 5
            and kq_112["so_anh_dung"] == 88
        )
        kcenter_ok = phu_du_5_goc and khong_chon_nhieu and bat_bien_thu_tu and dong_diem_ok and lo_nho_ok and tron_50_bi_chan and da_so_ok
    ket_qua.append(("V-07", "Spherical k-Center 512-D: phủ đủ 5 cụm tư thế, chặn tâm nhiễu rìa & bất biến thứ tự tuyệt đối", kcenter_ok))

    # Kịch bản T8: Kiểm chứng trực tiếp NhanDienBienSo.chay() & NhanDienKhuonMat.vector_va_chat_luong() trên đường chạy thật
    class _TenorGia:
        def __init__(self, arr):
            self._a = np.asarray(arr, dtype=float)
        def __getitem__(self, i):
            return self._a[i]
        def cpu(self):
            return self
        def numpy(self):
            return self._a

    class _HopGia:
        def __init__(self, xyxy, cls_l, conf_l):
            self.xyxy = _TenorGia(xyxy)
            self.cls = cls_l
            self.conf = np.asarray(conf_l, dtype=float)
        def __len__(self):
            return len(self.cls)

    nd_gia = object.__new__(NhanDienBienSo)
    nd_gia.imgsz_bien, nd_gia.imgsz_ky_tu = 640, 320
    nd_gia._bat_clahe = True
    nd_gia._khoa_chay = __import__("threading").Lock()
    nd_gia.lop_bien = 0
    nd_gia.m_bien = lambda *a, **kw: [type("R", (), {"boxes": _HopGia([[30, 30, 210, 100]], [0], [0.92])})()]
    bang_kt = {i: c for i, c in enumerate("0123456789ABCDEFGHKLMNPSTUVXYZ")}
    nguoc_kt = {v: k for k, v in bang_kt.items()}
    hop_8 = [[10 + idx * 18, 15, 24 + idx * 18, 48] for idx in range(8)]
    cls_8 = [nguoc_kt[c] for c in "51F12345"]
    cls_khac = [nguoc_kt[c] for c in "29A99999"]
    anh_bien_thu = np.full((140, 260, 3), 45, dtype=np.uint8)

    # 8a) Biển đã hợp lệ ở lượt 1 -> KHÔNG chạy lượt 2 (so_lan_8a == 1)
    dem_ocr = {"n": 0}
    nd_gia.m_ky_tu = type("MK", (), {
        "names": bang_kt,
        "__call__": lambda self, *a, **kw: (dem_ocr.__setitem__("n", dem_ocr["n"] + 1) or [type("R", (), {"boxes": _HopGia(hop_8, cls_8, [0.62] * 8)})()]),
    })()
    kq_8a = nd_gia.chay(anh_bien_thu)
    so_lan_8a = dem_ocr["n"]

    # 8b) Biển thiếu sáng mất ký tự ở lượt 1 ("51F123"), lượt 2 CLAHE cứu thành "51F12345" có đồng thuận (conf=0.62) -> nhận
    dem_ocr["n"] = 0
    nd_gia.m_ky_tu = type("MK", (), {
        "names": bang_kt,
        "__call__": lambda self, *a, **kw: (
            dem_ocr.__setitem__("n", dem_ocr["n"] + 1)
            or [type("R", (), {"boxes": _HopGia(hop_8[:6], cls_8[:6], [0.55] * 6) if dem_ocr["n"] == 1 else _HopGia(hop_8, cls_8, [0.62] * 8)})()]
        ),
    })()
    kq_8b = nd_gia.chay(anh_bien_thu)
    so_lan_8b = dem_ocr["n"]

    # 8c) Biển bị che kín ở chiều RA (L1): lượt 1 rỗng -> cắt ngắn ngay (so_lan_8c == 1), giữ FaceID ALLOWED!
    dem_ocr["n"] = 0
    nd_gia.m_ky_tu = type("MK", (), {
        "names": bang_kt,
        "__call__": lambda self, *a, **kw: (
            dem_ocr.__setitem__("n", dem_ocr["n"] + 1)
            or [type("R", (), {"boxes": _HopGia([], [], []) if dem_ocr["n"] == 1 else _HopGia(hop_8, cls_khac, [0.85] * 8)})()]
        ),
    })()
    kq_8c = nd_gia.chay(anh_bien_thu)
    so_lan_8c = dem_ocr["n"]
    res_8c_out, _, _, _, _, face_8c_used = _evaluate_gate_decision(
        direction="OUT", reg_plate_raw="51F12345", read_plate_raw=kq_8c["bien_so"],
        has_valid_vec=True, face_sim_raw=0.75, face_threshold=35.0, is_inside=True, strict_anti_passback=True,
    )

    # 8d) Lượt 1 đọc dở dang "51F19" (không hợp lệ), lượt 2 CLAHE đọc nhầm "51F19999" (Sim_BS = 50% < 55% với "51F12345"):
    # vì chỉ có từ CLAHE (clahe_only=True), chiều RA KHÔNG chặn cứng mà chuyển sang FaceID (0,75 >= 0,35) -> ALLOWED!
    cls_51f19 = [nguoc_kt[c] for c in "51F19"]
    cls_51f19999 = [nguoc_kt[c] for c in "51F19999"]
    dem_ocr["n"] = 0
    nd_gia.m_ky_tu = type("MK", (), {
        "names": bang_kt,
        "__call__": lambda self, *a, **kw: (
            dem_ocr.__setitem__("n", dem_ocr["n"] + 1)
            or [type("R", (), {"boxes": _HopGia(hop_8[:5], cls_51f19, [0.60] * 5) if dem_ocr["n"] == 1 else _HopGia(hop_8, cls_51f19999, [0.72] * 8)})()]
        ),
    })()
    kq_8d = nd_gia.chay(anh_bien_thu)
    res_8d_out, _, _, _, _, face_8d_used = _evaluate_gate_decision(
        direction="OUT", reg_plate_raw="51F12345", read_plate_raw=kq_8d["bien_so"],
        has_valid_vec=True, face_sim_raw=0.75, face_threshold=35.0, is_inside=True, strict_anti_passback=True,
        clahe_only=bool(kq_8d["clahe_rescued"]),
    )

    # 8e) Bác bỏ kết quả CLAHE không đồng thuận (lượt 1 "51F19", lượt 2 "29A99999" conf cao 0.82 -> giữ "51F19")
    #     và bác bỏ kết quả CLAHE đồng thuận nhưng độ tin cậy thấp (conf=0.42 < 0.55 -> giữ "51F123")
    #     cũng như tôn trọng cờ tắt CLAHE (_bat_clahe=False -> chỉ gọi 1 lần)
    dem_ocr["n"] = 0
    nd_gia.m_ky_tu = type("MK", (), {
        "names": bang_kt,
        "__call__": lambda self, *a, **kw: (
            dem_ocr.__setitem__("n", dem_ocr["n"] + 1)
            or [type("R", (), {"boxes": _HopGia(hop_8[:5], cls_51f19, [0.60] * 5) if dem_ocr["n"] == 1 else _HopGia(hop_8, cls_khac, [0.82] * 8)})()]
        ),
    })()
    kq_8e_khac = nd_gia.chay(anh_bien_thu)
    so_lan_8e_khac = dem_ocr["n"]

    dem_ocr["n"] = 0
    nd_gia.m_ky_tu = type("MK", (), {
        "names": bang_kt,
        "__call__": lambda self, *a, **kw: (
            dem_ocr.__setitem__("n", dem_ocr["n"] + 1)
            or [type("R", (), {"boxes": _HopGia(hop_8[:6], cls_8[:6], [0.55] * 6) if dem_ocr["n"] == 1 else _HopGia(hop_8, cls_8, [0.42] * 8)})()]
        ),
    })()
    kq_8e_yeu = nd_gia.chay(anh_bien_thu)
    so_lan_8e_yeu = dem_ocr["n"]

    nd_gia._bat_clahe = False
    dem_ocr["n"] = 0
    kq_8e_tat = nd_gia.chay(anh_bien_thu)
    so_lan_8e_tat = dem_ocr["n"]
    nd_gia._bat_clahe = True

    # 8f) Khuôn mặt: ưu tiên chủ thể lớn nhất gần camera trước người đứng sau + cứu khung tối bằng LAB-CLAHE (và tôn trọng cờ tắt)
    km_gia = object.__new__(NhanDienKhuonMat)
    km_gia._khoa_chay = __import__("threading").Lock()
    km_gia.thoi_gian_ms = 0.0
    km_gia.chat_luong_cuoi = {}
    v_chu = np.zeros(512, dtype=np.float32); v_chu[0] = 1.0
    v_sau = np.zeros(512, dtype=np.float32); v_sau[1] = 1.0
    f_gan = type("F", (), {"bbox": [160, 80, 360, 300], "det_score": 0.78, "embedding_norm": 14.0,
                           "kps": [[210, 150], [310, 150], [275, 195], [220, 240], [300, 240]], "normed_embedding": v_chu})()
    f_xa = type("F", (), {"bbox": [20, 120, 110, 220], "det_score": 0.96, "embedding_norm": 24.0,
                          "kps": [[45, 155], [85, 155], [65, 175], [50, 195], [80, 195]], "normed_embedding": v_sau})()
    dem_km = {"n": 0}
    cu_mat_flag = getattr(cf, "BAT_CLAHE_MAT_TOI", True)
    try:
        cf.BAT_CLAHE_MAT_TOI = True
        km_gia.app = type("A", (), {"get": staticmethod(lambda _im: [f_gan, f_xa])})()
        v_chon, _ = km_gia.vector_va_chat_luong(np.full((360, 480, 3), 120, dtype=np.uint8))
        km_gia.app = type("A", (), {"get": staticmethod(lambda _im: (dem_km.__setitem__("n", dem_km["n"] + 1) or ([] if dem_km["n"] == 1 else [f_gan])))})()
        v_cuu_toi, info_toi = km_gia.vector_va_chat_luong(np.full((360, 480, 3), 28, dtype=np.uint8))
        so_lan_km_bat = dem_km["n"]
        cf.BAT_CLAHE_MAT_TOI = False
        dem_km["n"] = 0
        v_tat_toi, _ = km_gia.vector_va_chat_luong(np.full((360, 480, 3), 28, dtype=np.uint8))
        so_lan_km_tat = dem_km["n"]
    finally:
        cf.BAT_CLAHE_MAT_TOI = cu_mat_flag

    # Kiểm chứng thêm main_edge.xu_ly_su_kien chiều OUT khi cache biển cũ lệch với biển mới trên server nhưng biển đọc từ CLAHE
    me_mod._BIEN_SERVER["UID_STALE"] = "51F19999"
    luot_post_stale = []

    class _SessStale:
        def post(self, _u, json=None, timeout=None):  # noqa: A002
            luot_post_stale.append(dict(json))
            co_vec = json.get("face_embedding") is not None
            res_s, _, rsn_s, _, _, fu_s = _evaluate_gate_decision(
                direction=json.get("direction", "OUT"),
                reg_plate_raw="51F12345",
                read_plate_raw=json.get("plate_read"),
                has_valid_vec=co_vec,
                face_sim_raw=0.75 if co_vec else None,
                face_threshold=35.0,
                is_inside=True,
                strict_anti_passback=False,
                clahe_only=bool(json.get("plate_clahe_only", False)),
            )
            return _PhanHoiHTTPGia(200, {}, {"result": res_s, "face_used": fu_s, "plate_registered": "51F12345", "reason": rsn_s})

    dem_ocr["n"] = 0
    nd_gia.m_ky_tu = type("MK", (), {
        "names": bang_kt,
        "__call__": lambda self, *a, **kw: (
            dem_ocr.__setitem__("n", dem_ocr["n"] + 1)
            or [type("R", (), {"boxes": _HopGia(hop_8[:5], cls_51f19, [0.60] * 5) if dem_ocr["n"] == 1 else _HopGia(hop_8, cls_51f19999, [0.72] * 8)})()]
        ),
    })()
    km_stale = type("KMS", (), {"thoi_gian_ms": 5.0, "vector": lambda self, _f: v_chu})()
    with contextlib.redirect_stdout(_io.StringIO()):
        kq_stale_out = me_mod.xu_ly_su_kien(_SessStale(), "UID_STALE", "OUT", 2, anh_bien_thu, anh_bien_thu, nd_gia, km_stale)
    me_mod._BIEN_SERVER.pop("UID_STALE", None)

    sota_vision_ok = (
        so_lan_8a == 1 and kq_8a["dung_dinh_dang"] is True and kq_8a["clahe_rescued"] is False
        and so_lan_8b == 2 and kq_8b["bien_so"] == "51F12345" and kq_8b["dung_dinh_dang"] is True and kq_8b["clahe_rescued"] is True
        and so_lan_8c == 1 and kq_8c["dung_dinh_dang"] is False and kq_8c["clahe_rescued"] is False
        and res_8c_out == "ALLOWED" and face_8c_used is True
        and kq_8d["bien_so"] == "51F19999" and kq_8d["clahe_rescued"] is True
        and res_8d_out == "ALLOWED" and face_8d_used is True
        and len(luot_post_stale) == 2
        and all(p.get("plate_clahe_only") is True for p in luot_post_stale)
        and kq_stale_out.get("result") == "ALLOWED" and kq_stale_out.get("face_used") is True
        and so_lan_8e_khac == 2 and kq_8e_khac["bien_so"] == "51F19" and kq_8e_khac["clahe_rescued"] is False
        and so_lan_8e_yeu == 2 and kq_8e_yeu["bien_so"] == "51F123" and kq_8e_yeu["clahe_rescued"] is False
        and so_lan_8e_tat == 1 and kq_8e_tat["clahe_rescued"] is False
        and v_chon is not None and float(v_chon[0]) == 1.0
        and v_cuu_toi is not None and so_lan_km_bat == 2 and info_toi.get("clahe_rescued") is True
        and v_tat_toi is None and so_lan_km_tat == 1
    )
    ket_qua.append(("V-08", "Kiểm chứng đường chạy thật LAB-CLAHE có điều kiện (chống biển ảo L1) & chọn mặt tiền cảnh FIQA", sota_vision_ok))

    return ket_qua


# ===================================================================== 2. ĐỊNH LUẬT AMDAHL & CACHING (LEC 3.2)
def mo_hinh_hieu_nang_lec32():
    """Đánh giá tác động của Concurrency (Amdahl & Task-DAG), Speculation và Caching trên đường găng trạm biên."""
    # Thông số cơ sở từ số đo thực tế trên Pi 4 trong báo cáo giữa kỳ (ms):
    t_chup = 16.0          # V4L2 retrieve giải mã 1 khung MJPEG
    t_bien_v1 = 98.0       # YOLO26n phát hiện biển (imgsz=640)
    t_kytu_v1 = 115.0      # YOLOv10n đọc ký tự bản V1 (imgsz=640)
    t_kytu_v2 = 46.0       # YOLOv10n đọc ký tự bản V2 khi thu gọn imgsz=320 trên vùng biển cắt nhỏ
    t_mat = 175.0          # InsightFace buffalo_sc (320x320)
    t_hau_ky = 4.0         # Xếp dòng 81 góc + kiểm chứng thẻ khung + điều khiển GPIO PWM
    t_mang_warm = 185.0    # HTTPS Keep-Alive + Neon PG warm 2-RTT tại sin1
    t_mang_cold = 935.0    # Khi không có giữ ấm kết nối (+750 ms đánh thức DB/TLS)

    # Phân rã đồ thị tác vụ (Task-DAG) ở làn vào bản V2 (cần cả nhánh Biển số 144 ms và nhánh Khuôn mặt 175 ms):
    t_tuan_tu = t_chup + t_hau_ky
    t_nhanh_bien_v2 = t_bien_v1 + t_kytu_v2
    t_song_song_v2 = t_nhanh_bien_v2 + t_mat
    tong_1_luong_v2 = t_tuan_tu + t_song_song_v2   # 20 + 144 + 175 = 339 ms
    f = t_song_song_v2 / tong_1_luong_v2           # 319 / 339 = 94.1%

    bang_amdahl = []

    import hashlib

    def _don_vi_c_nha_gil(so_vong):
        # Hàm băm C chuẩn (OpenSSL/stdlib) nhả hoàn toàn Python GIL và chạy đúng 1 luồng phần cứng/tác vụ
        return hashlib.pbkdf2_hmac("sha256", b"nhaxe_it_c302_amdahl", b"bcm2711", so_vong)

    so_hat = 12
    vong_moi_hat = 18000
    vong_tuan_tu = int(round(so_hat * vong_moi_hat * (1.0 - f) / f))  # đúng tỷ lệ (1 - f) : f = 5.9% : 94.1%
    # Làm ấm xung nhịp CPU (DVFS / Turbo Boost) ~120 ms trước khi đo p = 1 để không méo tỷ số S(p) = T(1)/T(p)
    for _ in range(8):
        _don_vi_c_nha_gil(vong_moi_hat)

    # Mô hình đồ thị 2 nhánh không đối xứng (ALPR = 144 ms, Face = 175 ms) trên 4 nhân Cortex-A72:
    # Trần tăng tốc Task-DAG bị chặn bởi nhánh dài nhất: T_min = 20 + max(144, 175) = 195 ms -> S_DAG_max = 339 / 195 = 1.74x
    do_tre_theo_p = {
        1: tong_1_luong_v2,                                     # 339 ms (chạy nối tiếp trên 1 luồng)
        2: t_tuan_tu + max(t_nhanh_bien_v2, t_mat) * 1.11,      # ~214 ms (2 nhánh chạy 1 luồng/mô hình)
        3: t_tuan_tu + max(t_nhanh_bien_v2, t_mat) * 1.04,      # ~202 ms (cấp thêm luồng cho nhánh dài hơn)
        4: t_tuan_tu + max(t_nhanh_bien_v2, t_mat),             # 195 ms (2+2 luồng vừa khít 4 nhân Cortex-A72)
    }

    dt_theo_p = {}
    # Đo theo thứ tự ngược p = 4 -> 3 -> 2 -> 1 để trên laptop CPU lai (P-core/E-core) bộ lập lịch OS
    # đã đưa tiến trình lên cụm nhân hiệu năng cao ổn định trước khi đo mốc cơ sở p = 1.
    for p in (4, 3, 2, 1):
        mau_dt = []
        with ThreadPoolExecutor(max_workers=p) as ex:
            list(ex.map(_don_vi_c_nha_gil, [4000] * p))
            for _ in range(5):
                t_bd = time.perf_counter()
                _don_vi_c_nha_gil(vong_tuan_tu)                     # phần tuần tự (1 - f)
                list(ex.map(_don_vi_c_nha_gil, [vong_moi_hat] * so_hat))  # phần song song f chia trên p luồng
                mau_dt.append(max(1e-6, time.perf_counter() - t_bd))
        dt_theo_p[p] = min(mau_dt)                              # thời gian thuần ít nhiễu lập lịch nhất của p luồng

    t_p1 = dt_theo_p[1]
    for p in (1, 2, 3, 4):
        amdahl_dong_nhat = 1.0 / ((1.0 - f) + f / p)
        do_tre_cong = do_tre_theo_p[p]
        s_dag = tong_1_luong_v2 / do_tre_cong
        thuc_do_cpu = 1.0 if p == 1 else (t_p1 / dt_theo_p[p])
        bang_amdahl.append((p, f * 100.0, amdahl_dong_nhat, s_dag, thuc_do_cpu, do_tre_cong))

    # So sánh độ trễ quyết định (Decision Latency) và 2 chỉ số Thông năng:
    # - Thông năng xử lý máy tính = 60_000 / L_decision (lượt quyết định/phút)
    # - Thông năng làn vật lý = 60 / (L_decision_s + T_giu_barrier), với T_giu_barrier = BARRIER_MO_GIAY = 5,0 s (config.py)
    t_co_khi_s = float(getattr(cf, "BARRIER_MO_GIAY", 5.0))
    so_sanh_luong = [
        ("V1 – Làn vào tuần tự (OCR 640) + CSDL nguội", t_chup + t_bien_v1 + t_kytu_v1 + t_mat + t_hau_ky + t_mang_cold),
        ("V1 – Làn vào tuần tự (OCR 640) + Giữ ấm CSDL", t_chup + t_bien_v1 + t_kytu_v1 + t_mat + t_hau_ky + t_mang_warm),
        ("V2 – Song song 2+2 nhân + OCR 320 + Giữ ấm CSDL", t_chup + max(t_nhanh_bien_v2, t_mat) + t_hau_ky + t_mang_warm),
        ("V2 – Biển rõ + Trúng Đọc trước suy đoán (Speculation Hit)", t_chup + t_hau_ky + t_mang_warm),
        ("V2 – Xác thực Cục bộ từ Edge Cache (Offline / Local-First)", t_chup + t_nhanh_bien_v2 + t_hau_ky),
    ]

    # Mô hình toán học Đọc trước suy đoán trên luồng chính biển số ALPR_PRIMARY (Lecture 3.2 slide 18):
    # L_eff = C_hit + Pr(miss) * C_miss_penalty
    # - Chế độ Online: trúng bộ đệm đọc trước chỉ tốn chụp kiểm chứng + gọi Cloud ấm (C_hit = 16 + 4 + 185 = 205 ms);
    #                  trượt bộ đệm phải chạy thêm nhánh YOLO biển số + OCR (C_miss_penalty = 98 + 46 = 144 ms -> 349 ms).
    #   (Nếu biển bị che như kịch bản L1, nhánh dự phòng FACE_BACKUP cộng thêm ~175 ms trích xuất buffalo_sc -> ~524 ms).
    # - Chế độ Offline (Edge Cache): C_hit_local = 20 ms, C_miss_penalty = 144 ms -> từ 164 ms giảm về 20 ms.
    c_hit_online = t_chup + t_hau_ky + t_mang_warm     # 205.0 ms (khớp chính xác dòng Speculation Hit ở Bảng 3)
    c_hit_offline = t_chup + t_hau_ky                  # 20.0 ms
    c_miss_alpr = t_nhanh_bien_v2                      # 144.0 ms
    bang_cache = []
    for p_hit in (0.0, 0.5, 0.7, 0.85, 1.0):
        p_miss = 1.0 - p_hit
        l_online = c_hit_online + p_miss * c_miss_alpr
        l_offline = c_hit_offline + p_miss * c_miss_alpr
        bang_cache.append((p_hit * 100.0, p_miss * 100.0, l_online, l_offline, 60.0 / (l_online / 1000.0 + t_co_khi_s)))

    return bang_amdahl, so_sanh_luong, bang_cache, t_co_khi_s


# ===================================================================== 3. ĐỐI SÁNH CHỊU LỖI M1 (V1) vs M2 (V2) (LEC 4)
def mo_phong_chiu_loi_m1_vs_m2():
    """Mô hình giải tích tham số hóa trực tiếp từ hằng số mã nguồn trên cửa sổ T = 3600 giây (1 giờ):
      - Hệ thống M1 (Release V1 ban đầu: chưa dư thừa chéo 2 camera, mất mạng = ngừng phục vụ,
        mở lại camera chờ cứng 3,0s, tiến trình crash chờ người vận hành mở lại ~45s).
      - Hệ thống M2 (Release V2 nâng cấp: dư thừa không gian 2 camera, chuyển mạch Edge Cache ETag,
        hot-reconnect camera 0,4s, systemd RestartSec=2s + nạp mô hình ~11,5s).
    Hợp các khoảng ngừng chồng lấp (interval union) đúng chuẩn calculate_availability.py."""
    T = 3600.0  # 1 giờ vận hành chuẩn hóa

    # Lịch 6 sự kiện lỗi đại diện đủ 6 nguồn lỗi của Lecture 4 (slide 5), TTR tính từ tham số thực của code:
    # - Sự kiện 4 (2 webcam reset): T_phát_hiện (2,0s) + T_quét_TB (0,25s) + CAMERA_THU_LAI (2,0s) + phơi_sáng (0,4s vs 3,0s) + USB (0,25s) = 4,9s vs 7,5s
    # - Sự kiện 5 (SIGKILL): systemd RestartSec (2,0s) + nạp Python/NCNN/ONNX & chạy mồi (~11,5s thực đo L7) = 13,5s vs 45,0s mở tay
    lich_loi = [
        (300,  "1. Software (ngoại lệ mô hình biển số ở 1 khung nhiễu)",
         12.0, 0.0,  "MASKED_FAULT: bắt ngoại lệ, chuyển sang FaceID trong cùng lượt (TTR = 0s)"),
        (900,  "2. Hardware – lỏng cáp 1 webcam biển số trong 40s",
         45.5, 0.0,  "MASKED_FAULT: CameraDuPhong lấy khung từ webcam mặt còn sống (TTR = 0s)"),
        (1500, "3. Network/Link – đứt kết nối Internet tới Cloud 120s",
         120.0, 0.0, "MASKED_FAULT: Edge Cache ETag duyệt cục bộ + xếp offline_queue.db (TTR = 0s)"),
        (2200, "4. Environment – sụt áp USB làm cả 2 webcam reset ngắn",
         7.5,  4.9,  "FAILURE tự hồi phục: phát hiện 2,0s + chờ thử lại 2,0s + mở nóng 0,4s + USB 0,5s = 4,9s"),
        (2800, "5. Operations – tiến trình bị kill bất ngờ (SIGKILL)",
         45.0, 13.5, "FAILURE tự hồi phục: systemd RestartSec=2,0s + nạp mô hình AI & chạy mồi ~11,5s = 13,5s"),
        (3300, "6. Design/Config – thẻ báo mất quẹt tại cổng lúc đang mất mạng",
         0.0,  0.0,  "An toàn: V2 chặn ngay nhờ đồng bộ trạng thái locked/thu hồi xuống Edge Cache"),
    ]

    def _tinh_he_thong(idx_ttr):
        khoang_tho = []
        so_masked = 0
        for ts, _, ttr_m1, ttr_m2, _ in lich_loi:
            ttr = ttr_m1 if idx_ttr == 1 else ttr_m2
            if ttr > 0:
                b, e = max(0.0, float(ts)), min(T, float(ts) + float(ttr))
                if e > b:
                    khoang_tho.append((b, e))
            elif ttr_m1 > 0 and idx_ttr == 2:
                so_masked += 1

        # Hợp các khoảng ngừng chồng lấp (interval union) để ΣTTR không bao giờ vượt quá T
        hop = []
        for b, e in sorted(khoang_tho):
            if hop and b <= hop[-1][1]:
                hop[-1][1] = max(hop[-1][1], e)
            else:
                hop.append([b, e])

        n = len(hop)
        s_ttr = sum(e - b for b, e in hop)
        s_ttf = max(0.0, T - s_ttr)
        av = s_ttf / T
        mttr = s_ttr / n if n else 0.0
        mttf = s_ttf / n if n else s_ttf
        mtbf = mttf + mttr
        nines = math.inf if av >= 1.0 else -math.log10(1.0 - av)
        return {
            "T": T, "N": n, "masked": so_masked,
            "S_TTF": s_ttf, "S_TTR": s_ttr,
            "MTTF": mttf, "MTTR": mttr, "MTBF": mtbf,
            "A_pct": av * 100.0, "nines": nines,
        }

    return lich_loi, _tinh_he_thong(1), _tinh_he_thong(2)


def tao_bao_cao_markdown():
    hop_dong = kiem_thu_hop_dong_v_model()
    bang_amdahl, so_sanh_luong, bang_cache, t_co_khi_s = mo_hinh_hieu_nang_lec32()
    lich_loi, m1, m2 = mo_phong_chiu_loi_m1_vs_m2()

    ra = [
        "# Báo Cáo Kiểm Chứng Tự Động & Đối Sánh Phiên Bản V1 vs V2",
        "",
        "## 1. Kết quả Đồng kiểm chứng Hợp đồng Hệ thống (V-Model – Lecture 2 & 3.1)",
        "",
        "| Mã bài đo | Hạng mục kiểm chứng | Trạng thái |",
        "|---|---|---|",
    ]
    for ma, mo_ta, ok in hop_dong:
        nhan_tt = "BỎ QUA (SKIP)" if ok is None else ("ĐẠT (PASS)" if ok else "LỖI (FAIL)")
        ra.append(f"| `{ma}` | {mo_ta} | **{nhan_tt}** |")

    ra += [
        "",
        "## 2. Phân tích Tăng tốc Đa nhân: Trần Lý thuyết Amdahl vs Trần Đồ thị Tác vụ (Task-DAG – Lecture 3.2)",
        "",
        "> Ghi chú: Tác vụ AI cục bộ ở làn vào V2 gồm 2 nhánh song song không đối xứng (`ALPR = 144 ms`, `FaceID = 175 ms`) và phần tuần tự `20 ms` (`f = 94,1%`). Trần Amdahl đồng nhất giả định chia nhỏ vô hạn, còn trần Task-DAG thực tế bị chặn bởi nhánh dài nhất `175 ms` (`S_DAG_max = 339 / 195 = 1,74x`).",
        "",
        "| Số luồng CPU (p) | Tỷ lệ song song f (%) | Trần Amdahl đồng nhất S(p) | Tăng tốc Task-DAG S_DAG(p) | Tăng tốc vi nhân CPU đo thực tế | Độ trễ AI cục bộ V2 (ms) |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for p, f_pct, s_am, s_dag, s_td, dt_ms in bang_amdahl:
        ra.append(f"| {p} | {f_pct:.1f}% | {s_am:.2f}x | **{s_dag:.2f}x** | {s_td:.2f}x | {dt_ms:.0f} ms |")

    ra += [
        "",
        "## 3. Đối sánh Độ trễ Quyết định & Thông năng Xử lý vs Làn Vật lý (Lecture 3.2)",
        "",
        f"| Cấu hình vận hành | Độ trễ quyết định (ms) | Thông năng xử lý máy tính (lượt/phút) | Chu kỳ làn gồm BARRIER_MO_GIAY={t_co_khi_s:.1f}s (s) | Thông năng làn tuần tự (xe/phút) |",
        "|---|---:|---:|---:|---:|",
    ]
    for ten, ms in so_sanh_luong:
        tput_cpu = 60000.0 / ms
        chu_ky_lan_s = ms / 1000.0 + t_co_khi_s
        tput_lan = 60.0 / chu_ky_lan_s
        ra.append(f"| {ten} | **{ms:.0f} ms** | {tput_cpu:.1f} | {chu_ky_lan_s:.2f} s | **{tput_lan:.1f}** |")

    ra += [
        "",
        "## 4. Mô hình Toán học Đọc trước trên Luồng Biển số Chính (ALPR_PRIMARY): L_eff = C_hit + Pr(miss) × C_miss",
        "",
        "> Ghi chú: Bảng áp dụng cho luồng biển số chính (`ALPR_PRIMARY`). Khi biển bị che (`L1`) ở lượt đã có `bien_goi_y`, nhánh dự phòng `FACE_BACKUP` cộng thêm `175 ms` trích xuất `buffalo_sc` (`~524 ms` tổng, vẫn nhỏ hơn rất nhiều ngưỡng `S-11 = 1500 ms`).",
        "",
        "| Tỷ lệ trúng Speculation (%) | Xác suất trượt Pr(miss) (%) | L_eff chế độ Online (ms) | L_eff chế độ Offline Cache (ms) | Thông năng làn Online (xe/phút) |",
        "|---:|---:|---:|---:|---:|",
    ]
    for p_hit, p_miss, l_on, l_off, tput in bang_cache:
        ra.append(f"| {p_hit:.0f}% | {p_miss:.0f}% | **{l_on:.1f} ms** | {l_off:.1f} ms | {tput:.1f} |")

    ra += [
        "",
        "## 5. Mô hình Giải tích Độ tin cậy & Chịu lỗi M1 (Release V1) vs M2 (Release V2) (Lecture 4)",
        "",
        "### 5.1 Lịch 6 nguồn lỗi chuẩn hóa trên cửa sổ T = 3600 s (tham số TTR trích xuất từ hằng số mã nguồn)",
        "",
        "| Thời điểm (s) | Nguồn lỗi (Lecture 4) | TTR trên M1 (V1) | TTR trên M2 (V2) | Cơ chế xử lý trên bản V2 |",
        "|---:|---|---:|---:|---|",
    ]
    for ts, ten, t1, t2, co_che in lich_loi:
        ra.append(f"| {ts} | {ten} | {t1:.1f} s | **{t2:.1f} s** | {co_che} |")

    ra += [
        "",
        "### 5.2 Bảng tổng hợp MTTF, MTTR và Availability (mô hình giải tích tham số hóa)",
        "",
        "| Chỉ số đo lường | Hệ thống M1 (Release V1) | Hệ thống M2 (Release V2) | Mức cải thiện V1 → V2 |",
        "|---|---:|---:|---|",
        f"| Tổng thời gian cửa sổ phân tích `T` | {m1['T']:.0f} s | {m2['T']:.0f} s | Cùng lịch tiêm 6 nguồn lỗi |",
        f"| Số lần ngừng phục vụ `N` (`FAILURE`) | {m1['N']} lần | **{m2['N']} lần** | Giảm {m1['N'] - m2['N']} lần ngừng nhờ che giấu lỗi |",
        f"| Số lỗi được che giấu thành công (`MASKED_FAULT`) | {m1['masked']} lần | **{m2['masked']} lần** | Xe vẫn qua cổng bình thường (`TTR = 0`) |",
        f"| Tổng thời gian chạy tốt `ΣTTF` | {m1['S_TTF']:.1f} s | **{m2['S_TTF']:.1f} s** | +{m2['S_TTF'] - m1['S_TTF']:.1f} s phục vụ |",
        f"| Tổng thời gian ngừng `ΣTTR` | {m1['S_TTR']:.1f} s | **{m2['S_TTR']:.1f} s** | Giảm {(1 - m2['S_TTR'] / m1['S_TTR']) * 100:.1f}% thời gian chết |",
        f"| `MTTF = ΣTTF / N` | {m1['MTTF']:.1f} s | **{m2['MTTF']:.1f} s** | Tăng gấp {m2['MTTF'] / m1['MTTF']:.2f} lần |",
        f"| `MTTR = ΣTTR / N` | {m1['MTTR']:.1f} s | **{m2['MTTR']:.1f} s** | Khôi phục nhanh gấp {m1['MTTR'] / m2['MTTR']:.1f} lần |",
        f"| **Availability = MTTF / (MTTF + MTTR)** | **{m1['A_pct']:.4f}%** | **{m2['A_pct']:.4f}%** | **+{m2['A_pct'] - m1['A_pct']:.4f} điểm %** |",
        f"| Số chữ số 9 (`Nines = -log10(1 - A)`) | {m1['nines']:.2f} nines | **{m2['nines']:.2f} nines** | Tăng +{m2['nines'] - m1['nines']:.2f} nines dưới cùng lịch lỗi |",
    ]
    return hop_dong, "\n".join(ra) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Testbench tự động kiểm chứng & đối sánh V1 vs V2")
    ap.add_argument("--md", default="", help="Xuất báo cáo đối sánh ra tệp Markdown (đưa vào Chương 5)")
    a = ap.parse_args()

    hop_dong, van_ban = tao_bao_cao_markdown()
    print(van_ban)
    if a.md:
        with open(a.md, "w", encoding="utf-8") as fp:
            fp.write(van_ban)
        print(f"-> Đã ghi báo cáo đối sánh V1 vs V2 vào: {a.md}")

    that_bai = [ma for ma, _, ok in hop_dong if ok is False]
    if that_bai:
        raise SystemExit(f"Kiểm chứng thất bại ở các mục: {', '.join(that_bai)}")


if __name__ == "__main__":
    main()
