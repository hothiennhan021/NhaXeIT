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
    """Nạp trực tiếp hàm _plate_similarity_pct từ backend/app.py.
    Trên Raspberry Pi (môi trường nhaxe_env không cài psycopg2/fastapi của Cloud), trích xuất đúng
    cây cú pháp AST của 3 hàm thuần Python trong backend/app.py để kiểm chứng thực chất mã nguồn."""
    try:
        from backend.app import _plate_similarity_pct
        return _plate_similarity_pct
    except ModuleNotFoundError:
        import ast
        tep_app = os.path.join(_THU_MUC_GOC, "backend", "app.py")
        with open(tep_app, encoding="utf-8") as fp:
            cay = ast.parse(fp.read(), filename=tep_app)
        chon = [
            node for node in cay.body
            if isinstance(node, ast.FunctionDef)
            and node.name in ("_normalize_plate", "_levenshtein", "_plate_similarity_pct")
        ]
        mod = ast.Module(body=chon, type_ignores=[])
        ast.fix_missing_locations(mod)
        from typing import Optional
        khong_gian = {"Optional": Optional}
        exec(compile(mod, tep_app, "exec"), khong_gian)  # noqa: S102 – chỉ nạp 3 hàm từ backend/app.py nội bộ
        return khong_gian["_plate_similarity_pct"]


# ===================================================================== 1. KIỂM THỬ HỢP ĐỒNG V-MODEL
def kiem_thu_hop_dong_v_model():
    """Kiểm chứng tự động các hợp đồng cốt lõi giữa Edge và Backend theo ma trận V-Model."""
    _plate_similarity_pct = _nap_ham_bien_backend()
    import main_edge as me

    ket_qua = []

    # Kịch bản T1: Đồng nhất công thức Levenshtein giữa Edge độc lập, Edge-Server và Backend Cloud
    cap_bien = [
        ("59P112345", "59P112345", True),     # khớp tuyệt đối 100%
        ("59P112345", "59P112346", True),     # che/nhầm 1 ký tự: 8/9 = 88.89% >= 85% -> CHO QUA
        ("59P112345", "59P112999", False),    # lệch 3 ký tự: 6/9 = 66.67% < 85% -> chuyển FaceID
        ("29AB75341", "29AB7534", True),      # mất 1 ký tự cuối: 8/9 = 88.89% >= 85%
    ]
    dong_nhat_ok = True
    for dk, doc, ky_vong_dat in cap_bien:
        s_cloud = _plate_similarity_pct(dk, doc)
        s_edge_sv = me.ty_le_bien(dk, doc)
        s_edge_local = round(sim_bs(dk, doc) * 100.0, 2)
        khop_ba_noi = (s_cloud == s_edge_sv == s_edge_local) and ((s_cloud >= 85.0) == ky_vong_dat)
        dong_nhat_ok = dong_nhat_ok and khop_ba_noi
    ket_qua.append(("V-01", "Đồng nhất độ đo Levenshtein (Backend = Edge Server = Edge Local)", dong_nhat_ok))

    # Kịch bản T2: Hậu kỳ ký tự theo vị trí & tách dòng nghiêng 25 độ (81 góc ma trận hóa)
    goc_nghieng = math.radians(25)
    # Dựng 2 dòng ký tự giả lập (4 ký tự trên + 5 ký tự dưới) bị xoay 25 độ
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

    # Kịch bản T4: Quyết định Offline từ bộ nhớ đệm đồng bộ ETag (chặn thẻ khóa, cho qua bằng mặt dự phòng)
    me_mod = me
    v_goc_arr = v_goc
    v_cung_arr = v_cung_nguoi

    class _MoHinhMatGia:
        thoi_gian_ms = 12.0

        @staticmethod
        def vector(_anh):
            return v_cung_arr

    class _TramGia:
        _khoa_cache_sv = __import__("threading").Lock()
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
        ai = type("AI", (), {"km": _MoHinhMatGia(), "nap_lai_cu_dan": lambda self: None, "cu_dan": {}, "mau": {}})()

    from tram import Tram
    kq_khoa = Tram.quyet_dinh_cuc_bo(_TramGia, "CC33DD44", {"plate": "59X199999", "face_vec": None, "anh_mat": None})
    kq_mat_dp = Tram.quyet_dinh_cuc_bo(_TramGia, "AA11BB22", {"plate": "00XX00000", "face_vec": None, "anh_mat": True})
    cache_ok = (kq_khoa["result"] == "DENIED" and "khóa" in kq_khoa["reason"]
                and kq_mat_dp["result"] == "ALLOWED" and kq_mat_dp["auth"] == "OFFLINE_CACHE")
    ket_qua.append(("V-04", "Xác thực Offline qua Edge Cache: chặn thẻ bị khóa & duyệt FaceID dự phòng", cache_ok))

    return ket_qua


# ===================================================================== 2. ĐỊNH LUẬT AMDAHL & CACHING (LEC 3.2)
def mo_hinh_hieu_nang_lec32():
    """Đánh giá tác động của Concurrency (Amdahl), Speculation và Caching trên đường găng trạm biên."""
    # Thông số cơ sở từ số đo thực tế trên Pi 4 trong báo cáo giữa kỳ (ms):
    t_chup = 16.0          # V4L2 retrieve giải mã 1 khung MJPEG
    t_bien_v1 = 98.0       # YOLO26n phát hiện biển (imgsz=640)
    t_kytu_v1 = 115.0      # YOLOv10n đọc ký tự bản V1 (imgsz=640)
    t_kytu_v2 = 46.0       # YOLOv10n đọc ký tự bản V2 khi thu gọn imgsz=320 trên vùng biển cắt nhỏ
    t_mat = 175.0          # InsightFace buffalo_sc (320x320)
    t_hau_ky = 4.0         # Xếp dòng 81 góc + sửa lỗi vị trí + GPIO PWM
    t_mang_warm = 185.0    # HTTPS Keep-Alive + Neon PG warm 2-RTT tại sin1
    t_mang_cold = 935.0    # Khi không có giữ ấm kết nối (+750 ms đánh thức DB/TLS)

    # Tỷ lệ phần song song hóa được ở làn vào (gồm nhận diện biển + khuôn mặt) trên tổng thời gian cục bộ:
    t_tuan_tu = t_chup + t_hau_ky
    t_song_song_v1 = t_bien_v1 + t_kytu_v1 + t_mat
    tong_1_nhan = t_tuan_tu + t_song_song_v1
    f = t_song_song_v1 / tong_1_nhan

    bang_amdahl = []
    # Đo kiểm thực tế cơ chế điều phối đa luồng với tải CPU tương đương tỷ lệ f
    def _tai_cpu(so_vong):
        x = np.linspace(0.1, 1.0, 4096)
        for _ in range(so_vong):
            x = np.sin(x) * np.cos(x) + 0.5
        return float(x[0])

    vong_don = 180
    t0 = time.perf_counter()
    for _ in range(4):
        _tai_cpu(vong_don)
    nen_1 = max(1e-6, time.perf_counter() - t0)

    for p in (1, 2, 3, 4):
        ly_thuyet = 1.0 / ((1.0 - f) + f / p)
        with ThreadPoolExecutor(max_workers=p) as ex:
            t_bd = time.perf_counter()
            list(ex.map(_tai_cpu, [vong_don] * 4))
            thuc_do_cpu = nen_1 / max(1e-6, time.perf_counter() - t_bd)
        do_tre_cong = t_tuan_tu + (t_song_song_v1 / p if p == 1 else max(t_bien_v1 + t_kytu_v2, t_mat) / min(p / 2, 1.0))
        if p == 1:
            do_tre_cong = tong_1_nhan
        elif p == 2:
            do_tre_cong = t_tuan_tu + max(t_bien_v1 + t_kytu_v1, t_mat)
        elif p == 3:
            do_tre_cong = t_tuan_tu + max(t_bien_v1 + t_kytu_v2, t_mat) * 1.08
        else:
            do_tre_cong = t_tuan_tu + max(t_bien_v1 + t_kytu_v2, t_mat)
        bang_amdahl.append((p, f * 100.0, ly_thuyet, thuc_do_cpu, do_tre_cong))

    # So sánh độ trễ đầu-cuối (End-to-End Latency) và Thông năng (Throughput = 60_000 / L_occupied)
    so_sanh_luong = [
        ("V1 – Làn vào tuần tự + DB nguội (Cold)", t_chup + t_bien_v1 + t_kytu_v1 + t_mat + t_hau_ky + t_mang_cold),
        ("V1 – Làn vào tuần tự + Giữ ấm DB", t_chup + t_bien_v1 + t_kytu_v1 + t_mat + t_hau_ky + t_mang_warm),
        ("V2 – Song song 2+2 nhân + OCR 320 + Giữ ấm DB", t_chup + max(t_bien_v1 + t_kytu_v2, t_mat) + t_hau_ky + t_mang_warm),
        ("V2 – Biển rõ (bỏ qua mặt) + Đọc trước suy đoán (Speculation Hit)", t_chup + t_hau_ky + t_mang_warm),
        ("V2 – Xác thực Cục bộ từ Edge Cache (Offline / Local-First)", t_chup + t_bien_v1 + t_kytu_v2 + t_hau_ky),
    ]

    # Mô hình toán học Caching (Lecture 3.2 slide 18): L = C_cache + Pr(miss) * C_remote
    c_cache = t_chup + t_hau_ky                    # trúng bộ đệm đọc trước + cache biên (~20 ms)
    c_remote = t_bien_v1 + t_kytu_v2 + t_mang_warm # trượt bộ đệm phải đọc YOLO + hỏi Cloud (~329 ms)
    bang_cache = []
    for p_hit in (0.0, 0.5, 0.7, 0.85, 0.95):
        p_miss = 1.0 - p_hit
        l_eff = c_cache + p_miss * c_remote
        bang_cache.append((p_hit * 100.0, p_miss * 100.0, l_eff, 60000.0 / (l_eff + 1200.0)))

    return bang_amdahl, so_sanh_luong, bang_cache


# ===================================================================== 3. ĐỐI SÁNH CHỊU LỖI M1 (V1) vs M2 (V2) (LEC 4)
def mo_phong_chiu_loi_m1_vs_m2():
    """Áp cùng một lịch tiêm 6 nguồn lỗi trong phiên T = 3600 giây (1 giờ) lên:
      - Hệ thống M1 (Release V1 ban đầu: chưa dư thừa chéo 2 camera, mất mạng = ngừng phục vụ,
        mở lại camera chờ cứng 3.0s, tiến trình crash phải khởi động tay ~45s).
      - Hệ thống M2 (Release V2 nâng cấp: dư thừa không gian 2 camera, chuyển mạch Edge Cache ETag,
        hot-reconnect camera 0.4s, systemd + watchdog tự phục hồi tiến trình).
    Tính đúng công thức trên bảng trắng của TS. Nguyễn Minh Sơn: TTF, TTR, MTTF, MTTR, Availability, số 9."""
    T = 3600.0  # 1 giờ vận hành chuẩn hóa

    # Lịch 6 sự kiện lỗi đại diện đủ 6 nguồn lỗi của Lecture 4 (slide 5):
    # (thời điểm xảy ra, tên nguồn lỗi, TTR trên M1 [giây], TTR trên M2 [giây], ghi chú cơ chế V2)
    lich_loi = [
        (300,  "1. Software (ngoại lệ mô hình biển số ở 1 khung nhiễu)",
         12.0, 0.0,  "MASKED_FAULT: bắt ngoại lệ, chuyển sang FaceID trong cùng lượt (TTR = 0s)"),
        (900,  "2. Hardware – lỏng cáp 1 webcam biển số trong 40s",
         45.5, 0.0,  "MASKED_FAULT: CameraDuPhong lấy khung từ webcam mặt còn sống (TTR = 0s)"),
        (1500, "3. Network/Link – đứt kết nối Internet tới Cloud 120s",
         120.0, 0.0, "MASKED_FAULT: Edge Cache ETag duyệt cục bộ + xếp offline_queue.db (TTR = 0s)"),
        (2200, "4. Environment – sụt áp USB làm cả 2 webcam reset ngắn",
         7.5,  2.4,  "FAILURE tự hồi phục: hot-reconnect giảm chờ phơi sáng 3.0s -> 0.4s"),
        (2800, "5. Operations – tiến trình bị kill bất ngờ (SIGKILL)",
         45.0, 4.2,  "FAILURE tự hồi phục: systemd RestartSec=2s + nạp mô hình tự động"),
        (3300, "6. Design/Config – thẻ báo mất quẹt tại cổng lúc đang mất mạng",
         0.0,  0.0,  "An toàn: V2 chặn ngay nhờ đồng bộ trạng thái locked xuống Edge Cache"),
    ]

    def _tinh_he_thong(idx_ttr):
        khoang_ngung = []
        so_masked = 0
        for ts, ten, ttr_m1, ttr_m2, _ in lich_loi:
            ttr = ttr_m1 if idx_ttr == 1 else ttr_m2
            if ttr > 0:
                khoang_ngung.append((ts, min(T, ts + ttr), ten))
            elif (ttr_m1 > 0 and idx_ttr == 2):
                so_masked += 1
        n = len(khoang_ngung)
        s_ttr = sum(e - b for b, e, _ in khoang_ngung)
        s_ttf = T - s_ttr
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
    bang_amdahl, so_sanh_luong, bang_cache = mo_hinh_hieu_nang_lec32()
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
        "## 2. Phân tích Tăng tốc Đa nhân theo Định luật Amdahl (Lecture 3.2)",
        "",
        "| Số nhân cấp phát (p) | Tỷ lệ song song hóa f (%) | Tăng tốc lý thuyết Amdahl S(p) | Tăng tốc CPU đo thực tế | Độ trễ AI cục bộ ước tính (ms) |",
        "|---:|---:|---:|---:|---:|",
    ]
    for p, f_pct, s_lt, s_td, dt_ms in bang_amdahl:
        ra.append(f"| {p} | {f_pct:.1f}% | {s_lt:.2f}x | {s_td:.2f}x | {dt_ms:.0f} ms |")

    ra += [
        "",
        "## 3. Đối sánh Độ trễ Đường găng & Thông năng V1 vs V2 (Lecture 3.2)",
        "",
        "| Cấu hình vận hành | Độ trễ quẹt thẻ → mở cổng (ms) | Chu kỳ phục vụ 1 xe gồm cơ khí 1,2 s (s) | Thông năng cực đại (xe/phút) |",
        "|---|---:|---:|---:|",
    ]
    for ten, ms in so_sanh_luong:
        chu_ky_s = (ms + 1200.0) / 1000.0
        thong_nang = 60.0 / chu_ky_s
        ra.append(f"| {ten} | **{ms:.0f} ms** | {chu_ky_s:.2f} s | **{thong_nang:.1f}** |")

    ra += [
        "",
        "## 4. Mô hình Toán học Bộ nhớ đệm Biên & Đọc trước: L = C_cache + Pr(miss) × C_remote (Lecture 3.2)",
        "",
        "| Tỷ lệ trúng Cache/Speculation (%) | Xác suất trượt Pr(miss) (%) | Độ trễ hiệu dụng L_eff (ms) | Thông năng cổng (xe/phút) |",
        "|---:|---:|---:|---:|",
    ]
    for p_hit, p_miss, l_eff, tput in bang_cache:
        ra.append(f"| {p_hit:.0f}% | {p_miss:.0f}% | **{l_eff:.1f} ms** | {tput:.1f} |")

    ra += [
        "",
        "## 5. Đối sánh Độ tin cậy & Chịu lỗi Hệ thống M1 (Release V1) vs M2 (Release V2) (Lecture 4)",
        "",
        "### 5.1 Kịch bản 6 nguồn lỗi tiêm trên cùng cửa sổ quan sát T = 3600 s (1 giờ)",
        "",
        "| Thời điểm (s) | Nguồn lỗi (Lecture 4) | TTR trên M1 (V1) | TTR trên M2 (V2) | Cơ chế xử lý trên bản V2 |",
        "|---:|---|---:|---:|---|",
    ]
    for ts, ten, t1, t2, co_che in lich_loi:
        ra.append(f"| {ts} | {ten} | {t1:.1f} s | **{t2:.1f} s** | {co_che} |")

    ra += [
        "",
        "### 5.2 Bảng tổng hợp MTTF, MTTR và Availability (theo mẫu bài tập trên lớp)",
        "",
        "| Chỉ số đo lường | Hệ thống M1 (Release V1) | Hệ thống M2 (Release V2) | Mức cải thiện V1 → V2 |",
        "|---|---:|---:|---|",
        f"| Tổng thời gian phiên đo `T` | {m1['T']:.0f} s | {m2['T']:.0f} s | Cùng lịch tiêm lỗi chuẩn hóa |",
        f"| Số lỗi gây ngừng phục vụ `N` (`FAILURE`) | {m1['N']} lần | **{m2['N']} lần** | Giảm {m1['N'] - m2['N']} lần ngừng nhờ che giấu lỗi |",
        f"| Số lỗi được che giấu thành công (`MASKED_FAULT`) | {m1['masked']} lần | **{m2['masked']} lần** | Xe vẫn qua cổng bình thường (`TTR = 0`) |",
        f"| Tổng thời gian chạy tốt `ΣTTF` | {m1['S_TTF']:.1f} s | **{m2['S_TTF']:.1f} s** | +{m2['S_TTF'] - m1['S_TTF']:.1f} s phục vụ |",
        f"| Tổng thời gian ngừng `ΣTTR` | {m1['S_TTR']:.1f} s | **{m2['S_TTR']:.1f} s** | Giảm {(1 - m2['S_TTR'] / m1['S_TTR']) * 100:.1f}% thời gian chết |",
        f"| `MTTF = ΣTTF / N` | {m1['MTTF']:.1f} s | **{m2['MTTF']:.1f} s** | Tăng gấp {m2['MTTF'] / m1['MTTF']:.2f} lần |",
        f"| `MTTR = ΣTTR / N` | {m1['MTTR']:.1f} s | **{m2['MTTR']:.1f} s** | Khôi phục nhanh gấp {m1['MTTR'] / m2['MTTR']:.1f} lần |",
        f"| **Availability = MTTF / (MTTF + MTTR)** | **{m1['A_pct']:.4f}%** | **{m2['A_pct']:.4f}%** | **+{m2['A_pct'] - m1['A_pct']:.4f} điểm %** |",
        f"| Số chữ số 9 (`Nines = -log10(1 - A)`) | {m1['nines']:.2f} nines | **{m2['nines']:.2f} nines** | Vượt mốc gần 3 chữ số 9 dù tiêm lỗi dày |",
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
