"""
Trạm đăng ký khuôn mặt OFFLINE (chạy trên laptop ban quản lý) - Nhóm Nhà xe IT.

Ý tưởng: ảnh khuôn mặt KHÔNG BAO GIỜ rời khỏi máy quản lý. Tool chụp/đọc ảnh,
tính vector 512 chiều bằng InsightFace buffalo_sc (dùng lại edge-pi/khuon_mat.py
nên vector tương thích 100% với Pi ở cổng), rồi chỉ gửi JSON vector lên server.

------------------------------------------------------------------ LỆNH
  Chụp 20 ảnh theo 6 phase (cửa sổ camera, Space = chụp, R = chụp lại, Q = thoát):
    python tram_dang_ky.py chup --ten nhan

  Tính vector từ ảnh (thư mục hoặc danh sách file) -> JSON (tối đa 5 vector):
    python tram_dang_ky.py tinh mat/nhan --ra vector/nhan.json

  Xem danh sách cư dân trên server (kèm số vector FaceID đang có):
    python tram_dang_ky.py ds

  Gửi vector cho cư dân ĐÃ đăng ký (mặc định thay thế vector cũ, --them để thêm):
    python tram_dang_ky.py tai-len vector/nhan.json --user-id 12

  Đăng ký giữ xe MỚI kèm vector:
    python tram_dang_ky.py dang-ky-moi vector/nhan.json --ho-ten "Hồ Thiện Nhân" \\
        --can-ho "P.1204 - Tòa A" --the A1B2C3D4 --bien-so 59X1-12345

  Làm hết 1 lần (chụp -> tính -> gửi cho cư dân đã có):
    python tram_dang_ky.py tat-ca --ten nhan --user-id 12

File JSON cũng có thể chọn trực tiếp ở mục "Vector khuôn mặt" trên trang web quản trị.

------------------------------------------------------------------ CẤU HÌNH
  registration-tool/.env (hoặc biến môi trường):
    SERVER_URL=https://<ten-du-an>.vercel.app
    ADMIN_KEY=<giống ADMIN_KEY của backend>
"""
import argparse
import datetime as dt
import json
import math
import os
import platform
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import cv2
import numpy as np

THU_MUC_TOOL = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(THU_MUC_TOOL, "..", "edge-pi"))
from khuon_mat import DET_SIZE, GOI_MO_HINH, NhanDienKhuonMat, sim_km  # noqa: E402

NGUONG = 0.35            # ngưỡng Sim_KM của buffalo_sc trên C270 (báo cáo mục 4.4.1)
SO_VECTOR_TOI_DA = 5     # server nhận tối đa 5 vector / cư dân
DUOI_ANH = (".jpg", ".jpeg", ".png", ".bmp")

# Giống edge-pi/chup_mat.py: (tên phase, việc cần chuẩn bị, tư thế từng ảnh)
PHASE = [
    ("1. Den sang, khong mu", "Ngồi đúng vị trí, BẬT ĐÈN SÁNG, không đội mũ",
     ["Nhin thang"] * 4),
    ("2. Quay mat sang TRAI", "Quay mặt nhẹ sang TRÁI khoảng 20-30 độ (vẫn thấy cả 2 mắt)",
     ["Quay mat sang TRAI"] * 3),
    ("3. Quay mat sang PHAI", "Quay mặt nhẹ sang PHẢI khoảng 20-30 độ (vẫn thấy cả 2 mắt)",
     ["Quay mat sang PHAI"] * 3),
    ("4. Doi mu bao hiem", "ĐỘI MŨ BẢO HIỂM (nửa đầu hoặc 3/4, lật kính lên)",
     ["Mu - nhin thang", "Mu - nhin thang", "Mu - quay TRAI", "Mu - quay PHAI"]),
    ("5. Den yeu, khong mu", "BỎ MŨ và TẮT BỚT ĐÈN",
     ["Den yeu - nhin thang", "Den yeu - nhin thang", "Den yeu - quay TRAI", "Den yeu - quay PHAI"]),
    ("6. Den yeu + mu", "ĐỘI MŨ LẠI (vẫn để đèn yếu)",
     ["Den yeu + mu - nhin thang", "Den yeu + mu - nhin thang"]),
]
DS_ANH = [(p, cb, tt) for p, cb, ds in PHASE for tt in ds]


# ============================================================ TIỆN ÍCH
def doc_anh(duong_dan):
    """cv2.imread không đọc được đường dẫn có dấu tiếng Việt trên Windows."""
    data = np.fromfile(duong_dan, dtype=np.uint8)
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def ghi_anh(duong_dan, anh):
    ok, buf = cv2.imencode(os.path.splitext(duong_dan)[1] or ".jpg", anh)
    if ok:
        buf.tofile(duong_dan)
    return ok


def liet_ke_anh(nguon):
    """nguon: danh sách thư mục và/hoặc file ảnh -> danh sách file đã sắp xếp."""
    ds = []
    for n in nguon:
        if os.path.isdir(n):
            ds += sorted(
                os.path.join(n, ten_f)
                for ten_f in os.listdir(n)
                if os.path.isfile(os.path.join(n, ten_f)) and ten_f.lower().endswith(DUOI_ANH)
            )
        elif os.path.isfile(n):
            ds.append(n)
        else:
            print(f"  ! Bỏ qua (không tồn tại): {n}")
    return ds


def mo_camera(chi_so):
    if platform.system() == "Windows":
        cap = cv2.VideoCapture(chi_so, cv2.CAP_DSHOW)       # MSMF trên Windows mở rất chậm
    elif platform.system() == "Linux":
        cap = cv2.VideoCapture(chi_so, cv2.CAP_V4L2)
    else:
        cap = cv2.VideoCapture(chi_so)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    if not cap.isOpened():
        raise SystemExit(f"Không mở được camera {chi_so}. Thử --camera 1 hoặc kiểm tra app khác đang dùng camera.")
    return cap


def doc_env():
    """Đọc registration-tool/.env (KEY=VALUE) nếu có; biến môi trường thật được ưu tiên."""
    p = os.path.join(THU_MUC_TOOL, ".env")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for dong in f:
                dong = dong.strip()
                if dong and not dong.startswith("#") and "=" in dong:
                    k, v = dong.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# ============================================================ CHỤP ẢNH
def chup(ten, chi_so_camera=0, km=None):
    """Chụp 20 ảnh theo 6 phase vào registration-tool/mat/<ten>/. Trả về thư mục ảnh."""
    if (not ten.strip() or ten in (".", "..") or "/" in ten or "\\" in ten or "\0" in ten
            or (os.name == "nt" and (":" in ten or ten.endswith((".", " "))))):
        raise SystemExit("Tên thư mục ảnh không hợp lệ")
    base_mat = os.path.abspath(os.path.join(THU_MUC_TOOL, "mat"))
    thu_muc = os.path.abspath(os.path.join(base_mat, ten))
    if (os.path.commonpath([base_mat, thu_muc]) != base_mat or thu_muc == base_mat
            or os.path.normcase(os.path.dirname(os.path.realpath(thu_muc)))
            != os.path.normcase(os.path.realpath(base_mat))):
        raise SystemExit("Tên thư mục ảnh không hợp lệ")
    km = km or NhanDienKhuonMat()
    cap = mo_camera(chi_so_camera)
    os.makedirs(thu_muc, exist_ok=True)
    da_luu_tru_anh_cu = False
    cua_so = f"Tram dang ky - {ten}  (Space: chup | R: chup lai | Q: thoat)"
    cv2.namedWindow(cua_so, cv2.WINDOW_NORMAL)

    print(f"Chụp {len(DS_ANH)} ảnh cho '{ten}'. Không đeo khẩu trang, không dùng mũ fullface.")
    i, phase_truoc, mat, dem, loi_doc = 0, None, [], 0, 0
    thong_bao, han_thong_bao = "", 0.0
    while i < len(DS_ANH):
        phase, chuan_bi, tu_the = DS_ANH[i]
        if phase != phase_truoc:
            print(f"\n===== PHASE {phase} =====\n>>> Chuẩn bị: {chuan_bi}")
            phase_truoc = phase
        ok, khung = cap.read()
        if not ok:
            loi_doc += 1
            if loi_doc >= 100:
                cap.release()
                cv2.destroyAllWindows()
                raise SystemExit("Mất tín hiệu camera")
            continue
        loi_doc = 0
        dem += 1
        if dem % 3 == 0:                      # phát hiện mặt mỗi 3 khung cho mượt
            mat = km.app.get(khung)
        hien = khung.copy()
        for f in mat:
            x1, y1, x2, y2 = f.bbox.astype(int)
            cv2.rectangle(hien, (x1, y1), (x2, y2), (0, 255, 0), 2)
        cv2.rectangle(hien, (0, 0), (hien.shape[1], 70), (0, 0, 0), -1)
        cv2.putText(hien, f"[{i+1:02d}/{len(DS_ANH)}] Phase {phase}", (10, 28),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        cv2.putText(hien, tu_the, (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        if time.time() < han_thong_bao:
            cv2.putText(hien, thong_bao, (10, hien.shape[0] - 20),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2)
        cv2.imshow(cua_so, hien)

        phim = cv2.waitKey(1) & 0xFF
        if phim in (ord("q"), 27):
            break
        if phim in (ord("r"), ord("R")) and i > 0:
            i -= 1
            phase_truoc = DS_ANH[i][0]
            print(f"   Chụp lại ảnh {i+1:02d}: {DS_ANH[i][2]}")
        elif phim in (32, 13):                # Space / Enter
            mat_ngay = km.app.get(khung)
            if not mat_ngay:
                thong_bao, han_thong_bao = "KHONG THAY MAT - chup lai", time.time() + 1.5
                print("   ! Không thấy mặt, chưa lưu")
                continue
            if len(mat_ngay) > 1:
                print("   ! Có nhiều mặt trong khung, tool sẽ lấy mặt lớn nhất")
            ten_file = os.path.join(thu_muc, f"{i+1:02d}.jpg")
            if i == 0 and not da_luu_tru_anh_cu:
                anh_cu = liet_ke_anh([thu_muc])
                if anh_cu:
                    thu_muc_cu = os.path.join(thu_muc, f"_cu_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}")
                    os.makedirs(thu_muc_cu, exist_ok=True)
                    for f in anh_cu:
                        shutil.move(f, os.path.join(thu_muc_cu, os.path.basename(f)))
                    print(f"Đã chuyển {len(anh_cu)} ảnh cũ sang {thu_muc_cu}")
                da_luu_tru_anh_cu = True
            ghi_anh(ten_file, khung)
            print(f"   Đã chụp {os.path.basename(ten_file)}")
            thong_bao, han_thong_bao = f"Da chup {i+1:02d}.jpg", time.time() + 0.8
            i += 1
    cap.release()
    cv2.destroyAllWindows()
    print(f"\nXong: {thu_muc} có {i} ảnh mới. Nhớ BẬT LẠI ĐÈN cho người tiếp theo.")
    return thu_muc


# ============================================================ TÍNH VECTOR
def chuan_hoa(v):
    return v / np.linalg.norm(v)


def tinh_vector(nguon, so_vector=SO_VECTOR_TOI_DA, km=None, ten=None):
    """Tính tối đa `so_vector` vector đại diện từ ảnh của 1 người.

    Ảnh xếp theo thứ tự phase nên chia thành các nhóm liên tiếp, mỗi nhóm lấy
    trung bình rồi chuẩn hóa (giống vector_mau) -> mỗi vector đại diện cho một
    điều kiện (thẳng/nghiêng/mũ/đèn yếu). Server lấy độ giống CAO NHẤT trong các
    vector nên nhiều điều kiện giúp giảm từ chối nhầm.
    Ảnh lệch hẳn so với vector trung bình (< NGUONG) bị loại vì có thể chụp nhầm người."""
    files = liet_ke_anh(nguon)
    if not files:
        raise SystemExit("Không có ảnh nào để tính vector")
    try:
        return tinh_vector_tu_anh(((f, doc_anh(f)) for f in files), so_vector, km, ten, ghi=print)
    except ValueError as e:
        raise SystemExit(str(e))


def tinh_vector_tu_anh(ds_anh, so_vector=SO_VECTOR_TOI_DA, km=None, ten=None, ghi=print):
    """Lõi của tinh_vector, dùng chung cho CLI và Web UI.
    ds_anh: các cặp (tên ảnh, ảnh BGR hoặc None nếu đọc lỗi), theo thứ tự phase.
    ghi: hàm nhận 1 dòng thông báo. Lỗi dữ liệu -> ValueError."""
    km = km or NhanDienKhuonMat()
    vecs, dung, tong = [], [], 0
    for f, anh in ds_anh:
        tong += 1
        if anh is None:
            ghi(f"  ! Không đọc được ảnh: {f}")
            continue
        v = km.vector(anh)
        if v is None:
            ghi(f"  ! Không thấy mặt: {f}")
            continue
        vecs.append(np.asarray(v, dtype=np.float32))
        dung.append(f)
    if not tong:
        raise ValueError("Không có ảnh nào để tính vector")
    if not vecs:
        raise ValueError("Không thấy mặt trong ảnh nào")

    mau = chuan_hoa(np.mean(vecs, axis=0))
    giu = [(f, v) for f, v in zip(dung, vecs) if sim_km(v, mau) >= NGUONG]
    for f, v in zip(dung, vecs):
        if sim_km(v, mau) < NGUONG:
            ghi(f"  ! Loại ảnh lệch (Sim_KM với mẫu = {sim_km(v, mau):.3f}): {f}")
    if len(giu) < max(1, len(vecs) // 2):
        raise ValueError("Quá nhiều ảnh bị loại - có thể lẫn ảnh nhiều người, kiểm tra lại")

    vecs = [v for _, v in giu]
    mau = chuan_hoa(np.mean(vecs, axis=0))
    k = max(1, min(so_vector, SO_VECTOR_TOI_DA, len(vecs)))
    nhom = np.array_split(np.arange(len(vecs)), k)
    ket_qua = [chuan_hoa(np.mean([vecs[j] for j in g], axis=0)) for g in nhom]

    diem = [sim_km(v, mau) for v in vecs]
    ghi(f"\nẢnh dùng được: {len(vecs)}/{tong}")
    ghi(f"Sim_KM từng ảnh với vector trung bình: thấp nhất {min(diem):.3f}, trung bình {np.mean(diem):.3f}")
    for idx, (g, v) in enumerate(zip(nhom, ket_qua), 1):
        ghi(f"  Vector {idx}: từ {len(g)} ảnh ({os.path.basename(giu[g[0]][0])}..{os.path.basename(giu[g[-1]][0])}),"
            f" Sim_KM với mẫu {sim_km(v, mau):.3f}")

    return {
        "model": GOI_MO_HINH,
        "det_size": list(DET_SIZE),
        "dim": int(ket_qua[0].shape[0]),
        "threshold": NGUONG,
        "nguoi": ten,
        "so_anh_dung": len(vecs),
        "tong_anh": tong,
        "tao_luc": dt.datetime.now().isoformat(timespec="seconds"),
        "face_embeddings": [[round(float(x), 7) for x in v] for v in ket_qua],
    }


def luu_json(du_lieu, duong_dan):
    os.makedirs(os.path.dirname(os.path.abspath(duong_dan)), exist_ok=True)
    with open(duong_dan, "w", encoding="utf-8") as f:
        json.dump(du_lieu, f, ensure_ascii=False)
    print(f"Đã lưu {len(du_lieu['face_embeddings'])} vector vào {duong_dan}")


def _la_so_hop_le(x):
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return False
    try:
        v = float(x)
    except OverflowError:
        return False
    return math.isfinite(v) and abs(v) <= 3.4028234e38


def doc_json(duong_dan):
    with open(duong_dan, encoding="utf-8") as f:
        d = json.load(f)
    vs = (d.get("face_embeddings") or d.get("embeddings")) if isinstance(d, dict) else d
    if not vs or not all(
        isinstance(v, list)
        and len(v) == 512
        and all(_la_so_hop_le(x) for x in v)
        for v in vs
    ):
        raise SystemExit(f"{duong_dan}: không có vector 512 chiều hợp lệ")
    if isinstance(d, dict) and d.get("model") not in (None, GOI_MO_HINH):
        raise SystemExit(f"{duong_dan}: vector từ mô hình {d.get('model')}, cần {GOI_MO_HINH}")
    if len(vs) > SO_VECTOR_TOI_DA:
        print(f"  ! Cảnh báo: {duong_dan} có {len(vs)} vector, chỉ lấy {SO_VECTOR_TOI_DA} vector đầu.")
    return vs[:SO_VECTOR_TOI_DA]


# ============================================================ GỌI SERVER
class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Chặn redirect sang HTTP từ xa hoặc khác origin để không rò X-Admin-Key."""
    def __init__(self, expected_origin):
        super().__init__()
        self._expected_origin = expected_origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlparse(urllib.parse.urljoin(req.full_url, newurl))
        is_local = target.hostname in ("localhost", "127.0.0.1", "::1")
        if (target.scheme != "https" and not is_local) or (target.scheme, target.netloc) != self._expected_origin:
            raise urllib.error.URLError(f"Từ chối redirect không an toàn sang {target.scheme}://{target.netloc}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def goi_api(phuong_thuc, duong_dan, body=None):
    doc_env()
    server = os.getenv("SERVER_URL", "").rstrip("/")
    key = os.getenv("ADMIN_KEY", "")
    if not server or not key:
        raise SystemExit("Thiếu SERVER_URL hoặc ADMIN_KEY (đặt trong registration-tool/.env)")
    parsed = urllib.parse.urlparse(server)
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("SERVER_URL từ xa phải dùng HTTPS (chỉ cho phép HTTP với localhost/127.0.0.1)")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(server + duong_dan, data=data, method=phuong_thuc, headers={
        "Content-Type": "application/json",
        "X-Admin-Key": key,
        "User-Agent": "NhaXeIT-RegistrationTool/1.0",
    })
    opener = urllib.request.build_opener(_SafeRedirectHandler((parsed.scheme, parsed.netloc)))
    try:
        with opener.open(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        try:
            chi_tiet = json.loads(e.read().decode("utf-8")).get("detail")
        except Exception:
            chi_tiet = e.reason
        raise SystemExit(f"Server trả lỗi {e.code}: {chi_tiet}")
    except urllib.error.URLError as e:
        raise SystemExit(f"Không kết nối được {server}: {e.reason}")


def tai_len(vectors, user_id, thay_the=True):
    kq = goi_api("POST", f"/api/residents/{user_id}/face",
                 {"face_embeddings": vectors, "replace": thay_the})
    print(f"{kq.get('message')} Đã gửi {kq.get('face_vectors_saved')} vector, "
          f"cư dân hiện có {kq.get('face_count')} vector.")


# ============================================================ LỆNH
def lenh_chup(a):
    chup(a.ten, a.camera)


def lenh_tinh(a):
    ten = a.ten or os.path.basename(os.path.normpath(a.nguon[0]))
    ra = a.ra or os.path.join(THU_MUC_TOOL, "vector", f"{ten}.json")
    luu_json(tinh_vector(a.nguon, a.so_vector, ten=ten), ra)


def lenh_ds(a):
    ds = goi_api("GET", "/api/residents")
    print(f"{'ID':>4}  {'Họ tên':<25} {'Căn hộ':<16} {'Biển số':<12} {'Thẻ':<12} FaceID")
    for r in ds:
        print(f"{r['user_id']:>4}  {(r['full_name'] or '')[:25]:<25} {(r['apartment'] or '')[:16]:<16} "
              f"{(r.get('plate_number') or ''):<12} {(r.get('uid_rfid') or ''):<12} {r.get('face_count', '?')}")


def lenh_tai_len(a):
    tai_len(doc_json(a.file), a.user_id, not a.them)


def lenh_dang_ky_moi(a):
    kq = goi_api("POST", "/api/register-parking", {
        "full_name": a.ho_ten, "apartment": a.can_ho, "phone": a.sdt,
        "uid_rfid": a.the.strip().upper(), "plate_number": a.bien_so, "vehicle_type": a.loai_xe,
        "face_embeddings": doc_json(a.file),
    })
    print(f"{kq.get('message')} user_id={kq.get('user_id')}, đã lưu {kq.get('face_vectors_saved')} vector.")


def lenh_tat_ca(a):
    km = NhanDienKhuonMat()
    thu_muc = chup(a.ten, a.camera, km)
    du_lieu = tinh_vector([thu_muc], a.so_vector, km, ten=a.ten)
    luu_json(du_lieu, os.path.join(THU_MUC_TOOL, "vector", f"{a.ten}.json"))
    tai_len(du_lieu["face_embeddings"], a.user_id, not a.them)


def main():
    ap = argparse.ArgumentParser(description="Trạm đăng ký khuôn mặt offline (buffalo_sc, 512 chiều)")
    sub = ap.add_subparsers(dest="lenh", required=True)

    p = sub.add_parser("chup", help="chụp 20 ảnh theo 6 phase")
    p.add_argument("--ten", required=True, help="tên thư mục (không dấu), vd: nhan")
    p.add_argument("--camera", type=int, default=0)
    p.set_defaults(ham=lenh_chup)

    p = sub.add_parser("tinh", help="tính vector từ ảnh -> file JSON")
    p.add_argument("nguon", nargs="+", help="thư mục ảnh và/hoặc file ảnh của 1 người")
    p.add_argument("--ra", help="file JSON (mặc định vector/<ten>.json)")
    p.add_argument("--ten")
    p.add_argument("--so-vector", type=int, default=SO_VECTOR_TOI_DA)
    p.set_defaults(ham=lenh_tinh)

    p = sub.add_parser("ds", help="danh sách cư dân trên server")
    p.set_defaults(ham=lenh_ds)

    p = sub.add_parser("tai-len", help="gửi vector cho cư dân đã đăng ký")
    p.add_argument("file")
    p.add_argument("--user-id", type=int, required=True)
    p.add_argument("--them", action="store_true", help="thêm vào vector cũ thay vì thay thế")
    p.set_defaults(ham=lenh_tai_len)

    p = sub.add_parser("dang-ky-moi", help="đăng ký giữ xe mới kèm vector")
    p.add_argument("file")
    p.add_argument("--ho-ten", required=True)
    p.add_argument("--can-ho", required=True)
    p.add_argument("--sdt")
    p.add_argument("--the", required=True, help="UID thẻ RFID")
    p.add_argument("--bien-so", required=True)
    p.add_argument("--loai-xe", default="xe máy")
    p.set_defaults(ham=lenh_dang_ky_moi)

    p = sub.add_parser("tat-ca", help="chụp -> tính -> gửi cho cư dân đã có")
    p.add_argument("--ten", required=True)
    p.add_argument("--user-id", type=int, required=True)
    p.add_argument("--camera", type=int, default=0)
    p.add_argument("--so-vector", type=int, default=SO_VECTOR_TOI_DA)
    p.add_argument("--them", action="store_true")
    p.set_defaults(ham=lenh_tat_ca)

    a = ap.parse_args()
    a.ham(a)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")       # in tiếng Việt trên console Windows
    main()
