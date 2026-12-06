"""
Module nhận diện khuôn mặt cho hệ thống giữ xe (Nhóm Nhà xe IT).
Dùng InsightFace gói buffalo_sc (pretrained, không cần train), chạy trên Pi 4.

------------------------------------------------------------------ DÙNG LẠI
    from khuon_mat import NhanDienKhuonMat, sim_km

    km = NhanDienKhuonMat()                  # tạo 1 lần khi khởi động
    v = km.vector(khung)                     # khung: ảnh BGR (OpenCV)
                                             # -> np.ndarray 512 chiều, hoặc None
    v_mau = km.vector_mau([anh1, anh2, ...]) # vector mẫu khi đăng ký cư dân
    diem = sim_km(v, v_mau)                  # độ giống cosine, từ -1 đến 1
    dat = diem >= NGUONG                     # NGUONG lấy từ lệnh chon-nguong

------------------------------------------------------------------ DÒNG LỆNH
  Chọn ngưỡng (ảnh xếp theo thư mục: mat/<ten_nguoi>/*.jpg):
    python khuon_mat.py chon-nguong --thu-muc mat

  Thử với camera (in thời gian, so với ảnh mẫu nếu có):
    python khuon_mat.py camera --n 20 --mau mat/nhan/01.jpg

  Lưu vector mẫu của 1 người ra file .npy:
    python khuon_mat.py dang-ky --thu-muc mat/nhan --ra mau_nhan.npy
"""
import argparse
import glob
import itertools
import os
import threading
import time

import cv2
import numpy as np

GOI_MO_HINH = "buffalo_sc"
DET_SIZE = (320, 320)        # giống lúc khảo sát trên Colab và đo trên Pi
DUOI_ANH = ("*.jpg", "*.jpeg", "*.png")


# ===================================================================== HÀM
def sim_km(v1, v2):
    """Độ giống cosine giữa 2 vector. Vector từ NhanDienKhuonMat đã chuẩn hóa
    độ dài 1 nên chỉ cần tích vô hướng. Trả về -1.0 nếu thiếu vector."""
    if v1 is None or v2 is None:
        return -1.0
    mau_so = float(np.linalg.norm(v1) * np.linalg.norm(v2))
    return float(np.dot(v1, v2) / mau_so) if mau_so > 0 else -1.0


class NhanDienKhuonMat:
    def __init__(self, goi=GOI_MO_HINH, det_size=DET_SIZE, nguong_phat_hien=0.5, so_luong=None):
        if so_luong is None:
            try:
                import config as _cf
                if getattr(_cf, "SONG_SONG_AI", False):
                    so_luong = getattr(_cf, "SO_LUONG_MOI_MO_HINH", None)
            except Exception:
                so_luong = None
        sess_opts = None
        if so_luong:
            n_luong = max(1, int(so_luong))
            os.environ.setdefault("OMP_NUM_THREADS", str(n_luong))
            os.environ.setdefault("OPENBLAS_NUM_THREADS", str(n_luong))
            try:
                import onnxruntime as ort
                so = ort.SessionOptions()
                so.intra_op_num_threads = n_luong
                so.inter_op_num_threads = 1
                so.add_session_config_entry("session.intra_op.allow_spinning", "0")
                sess_opts = so
            except Exception:
                sess_opts = None
        from insightface.app import FaceAnalysis
        self._khoa_chay = threading.Lock()
        self.app = FaceAnalysis(name=goi, providers=["CPUExecutionProvider"],
                                allowed_modules=["detection", "recognition"])
        self.app.prepare(ctx_id=-1, det_size=det_size, det_thresh=nguong_phat_hien)
        if sess_opts is not None:
            # insightface 0.7 model_zoo.get_model không chuyển tiếp sess_options vào InferenceSession,
            # nên gắn lại phiên ONNX với SessionOptions đã khóa cứng số luồng ngay sau bước prepare().
            try:
                from insightface.model_zoo.model_zoo import PickableInferenceSession
                for mod in getattr(self.app, "models", {}).values():
                    sess = getattr(mod, "session", None)
                    mpath = getattr(sess, "model_path", None) or getattr(mod, "onnx_file", None)
                    if sess is not None and mpath:
                        mod.session = PickableInferenceSession(
                            mpath, sess_options=sess_opts, providers=["CPUExecutionProvider"]
                        )
            except Exception:
                pass
        self.app.get(np.zeros((480, 640, 3), np.uint8))       # khởi động
        self.thoi_gian_ms = 0.0
        self.chat_luong_cuoi = {}

    @staticmethod
    def _tang_sang_clahe_bgr(khung):
        """Cân bằng độ chói cục bộ LAB-CLAHE: cứu khung hình thiếu sáng nặng (Phase 5–6 / hầm tối)."""
        lab = cv2.cvtColor(khung, cv2.COLOR_BGR2LAB)
        l_chan, a_chan, b_chan = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        return cv2.cvtColor(cv2.merge((clahe.apply(l_chan), a_chan, b_chan)), cv2.COLOR_LAB2BGR)

    @staticmethod
    def _diem_chat_luong_mat(f):
        """Điểm hữu ích sinh trắc học kết hợp độ tin cậy phát hiện, chuẩn L2 đặc trưng
        (MagFace/AdaFace FIQA – ISO/IEC 29794-5:2024) và độ cân đối chính diện của 5 điểm mốc kps."""
        x1, y1, x2, y2 = [float(v) for v in f.bbox[:4]]
        dien_tich = max(1.0, (x2 - x1) * (y2 - y1))
        raw_det = getattr(f, "det_score", None)
        det_sc = float(0.8 if raw_det is None else raw_det)
        emb_norm = float(getattr(f, "embedding_norm", 0.0) or 0.0)
        if emb_norm <= 0.0 and getattr(f, "embedding", None) is not None:
            emb_norm = float(np.linalg.norm(f.embedding))
        he_so_norm = min(1.25, max(0.5, emb_norm / 18.0)) if emb_norm > 0 else 1.0
        he_so_goc = 1.0
        kps = getattr(f, "kps", None)
        if kps is not None and len(kps) >= 3:
            # kps[0]: mắt trái, kps[1]: mắt phải, kps[2]: chóp mũi -> đối xứng ngang cao khi nhìn thẳng
            kc_mat = abs(float(kps[1][0]) - float(kps[0][0]))
            if kc_mat > 2.0:
                lech_mui = abs(((float(kps[0][0]) + float(kps[1][0])) * 0.5) - float(kps[2][0])) / kc_mat
                he_so_goc = max(0.65, 1.0 - 0.5 * min(1.0, lech_mui))
        diem_fiqa = (0.5 + 0.5 * det_sc) * he_so_norm * he_so_goc
        return dien_tich, diem_fiqa, {
            "det_score": round(det_sc, 3),
            "embedding_norm": round(emb_norm, 2),
            "pose_factor": round(he_so_goc, 3),
        }

    def vector_va_chat_luong(self, khung):
        """Phát hiện mặt chủ thể gần cổng nhất (diện tích >= 75% mặt lớn nhất, phân xử đồng hạng bằng điểm FIQA)
        và trả nguyên tử (vector_512d, thong_tin_chat_luong) bên trong khóa luồng _khoa_chay."""
        if khung is None or getattr(khung, "size", 0) == 0:
            return None, {}
        bat_clahe = True
        try:
            import config as _cf
            bat_clahe = bool(getattr(_cf, "BAT_CLAHE_MAT_TOI", True))
        except Exception:
            bat_clahe = True
        with self._khoa_chay:
            s = time.perf_counter()
            mat = self.app.get(khung)
            dung_clahe = False
            if (not mat and bat_clahe and khung.ndim == 3 and khung.shape[2] == 3
                    and khung.dtype == np.uint8 and float(np.mean(khung)) < 75.0):
                mat = self.app.get(self._tang_sang_clahe_bgr(khung))
                dung_clahe = bool(mat)
            if not mat:
                self.thoi_gian_ms = (time.perf_counter() - s) * 1000
                self.chat_luong_cuoi = {}
                return None, {}
            danh_gia = [(f, *self._diem_chat_luong_mat(f)) for f in mat]
            dt_lon_nhat = max(item[1] for item in danh_gia)
            tien_canh = [item for item in danh_gia if item[1] >= 0.75 * dt_lon_nhat]
            tot_nhat, _, _, chi_tiet = max(tien_canh, key=lambda item: item[1] * item[2])
            vec = tot_nhat.normed_embedding
            chi_tiet["clahe_rescued"] = dung_clahe
            self.chat_luong_cuoi = dict(chi_tiet)
            self.thoi_gian_ms = (time.perf_counter() - s) * 1000
            return vec, chi_tiet

    def vector(self, khung):
        """Phát hiện mặt, trả về vector 512 chiều (đã chuẩn hóa), hoặc None nếu không thấy mặt."""
        return self.vector_va_chat_luong(khung)[0]

    def vector_mau(self, ds_anh):
        """Vector mẫu từ nhiều ảnh của cùng 1 người (trung bình có trọng số chất lượng FIQA rồi chuẩn hóa).
        Ảnh không thấy mặt bị bỏ qua. Trả về (vector, số ảnh dùng được)."""
        ds, trong_so = [], []
        for a in ds_anh:
            v, info = self.vector_va_chat_luong(a)
            if v is not None:
                norm_q = float((info or {}).get("embedding_norm") or 18.0)
                ds.append(v)
                trong_so.append(max(0.5, min(1.5, norm_q / 18.0)))
        if not ds:
            return None, 0
        tb = np.average(ds, axis=0, weights=trong_so)
        do_dai = float(np.linalg.norm(tb))
        return (tb / do_dai, len(ds)) if do_dai > 0 else (None, 0)


# ============================================================ CHỌN NGƯỠNG
def doc_anh_thu_muc(thu_muc):
    ds = []
    for d in DUOI_ANH:
        ds += glob.glob(os.path.join(thu_muc, d))
    return sorted(ds)


def tinh_diem_cap(vector_theo_nguoi):
    """vector_theo_nguoi: {ten: [v1, v2, ...]}. Trả về (điểm cùng người, điểm khác người)."""
    cung, khac = [], []
    ten = list(vector_theo_nguoi)
    for t in ten:
        for a, b in itertools.combinations(vector_theo_nguoi[t], 2):
            cung.append(sim_km(a, b))
    for t1, t2 in itertools.combinations(ten, 2):
        for a in vector_theo_nguoi[t1]:
            for b in vector_theo_nguoi[t2]:
                khac.append(sim_km(a, b))
    return np.array(cung), np.array(khac)


def phan_tich_nguong(cung, khac):
    """FAR: tỉ lệ người lạ bị nhận nhầm (khác người nhưng điểm >= ngưỡng).
    FRR: tỉ lệ chủ xe bị từ chối nhầm (cùng người nhưng điểm < ngưỡng)."""
    ung_vien = np.unique(np.concatenate([cung, khac]))
    far = np.array([(khac >= t).mean() for t in ung_vien])
    frr = np.array([(cung < t).mean() for t in ung_vien])
    i_eer = int(np.argmin(np.abs(far - frr)))
    i_acc = int(np.argmin(far + frr))
    an_toan = ung_vien[far == 0]
    i_far0 = int(np.where(ung_vien == an_toan.min())[0][0]) if len(an_toan) else None
    return ung_vien, far, frr, i_eer, i_acc, i_far0


def lenh_chon_nguong(a):
    km = NhanDienKhuonMat()
    vector_theo_nguoi, khong_thay = {}, []
    for thu_muc in sorted(glob.glob(os.path.join(a.thu_muc, "*"))):
        if not os.path.isdir(thu_muc):
            continue
        ten = os.path.basename(thu_muc)
        ds = []
        for f in doc_anh_thu_muc(thu_muc):
            v = km.vector(cv2.imread(f))
            (ds.append(v) if v is not None else khong_thay.append(f))
        if len(ds) >= 2:
            vector_theo_nguoi[ten] = ds
        print(f"{ten}: {len(ds)} ảnh có mặt")
    if len(vector_theo_nguoi) < 2:
        raise SystemExit("Cần ít nhất 2 người, mỗi người ít nhất 2 ảnh có mặt")
    if khong_thay:
        print(f"Không thấy mặt ở {len(khong_thay)} ảnh:", *khong_thay[:10], sep="\n  ")

    cung, khac = tinh_diem_cap(vector_theo_nguoi)
    print(f"\nCặp cùng người: {len(cung)}  | điểm thấp nhất {cung.min():.3f}, trung bình {cung.mean():.3f}")
    print(f"Cặp khác người: {len(khac)} | điểm cao nhất {khac.max():.3f}, trung bình {khac.mean():.3f}")

    uv, far, frr, i_eer, i_acc, i_far0 = phan_tich_nguong(cung, khac)
    print("\nNgưỡng đề xuất:")
    print(f"  EER (FAR ≈ FRR)       : {uv[i_eer]:.3f}  FAR {far[i_eer]*100:.2f}%  FRR {frr[i_eer]*100:.2f}%")
    print(f"  Đúng nhiều nhất       : {uv[i_acc]:.3f}  FAR {far[i_acc]*100:.2f}%  FRR {frr[i_acc]*100:.2f}%")
    if i_far0 is not None:
        print(f"  An toàn (FAR = 0)     : {uv[i_far0]:.3f}  FAR 0.00%  FRR {frr[i_far0]*100:.2f}%")
    if cung.min() > khac.max():
        print(f"\nHai nhóm tách hoàn toàn: mọi ngưỡng trong ({khac.max():.3f}, {cung.min():.3f}] đều không sai cặp nào.")
        print(f"Nên chọn điểm giữa để có biên an toàn: {(khac.max() + cung.min()) / 2:.3f}")

    np.savez(a.ra, cung=cung, khac=khac)
    print(f"\nĐã lưu điểm các cặp vào {a.ra} (để vẽ biểu đồ cho báo cáo)")


# ================================================================ CAMERA
def lenh_camera(a):
    km = NhanDienKhuonMat()
    v_mau = None
    if a.mau:
        v_mau = km.vector(cv2.imread(a.mau))
        if v_mau is None:
            raise SystemExit(f"Không thấy mặt trong ảnh mẫu {a.mau}")
    cap = cv2.VideoCapture(a.camera, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    if not cap.isOpened():
        raise SystemExit("Không mở được camera. Kiểm tra: ls /dev/video*")
    t0 = time.time()
    while time.time() - t0 < 3:            # đợi camera tự chỉnh sáng
        cap.read()
    tg = []
    for i in range(a.n):
        ok, khung = cap.read()
        if not ok:
            continue
        v = km.vector(khung)
        tg.append(km.thoi_gian_ms)
        dong = f"[{i+1}] {'có mặt' if v is not None else 'KHÔNG THẤY MẶT'}  {km.thoi_gian_ms:.0f} ms"
        if v_mau is not None:
            dong += f"  Sim_KM = {sim_km(v, v_mau):.3f}"
        print(dong)
    cap.release()
    if tg:
        tg = np.array(tg)
        print(f"\nTrung bình {tg.mean():.0f} ms, P95 {np.percentile(tg, 95):.0f} ms")


# =============================================================== ĐĂNG KÝ
def lenh_dang_ky(a):
    km = NhanDienKhuonMat()
    anh = [cv2.imread(f) for f in doc_anh_thu_muc(a.thu_muc)]
    v, so = km.vector_mau(anh)
    if v is None:
        raise SystemExit("Không thấy mặt trong ảnh nào")
    np.save(a.ra, v)
    print(f"Đã lưu vector mẫu ({so}/{len(anh)} ảnh dùng được) vào {a.ra}")


def main():
    ap = argparse.ArgumentParser(description="Nhận diện khuôn mặt (buffalo_sc)")
    sub = ap.add_subparsers(dest="lenh", required=True)

    p = sub.add_parser("chon-nguong", help="tính ngưỡng Sim_KM từ ảnh theo người")
    p.add_argument("--thu-muc", default="mat")
    p.add_argument("--ra", default="diem_cap.npz")
    p.set_defaults(ham=lenh_chon_nguong)

    p = sub.add_parser("camera", help="thử nhận mặt với camera")
    p.add_argument("--camera", type=int, default=0)
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--mau", default=None, help="ảnh mẫu để tính Sim_KM")
    p.set_defaults(ham=lenh_camera)

    p = sub.add_parser("dang-ky", help="tạo vector mẫu từ thư mục ảnh của 1 người")
    p.add_argument("--thu-muc", required=True)
    p.add_argument("--ra", required=True)
    p.set_defaults(ham=lenh_dang_ky)

    a = ap.parse_args()
    a.ham(a)


if __name__ == "__main__":
    main()
