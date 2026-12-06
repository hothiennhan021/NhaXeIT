"""
Demo phần mô hình trên Raspberry Pi 4 (Nhóm Nhà xe IT), chạy trước khi nối hệ thống.

Mô phỏng các phần chưa có:  quẹt RFID -> gõ mã thẻ;  barrier -> in màn hình;
                             CSDL -> file cu_dan.json, bai_xe.json, nhat_ky.csv
Mô hình chạy thật: yolo26n + yolov10n (biển số), buffalo_sc (khuôn mặt).

Cần cùng thư mục: nhan_dien_bien_so.py, khuon_mat.py, models/

  1. Đăng ký cư dân (1 lần/người):
       python demo.py dang-ky --the 001 --ten nhan --bien 29AB75341 --anh mat/nhan
  2. Chạy demo với camera (gõ V/R <mã thẻ>):
       python demo.py chay --cam 0                  # 1 camera cho cả biển và mặt
       python demo.py chay --cam 0 --cam-mat 2      # 2 camera
  3. Thu bộ ảnh mẫu theo từng tình huống (trên Pi, có camera):
       python demo.py thu-anh --cam 0 --the 001 --ra bo_anh
  4. Phát lại bộ ảnh, không cần camera (chạy được trên laptop):
       python demo.py phat-lai --kich-ban bo_anh/kich_ban.txt
"""
import argparse
import csv
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

import cv2
import numpy as np

cv2.setNumThreads(2)

from nhan_dien_bien_so import CameraNen, NhanDienBienSo, dung_dinh_dang, sim_bs
from khuon_mat import NhanDienKhuonMat, doc_anh_thu_muc, sim_km
from luu_tru import doc_json, ghi_json      # noqa: F401 – ghi nguyên tử, đọc chịu được file hỏng (tram.py dùng lại)

NGUONG_BS = 0.85
NGUONG_BS_XUNG_DOT = 0.55
NGUONG_KM = 0.35
FILE_CU_DAN = "cu_dan.json"
FILE_BAI_XE = "bai_xe.json"
FILE_NHAT_KY = "nhat_ky.csv"
THU_MUC_ANH = "anh_demo"
THU_MUC_VECTOR = "vector_mau"

# Tình huống thu ảnh: (thư mục, hướng dẫn, kết quả đúng khi xe ra)
TINH_HUONG = [
    ("ro", "CHỦ THẺ cầm biển rõ, chính diện, mặt nhìn camera", "CHO_RA"),
    ("nghieng", "CHỦ THẺ cầm biển nghiêng khoảng 20-30 độ", "CHO_RA"),
    ("che_1_so", "CHỦ THẺ lấy ngón tay che 1 CHỮ SỐ ở dòng dưới của biển", "CHO_RA"),
    ("che_bien", "CHỦ THẺ lấy tay che CẢ BIỂN, mặt vẫn nhìn camera", "CHO_RA"),
    ("toi", "CHỦ THẺ cầm biển rõ, TẮT BỚT ĐÈN", "CHO_RA"),
    ("nguoi_khac", "NGƯỜI KHÁC (không phải chủ thẻ) cầm biển ĐÃ CHE", "TU_CHOI"),
    ("bien_khac", "NGƯỜI KHÁC cầm một BIỂN SỐ KHÁC", "TU_CHOI"),
]


# ------------------------------------------------------------- lưu trữ giả lập
# doc_json / ghi_json: xem luu_tru.py


def ghi_nhat_ky(dong):
    moi = not os.path.exists(FILE_NHAT_KY)
    with open(FILE_NHAT_KY, "a", newline="", encoding="utf8") as fp:
        w = csv.writer(fp)
        if moi:
            w.writerow(["thoi_gian", "chieu", "the", "ten", "bien_doc", "bien_vao",
                        "sim_bs", "sim_km", "luong", "ket_qua", "ly_do", "tong_ms"])
        w.writerow(dong)


def ram_da_dung_mb():
    try:
        with open("/proc/self/status") as fp:
            for d in fp:
                if d.startswith("VmRSS"):
                    return int(d.split()[1]) / 1024
    except OSError:
        pass
    return -1


def chuan_hoa_bien(b):
    return "".join(ch for ch in (b or "").upper() if ("A" <= ch <= "Z") or ("0" <= ch <= "9"))


def la_bien_vn(b):
    s = chuan_hoa_bien(b)
    return bool(s) and dung_dinh_dang([s])


# ------------------------------------------------------------------- đăng ký
def lenh_dang_ky(a):
    os.makedirs(THU_MUC_VECTOR, exist_ok=True)
    km = NhanDienKhuonMat()
    anh = [cv2.imread(f) for f in doc_anh_thu_muc(a.anh)]
    v, so = km.vector_mau([x for x in anh if x is not None])
    if v is None:
        raise SystemExit(f"Không thấy mặt trong ảnh nào của {a.anh}")
    duong = os.path.join(THU_MUC_VECTOR, f"{a.the}.npy")
    np.save(duong, v)
    cu_dan = doc_json(FILE_CU_DAN)
    cu_dan[a.the] = {"ten": a.ten, "bien_so": chuan_hoa_bien(a.bien), "vector_mau": duong}
    ghi_json(FILE_CU_DAN, cu_dan)
    print(f"Đã đăng ký thẻ {a.the} – {a.ten} – biển {cu_dan[a.the]['bien_so']} "
          f"(vector mẫu từ {so}/{len(anh)} ảnh)")


# ------------------------------------------------------------ nguồn ảnh
class NguonAnhFile:
    """Thay camera khi phát lại: chup() trả ảnh đang được chọn cho lượt hiện tại."""
    def __init__(self):
        self.anh = None

    def dat(self, duong):
        self.anh = cv2.imread(duong)
        if self.anh is None:
            raise FileNotFoundError(duong)

    def chup(self):
        return self.anh.copy()

    def dong(self):
        pass


# ---------------------------------------------------------------------- demo
class Demo:
    def __init__(self, cam_bien, cam_mat=None, nguon=None, cho_phuc_hoi_cam=False):
        print("Đang tải mô hình và mở camera..." if nguon is None else "Đang tải mô hình...")
        t = time.perf_counter()
        self.bs = NhanDienBienSo()
        self.km = NhanDienKhuonMat()
        if nguon is not None:                        # phát lại từ ảnh
            self.cam_bien = self.cam_mat = nguon
            self.mot_cam = True
        else:
            self.mot_cam = cam_mat is None or cam_mat == cam_bien
            if cho_phuc_hoi_cam and not self.mot_cam:
                # Khi cấu hình 2 camera: nếu 1 trong 2 lỗi lúc khởi động lạnh nhưng chiếc kia vẫn sống, giữ trạm chạy dự phòng
                loi_dau = None
                try:
                    self.cam_bien = CameraNen(cam_bien)
                except SystemExit as e:
                    loi_dau = e
                    self.cam_bien = None
                try:
                    self.cam_mat = CameraNen(cam_mat)
                except SystemExit as e:
                    loi_dau = loi_dau or e
                    self.cam_mat = None
                if self.cam_bien is None and self.cam_mat is None:
                    raise SystemExit(loi_dau or "Không mở được cả 2 camera lúc khởi động")
                if self.cam_bien is None:
                    print(f"[CAMERA] Khởi động chưa mở được camera biển ({loi_dau}) → dùng tạm camera mặt & tự phục hồi nền", flush=True)
                elif self.cam_mat is None:
                    print(f"[CAMERA] Khởi động chưa mở được camera mặt ({loi_dau}) → dùng tạm camera biển & tự phục hồi nền", flush=True)
            else:
                self.cam_bien = CameraNen(cam_bien)
                self.cam_mat = self.cam_bien if self.mot_cam else CameraNen(cam_mat)
        self.cu_dan = doc_json(FILE_CU_DAN)
        self.bai_xe = doc_json(FILE_BAI_XE)
        self.mau = {the: np.load(cd["vector_mau"]) for the, cd in self.cu_dan.items()
                    if os.path.exists(cd.get("vector_mau") or "")}
        self._pool_ai = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ai_worker")
        self.stage_cuoi = {}
        os.makedirs(THU_MUC_ANH, exist_ok=True)
        print(f"Sẵn sàng sau {time.perf_counter() - t:.1f} s | RAM tiến trình: {ram_da_dung_mb():.0f} MB | "
              f"{len(self.cu_dan)} cư dân, {len(self.bai_xe)} xe trong bãi | "
              f"{'ảnh từ file' if nguon is not None else '1 camera' if self.mot_cam else '2 camera'}")

    def luu_anh(self, ten, anh):
        duong = os.path.join(THU_MUC_ANH, ten)
        if not cv2.imwrite(duong, anh):
            print(f"[ẢNH] Cảnh báo: cv2.imwrite thất bại cho {duong}", flush=True)
        return duong

    def doc_bien(self, anh=None, kq_san=None):
        t_c = time.perf_counter()
        anh = self.cam_bien.chup() if anh is None else anh
        chup_ms = (time.perf_counter() - t_c) * 1000 if kq_san is None else 0.0
        kq = kq_san if kq_san is not None else self.bs.chay(anh)
        ms = (0.0 if kq_san is not None else
              kq.get("phat_hien_bien_ms", 0) + kq.get("nhan_dang_ky_tu_ms", 0) + kq.get("hau_ky_ms", 0))
        bien = kq["bien_so"] if kq.get("thay_bien") and kq.get("dung_dinh_dang") else None
        ghi_chu = ("không thấy biển" if not kq.get("thay_bien") else
                   f"sai định dạng ({kq['bien_so']})" if not kq.get("dung_dinh_dang") else "")
        self._kq_bien_cuoi = {
            "chup_ms": chup_ms,
            "bien_ms": 0.0 if kq_san is not None else kq.get("phat_hien_bien_ms", 0.0),
            "ky_tu_ms": 0.0 if kq_san is not None else kq.get("nhan_dang_ky_tu_ms", 0.0),
            "spec_hit": kq_san is not None,
            "clahe_rescued": bool(kq.get("clahe_rescued", False)),
        }
        return anh, bien, ms, ghi_chu

    def lay_mat(self, anh=None):
        anh = self.cam_mat.chup() if anh is None else anh
        v = self.km.vector(anh)
        return anh, v, self.km.thoi_gian_ms

    def _song_song_bat(self):
        try:
            import config as _cf
            return bool(getattr(_cf, "SONG_SONG_AI", True))
        except Exception:
            return True

    def xe_vao(self, the, anh_bien_san=None, kq_bien_san=None):
        t0 = time.perf_counter()
        self.stage_cuoi = {}
        gio = datetime.now().strftime("%Y%m%d_%H%M%S")
        cd = self.cu_dan.get(the)
        if cd is None:
            return self.ket_thuc("VAO", the, "-", "", "", None, None, "-", "TU_CHOI", "thẻ không hợp lệ", t0)
        if the in self.bai_xe:
            return self.ket_thuc("VAO", the, cd["ten"], "", "", None, None, "-", "TU_CHOI", "thẻ đang có xe trong bãi", t0)

        t_chup = time.perf_counter()
        anh_b = anh_bien_san if anh_bien_san is not None else self.cam_bien.chup()
        anh_m = anh_b if self.mot_cam else self.cam_mat.chup()
        chup_ms = (time.perf_counter() - t_chup) * 1000

        if kq_bien_san is None and self._song_song_bat():
            # Chạy đồng thời Biển số và Khuôn mặt trên 4 nhân Cortex-A72 (Lecture 3.2 Concurrency)
            fut_b = self._pool_ai.submit(self.doc_bien, anh_b)
            fut_m = self._pool_ai.submit(self.lay_mat, anh_m)
            _, bien, ms_b, ghi_chu = fut_b.result()
            _, v, ms_m = fut_m.result()
        else:
            _, bien, ms_b, ghi_chu = self.doc_bien(anh_b, kq_san=kq_bien_san)
            _, v, ms_m = self.lay_mat(anh_m)

        self.stage_cuoi = {
            "chup_ms": round(chup_ms, 1),
            "bien_ms": round(self._kq_bien_cuoi.get("bien_ms", 0.0), 1),
            "ky_tu_ms": round(self._kq_bien_cuoi.get("ky_tu_ms", 0.0), 1),
            "mat_ms": round(ms_m, 1),
            "mang_ms": 0.0,
            "spec_hit": int(bool(kq_bien_san is not None)),
        }
        nhan_spec = " [ĐỌC TRƯỚC]" if kq_bien_san is not None else ""
        print(f"     biển {ms_b:.0f} ms{nhan_spec}: {bien or ghi_chu} | mặt {ms_m:.0f} ms")
        if v is None:
            return self.ket_thuc("VAO", the, cd["ten"], bien or "", "", None, None, "-", "TU_CHOI",
                                 "không thấy mặt, nhìn vào camera rồi quẹt lại", t0)

        # So biển đọc được với biển đăng ký. Khớp -> lưu BIỂN ĐĂNG KÝ (tránh lưu biển đọc sai);
        # không khớp hoặc bị che -> bắt buộc xác thực khuôn mặt phải đúng chủ thẻ (chặn người lạ nhặt thẻ đi xe khác vào).
        bien_dk = chuan_hoa_bien(cd.get("bien_so", ""))
        s_dk = sim_bs(bien, bien_dk) if bien and bien_dk else None
        v_mau = self.mau.get(the)
        s_km_vao = sim_km(v, v_mau) if (v is not None and v_mau is not None) else None

        if s_dk is not None and s_dk >= NGUONG_BS:
            bien_luu, ly_do = bien_dk, f"biển khớp đăng ký {bien_dk} (Sim_BS {s_dk:.3f})"
        elif bien and not bien_dk:
            if v_mau is None:
                return self.ket_thuc("VAO", the, cd["ten"], bien, "", None, None, "khuon_mat",
                                     "TU_CHOI", "thẻ chưa đăng ký biển số và thiếu mẫu khuôn mặt", t0)
            if s_km_vao is None or s_km_vao < NGUONG_KM:
                return self.ket_thuc("VAO", the, cd["ten"], bien, "", None, s_km_vao, "khuon_mat",
                                     "TU_CHOI", "khuôn mặt không đúng chủ thẻ", t0)
            bien_luu, ly_do = bien, f"biển {bien} (thẻ chưa đăng ký biển, đã khớp mặt)"
        else:
            if v_mau is None:
                return self.ket_thuc("VAO", the, cd["ten"], bien or "", bien_dk, s_dk, None, "khuon_mat",
                                     "TU_CHOI", "biển số không khớp và thẻ thiếu mẫu khuôn mặt", t0)
            if s_km_vao is None or s_km_vao < NGUONG_KM:
                return self.ket_thuc("VAO", the, cd["ten"], bien or "", bien_dk, s_dk, s_km_vao, "khuon_mat",
                                     "TU_CHOI", "biển số không khớp và khuôn mặt không đúng chủ thẻ", t0)
            if bien:
                bien_luu, ly_do = "", f"biển {bien} KHÔNG khớp đăng ký {bien_dk}, đã xác thực mặt chủ thẻ"
            else:
                bien_luu, ly_do = "", f"{ghi_chu}, đã xác thực mặt chủ thẻ"

        self.bai_xe[the] = {"bien_so": bien_luu, "gio_vao": gio,
                            "anh_bien": self.luu_anh(f"{gio}_{the}_vao_bien.jpg", anh_b),
                            "anh_mat": self.luu_anh(f"{gio}_{the}_vao_mat.jpg", anh_m)}
        ghi_json(FILE_BAI_XE, self.bai_xe)
        return self.ket_thuc("VAO", the, cd["ten"], bien or "", bien_luu, s_dk, s_km_vao, "-", "CHO_VAO", ly_do, t0)

    def xe_ra(self, the, anh_bien_san=None, kq_bien_san=None):
        t0 = time.perf_counter()
        self.stage_cuoi = {}
        gio = datetime.now().strftime("%Y%m%d_%H%M%S")
        cd = self.cu_dan.get(the, {"ten": "-"})
        luot = self.bai_xe.get(the)
        if luot is None:                                    # UID_ra != UID_vào
            return self.ket_thuc("RA", the, cd["ten"], "", "", None, None, "-", "TU_CHOI", "thẻ chưa có lượt vào", t0)

        # Luồng chính: biển số (tận dụng kết quả đọc trước nếu có)
        t_chup = time.perf_counter()
        anh_b = anh_bien_san if anh_bien_san is not None else self.cam_bien.chup()
        chup_ms = (time.perf_counter() - t_chup) * 1000
        _, bien, ms_b, ghi_chu = self.doc_bien(anh_b, kq_san=kq_bien_san)
        self.luu_anh(f"{gio}_{the}_ra_bien.jpg", anh_b)
        bien_vao = chuan_hoa_bien(luot.get("bien_so", ""))
        bien_dk = chuan_hoa_bien(cd.get("bien_so", ""))
        bien_doi_chieu = bien_vao or bien_dk
        s_bs = sim_bs(bien, bien_vao) if bien and bien_vao else None
        s_bs_dc = sim_bs(bien, bien_doi_chieu) if bien and bien_doi_chieu else None
        nhan_spec = " [ĐỌC TRƯỚC]" if kq_bien_san is not None else ""
        print(f"     biển {ms_b:.0f} ms{nhan_spec}: {bien or ghi_chu}" + (f", Sim_BS = {s_bs:.3f}" if s_bs is not None else ""))
        if s_bs is not None and s_bs >= NGUONG_BS:
            self.stage_cuoi = {
                "chup_ms": round(chup_ms, 1),
                "bien_ms": round(self._kq_bien_cuoi.get("bien_ms", 0.0), 1),
                "ky_tu_ms": round(self._kq_bien_cuoi.get("ky_tu_ms", 0.0), 1),
                "mat_ms": 0.0,
                "mang_ms": 0.0,
                "spec_hit": int(bool(kq_bien_san is not None)),
            }
            return self.cho_ra(the, cd, bien, luot, s_bs, None, "bien_so", t0)

        # P0-01: Bảng quyết định biển số 3 trạng thái ở chiều RA.
        # Nếu camera đọc rõ trực tiếp trên khung thô một biển số Việt Nam hợp lệ nhưng khác hẳn xe đăng ký (< 55%), từ chối cứng.
        ro_bien_khung_tho = not self._kq_bien_cuoi.get("clahe_rescued", False)
        if bien and ro_bien_khung_tho and bien_doi_chieu and la_bien_vn(bien) and s_bs_dc is not None and s_bs_dc < NGUONG_BS_XUNG_DOT:
            self.stage_cuoi = {
                "chup_ms": round(chup_ms, 1),
                "bien_ms": round(self._kq_bien_cuoi.get("bien_ms", 0.0), 1),
                "ky_tu_ms": round(self._kq_bien_cuoi.get("ky_tu_ms", 0.0), 1),
                "mat_ms": 0.0,
                "mang_ms": 0.0,
                "spec_hit": int(bool(kq_bien_san is not None)),
            }
            return self.ket_thuc("RA", the, cd["ten"], bien, luot["bien_so"], s_bs_dc, None, "bien_so",
                                 "TU_CHOI", f"biển xe ra ({bien}) khác xe đăng ký ({bien_doi_chieu})", t0)

        # Luồng dự phòng: khuôn mặt, so với vector mẫu của chủ thẻ
        t_cm = time.perf_counter()
        anh_m = anh_b if self.mot_cam else self.cam_mat.chup()
        chup_ms += (time.perf_counter() - t_cm) * 1000 if not self.mot_cam else 0.0
        _, v, ms_m = self.lay_mat(anh_m)
        self.stage_cuoi = {
            "chup_ms": round(chup_ms, 1),
            "bien_ms": round(self._kq_bien_cuoi.get("bien_ms", 0.0), 1),
            "ky_tu_ms": round(self._kq_bien_cuoi.get("ky_tu_ms", 0.0), 1),
            "mat_ms": round(ms_m, 1),
            "mang_ms": 0.0,
            "spec_hit": int(bool(kq_bien_san is not None)),
        }
        self.luu_anh(f"{gio}_{the}_ra_mat.jpg", anh_m)
        v_mau = self.mau.get(the)
        s_km = sim_km(v, v_mau) if v is not None and v_mau is not None else None
        print(f"     mặt {ms_m:.0f} ms: " + (f"Sim_KM = {s_km:.3f}" if s_km is not None else
                                            "không thấy mặt" if v is None else "chưa có vector mẫu"))
        if s_km is not None and s_km >= NGUONG_KM:
            return self.cho_ra(the, cd, bien, luot, s_bs, s_km, "khuon_mat", t0)
        return self.ket_thuc("RA", the, cd["ten"], bien or "", luot["bien_so"], s_bs, s_km, "khuon_mat",
                             "TU_CHOI", "biển số và khuôn mặt đều không đạt", t0)

    def cho_ra(self, the, cd, bien, luot, s_bs, s_km, luong, t0):
        del self.bai_xe[the]
        ghi_json(FILE_BAI_XE, self.bai_xe)
        return self.ket_thuc("RA", the, cd["ten"], bien or "", luot["bien_so"], s_bs, s_km, luong,
                             "CHO_RA", "biển số khớp" if luong == "bien_so" else "khuôn mặt khớp", t0)

    def ket_thuc(self, chieu, the, ten, bien_doc, bien_vao, s_bs, s_km, luong, kq, ly_do, t0):
        ms = (time.perf_counter() - t0) * 1000
        hien = {"CHO_VAO": "CHO VÀO", "CHO_RA": "CHO RA", "TU_CHOI": "TỪ CHỐI"}[kq]
        print(f"[{chieu}] Thẻ {the} – {ten} → {hien} ({ly_do}) | tổng {ms:.0f} ms")
        ghi_nhat_ky([datetime.now().isoformat(timespec="seconds"), chieu, the, ten, bien_doc, bien_vao,
                     "" if s_bs is None else round(s_bs, 3), "" if s_km is None else round(s_km, 3),
                     luong, kq, ly_do, round(ms)])
        return kq

    def dong(self):
        if getattr(self, "_pool_ai", None) is not None:
            self._pool_ai.shutdown(wait=False)
        if self.cam_bien is not None:
            self.cam_bien.dong()
        if not self.mot_cam and self.cam_mat is not None:
            self.cam_mat.dong()


# ------------------------------------------------------------------ chạy camera
def lenh_chay(a):
    d = Demo(a.cam, a.cam_mat)
    print("Lệnh: V <mã thẻ> = xe vào | R <mã thẻ> = xe ra | B = xe trong bãi | Q = thoát")
    try:
        while True:
            p = input("> ").strip().split()
            if not p:
                continue
            lenh = p[0].upper()
            if lenh == "Q":
                break
            if lenh == "B":
                for the, l in d.bai_xe.items():
                    print(f"  {the}: {l['bien_so'] or '(không lưu biển)'} vào lúc {l['gio_vao']}")
                continue
            if lenh in ("V", "R") and len(p) == 2:
                (d.xe_vao if lenh == "V" else d.xe_ra)(p[1])
            else:
                print("Sai lệnh")
    finally:
        d.dong()
        print(f"RAM tiến trình cuối buổi: {ram_da_dung_mb():.0f} MB. Nhật ký: {FILE_NHAT_KY}")


# ------------------------------------------------------------------ thu bộ ảnh
def lenh_thu_anh(a):
    cam = CameraNen(a.cam)
    os.makedirs(a.ra, exist_ok=True)
    da_chup = {}
    print(f"Thu {a.so} ảnh cho mỗi tình huống. Enter = chụp | b + Enter = bỏ qua tình huống | q + Enter = dừng")
    print("Đứng cách camera ~1 m, biển ngang ngực, chỉ 1 người trong khung hình.")
    try:
        for ten, huong_dan, _ in TINH_HUONG:
            print(f"\n===== {ten}: {huong_dan} =====")
            os.makedirs(os.path.join(a.ra, ten), exist_ok=True)
            ds, i, bo = [], 1, False
            while i <= a.so:
                lenh = input(f"  [{ten} {i}/{a.so}] Enter để chụp ").strip().lower()
                if lenh == "q":
                    raise KeyboardInterrupt
                if lenh == "b":
                    bo = True
                    break
                time.sleep(0.3)                       # tránh ảnh rung lúc vừa bấm phím
                ten_file = f"{ten}/{i:02d}.jpg"
                cv2.imwrite(os.path.join(a.ra, ten_file), cam.chup())
                ds.append(ten_file)
                i += 1
            if ds:
                da_chup[ten] = ds
            if bo:
                print("  (bỏ qua)")
    except KeyboardInterrupt:
        print("\nDừng thu ảnh.")
    finally:
        cam.dong()
    if "ro" not in da_chup:
        raise SystemExit("Cần ít nhất tình huống 'ro' (dùng làm ảnh xe vào) để tạo kịch bản.")
    tao_kich_ban(a.ra, a.the, da_chup)


def tao_kich_ban(thu_muc, the, da_chup):
    """Mỗi ảnh tình huống thành 1 cặp lượt: vào bằng ảnh 'ro', ra bằng ảnh tình huống."""
    ky_vong = {t: k for t, _, k in TINH_HUONG}
    vao = da_chup["ro"]
    dong = ["# <V|R> <mã thẻ> <ảnh> => <kết quả đúng>    (đường dẫn ảnh tính từ thư mục file này)",
            f"V 999 {vao[0]} => TU_CHOI      # thẻ lạ",
            f"R {the} {vao[0]} => TU_CHOI      # ra khi chưa vào"]
    for ten, ds in da_chup.items():
        dong.append(f"# --- {ten}")
        for k, f in enumerate(ds):
            dong.append(f"V {the} {vao[k % len(vao)]} => CHO_VAO")
            if k == 0 and ten == "ro":
                dong.append(f"V {the} {vao[0]} => TU_CHOI      # vào 2 lần")
            dong.append(f"R {the} {f} => {ky_vong[ten]}")
            if ky_vong[ten] == "TU_CHOI":           # xe vẫn trong bãi: chủ thẻ ra lại để dọn
                dong.append(f"R {the} {vao[k % len(vao)]} => CHO_RA")
    duong = os.path.join(thu_muc, "kich_ban.txt")
    with open(duong, "w", encoding="utf8") as fp:
        fp.write("\n".join(dong) + "\n")
    print(f"\nĐã lưu ảnh vào {thu_muc}/ và kịch bản {duong} ({sum(len(v) for v in da_chup.values())} ảnh).")


# ------------------------------------------------------------------ phát lại
def lenh_phat_lai(a):
    global FILE_BAI_XE, FILE_NHAT_KY, THU_MUC_ANH
    goc = os.path.dirname(os.path.abspath(a.kich_ban))
    # tách riêng file của lần phát lại, không đụng dữ liệu demo thật
    FILE_BAI_XE, FILE_NHAT_KY, THU_MUC_ANH = "bai_xe_phat_lai.json", a.nhat_ky, "anh_phat_lai"
    for f in (FILE_BAI_XE, FILE_NHAT_KY):
        if os.path.exists(f):
            os.remove(f)
    nguon = NguonAnhFile()
    d = Demo(None, nguon=nguon)
    dat = sai = 0
    ds_sai = []
    with open(a.kich_ban, encoding="utf8") as fp:
        dong = [l.split("#")[0].strip() for l in fp]
    for so, l in enumerate(dong, 1):
        if not l:
            continue
        lenh, ky_vong = (l.split("=>") + [""])[:2]
        p = lenh.split()
        ky_vong = ky_vong.strip()
        nguon.dat(os.path.join(goc, p[2]))
        print(f"\n> {p[0]} {p[1]}  ({p[2]})")
        kq = (d.xe_vao if p[0].upper() == "V" else d.xe_ra)(p[1])
        if ky_vong:
            if kq == ky_vong:
                dat += 1
            else:
                sai += 1
                ds_sai.append(f"  dòng {so}: {lenh.strip()} → {kq}, đúng phải là {ky_vong}")
    print(f"\n===== Kết quả: {dat}/{dat + sai} lượt đúng kỳ vọng =====")
    print("\n".join(ds_sai) if ds_sai else "  Không có lượt sai.")
    print(f"Nhật ký: {FILE_NHAT_KY}")


def main():
    ap = argparse.ArgumentParser(description="Demo phần mô hình nhà xe")
    sub = ap.add_subparsers(dest="lenh", required=True)
    p = sub.add_parser("dang-ky", help="đăng ký cư dân")
    p.add_argument("--the", required=True)
    p.add_argument("--ten", required=True)
    p.add_argument("--bien", required=True, help="biển số đăng ký, ví dụ 29AB75341")
    p.add_argument("--anh", required=True, help="thư mục ảnh mặt, ví dụ mat/nhan")
    p.set_defaults(ham=lenh_dang_ky)
    p = sub.add_parser("chay", help="chạy demo với camera")
    p.add_argument("--cam", type=int, default=0, help="camera chính (biển số; cả mặt nếu chỉ 1 camera)")
    p.add_argument("--cam-mat", type=int, default=None, help="camera mặt riêng (bỏ trống = dùng chung --cam)")
    p.set_defaults(ham=lenh_chay)
    p = sub.add_parser("thu-anh", help="thu bộ ảnh mẫu theo tình huống")
    p.add_argument("--cam", type=int, default=0)
    p.add_argument("--the", required=True, help="mã thẻ của chủ thẻ đứng chụp")
    p.add_argument("--ra", default="bo_anh")
    p.add_argument("--so", type=int, default=5, help="số ảnh mỗi tình huống")
    p.set_defaults(ham=lenh_thu_anh)
    p = sub.add_parser("phat-lai", help="chạy lại kịch bản từ ảnh, không cần camera")
    p.add_argument("--kich-ban", required=True)
    p.add_argument("--nhat-ky", default="nhat_ky_phat_lai.csv")
    p.set_defaults(ham=lenh_phat_lai)
    a = ap.parse_args()
    a.ham(a)


if __name__ == "__main__":
    main()
