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
from khuon_mat import sim_km
from nhan_dien_bien_so import hau_ky, dung_dinh_dang, sim_bs, tach_dong

# Bổ sung đường dẫn backend để đối chứng chéo công thức giữa Edge và Cloud
_THU_MUC_GOC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _THU_MUC_GOC not in sys.path:
    sys.path.insert(0, _THU_MUC_GOC)


def _nap_ham_bien_backend():
    """Nạp trực tiếp các hàm kiểm định biển số và bảng quyết định cổng từ backend/app.py.
    Trên Raspberry Pi (môi trường nhaxe_env không cài psycopg2/fastapi của Cloud), trích xuất đúng
    cây cú pháp AST của các hàm thuần Python trong backend/app.py để kiểm chứng thực chất mã nguồn."""
    try:
        from backend.app import _plate_similarity_pct, _is_valid_vn_plate, _evaluate_gate_decision
        return _plate_similarity_pct, _is_valid_vn_plate, _evaluate_gate_decision
    except ModuleNotFoundError:
        import ast
        from typing import Optional
        tep_app = os.path.join(_THU_MUC_GOC, "backend", "app.py")
        with open(tep_app, encoding="utf-8") as fp:
            cay = ast.parse(fp.read(), filename=tep_app)
        ten_ham = {
            "_normalize_plate",
            "_is_valid_vn_plate",
            "_levenshtein",
            "_plate_similarity_pct",
            "_evaluate_gate_decision",
        }
        chon = [node for node in cay.body if isinstance(node, ast.FunctionDef) and node.name in ten_ham]
        mod = ast.Module(body=chon, type_ignores=[])
        ast.fix_missing_locations(mod)
        khong_gian = {"Optional": Optional, "math": math, "PLATE_CONFLICT_PCT": 55.0}
        exec(compile(mod, tep_app, "exec"), khong_gian)  # noqa: S102 – chỉ nạp hàm thuần từ backend/app.py nội bộ
        return (
            khong_gian["_plate_similarity_pct"],
            khong_gian["_is_valid_vn_plate"],
            khong_gian["_evaluate_gate_decision"],
        )


# ===================================================================== 1. KIỂM THỬ HỢP ĐỒNG V-MODEL
def kiem_thu_hop_dong_v_model():
    """Kiểm chứng tự động các hợp đồng cốt lõi giữa Edge và Backend theo ma trận V-Model."""
    _plate_similarity_pct, _is_valid_vn_plate, _evaluate_gate_decision = _nap_ham_bien_backend()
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
    cache_ok = (
        kq_khoa["result"] == "DENIED" and "khóa" in kq_khoa["reason"]
        and kq_mat_dp["result"] == "ALLOWED" and kq_mat_dp["auth"] == "OFFLINE_CACHE"
        and kq_thu_hoi["result"] == "DENIED"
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
        ra.append(f"| `{ma}` | {mo_ta} | **{'ĐẠT (PASS)' if ok else 'LỖI (FAIL)'}** |")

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

    that_bai = [ma for ma, _, ok in hop_dong if not ok]
    if that_bai:
        raise SystemExit(f"Kiểm chứng thất bại ở các mục: {', '.join(that_bai)}")


if __name__ == "__main__":
    main()
