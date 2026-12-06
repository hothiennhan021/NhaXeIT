"""
Cửa sổ demo cho Nhà xe IT: 1 ô camera trực tiếp để căn chỉnh + 1 ô lệnh giống terminal.
Dùng lại nguyên logic của demo.py (không sửa demo.py).

Chạy trên màn hình của Pi (HDMI hoặc VNC), trong ~/nhaxe:
    python demo_gui.py --cam 0
Chạy từ SSH thì thêm DISPLAY:
    DISPLAY=:0 python demo_gui.py --cam 0

Thu bộ ảnh có xem trước (thay cho `demo.py thu-anh`):
    DISPLAY=:0 python demo_gui.py --thu-anh --cam 0 --the 002 --ra bo_anh

Lệnh: V <thẻ> = xe vào | R <thẻ> = xe ra | B = xe trong bãi | Q = thoát
      T [biển] = thử đọc biển | M <thẻ> = thử so khuôn mặt (2 lệnh thử KHÔNG ghi nhật ký)
Khung hình xem trước TẠM DỪNG trong lúc xử lý 1 lượt, để không làm chậm mô hình
(thời gian đo vẫn so sánh được với demo.py).
"""
import argparse
import atexit
import contextlib
import io
import queue
import sys
import tempfile
import threading
import time
import tkinter as tk

import cv2

RONG_XEM, CAO_XEM = 640, 360         # cỡ khung xem trước (ảnh gốc 1280x720)
NHIP_MS = 100                        # ~10 khung/giây cho xem trước


class GhiRaHaiNoi(io.TextIOBase):
    """Mọi thứ demo.py in ra: đưa vào ô lệnh, đồng thời in ra terminal (để tee lưu log)."""
    def __init__(self, q):
        self.q = q

    def write(self, s):
        self.q.put(s)
        sys.__stdout__.write(s)
        sys.__stdout__.flush()
        return len(s)


class App:
    def __init__(self, root, cam):
        self.root, self.cam = root, cam
        self.d, self.ban, self.dang_dong = None, True, False
        self._khoa_xem = threading.Lock()
        self._khoa_cam_worker = threading.Lock()
        self._dang_lay_khung = False
        self._ket_qua_xem = None
        self._phien_lenh = 0
        self.q = queue.Queue()
        self.ra = GhiRaHaiNoi(self.q)

        root.title("Demo Nhà xe IT")
        root.configure(bg="#1e1e1e")
        self.o_cam = tk.Label(root, bg="black", width=RONG_XEM, height=CAO_XEM)
        self.o_cam.pack(padx=8, pady=(8, 4))
        self.trang_thai = tk.Label(root, text="Đang tải mô hình và mở camera...", fg="#f0c674",
                                   bg="#1e1e1e", font=("DejaVu Sans", 14, "bold"))
        self.trang_thai.pack(pady=2)
        self.o_log = tk.Text(root, height=12, width=88, bg="black", fg="#d0d0d0",
                             insertbackground="white", font=("DejaVu Sans Mono", 10),
                             state="disabled", wrap="word")
        self.o_log.tag_config("dat", foreground="#5fd75f")
        self.o_log.tag_config("tu_choi", foreground="#ff5f5f")
        self.o_log.tag_config("lenh", foreground="#87afff")
        self.o_log.pack(padx=8)
        hang = tk.Frame(root, bg="#1e1e1e")
        hang.pack(fill="x", padx=8, pady=(4, 8))
        tk.Label(hang, text=">", fg="white", bg="#1e1e1e", font=("DejaVu Sans Mono", 12)).pack(side="left")
        self.o_lenh = tk.Entry(hang, bg="black", fg="white", insertbackground="white",
                               font=("DejaVu Sans Mono", 12))
        self.o_lenh.pack(side="left", fill="x", expand=True)
        self.o_lenh.bind("<Return>", self.nhan_lenh)
        self.o_lenh.focus_set()
        root.protocol("WM_DELETE_WINDOW", self.thoat)

        self.ghi("Lệnh: V <thẻ> = xe vào | R <thẻ> = xe ra | B = xe trong bãi | Q = thoát\n"
                 "      T [biển] = thử đọc biển | M <thẻ> = thử so mặt (không ghi nhật ký)\n")
        threading.Thread(target=self.khoi_dong, daemon=True).start()
        root.after(NHIP_MS, self.nhip)

    # ------------------------------------------------------------ luồng phụ
    def khoi_dong(self):
        from demo import Demo
        with contextlib.redirect_stdout(self.ra):
            try:
                self.d = Demo(self.cam, None)
            except SystemExit as e:
                print(f"LỖI: {e}")
                return
        self.ban = False

    def xu_ly(self, ham, the):
        with self._khoa_cam_worker:
            pass
        with contextlib.redirect_stdout(self.ra):
            try:
                ham(the)
            except Exception as e:                        # không để cửa sổ bị treo
                print(f"LỖI: {type(e).__name__}: {e}")
        self.ban = False

    def thu_bien(self, bien_dung):
        """Đọc biển trên khung hiện tại để căn chỉnh; không ghi nhật ký, không đổi bãi xe."""
        from nhan_dien_bien_so import sim_bs
        with self._khoa_cam_worker:
            pass
        with contextlib.redirect_stdout(self.ra):
            try:
                kq = self.d.bs.chay(self.d.cam_bien.chup())
                if not kq["thay_bien"]:
                    print("  [thử biển] KHÔNG THẤY BIỂN – đưa biển vào giữa khung, cách ~1 m")
                else:
                    dong = (f"  [thử biển] {kq['bien_so']} | định dạng {'đúng' if kq['dung_dinh_dang'] else 'SAI'}"
                            f" | tin cậy biển {kq['tin_cay_bien']}, ký tự {kq['tin_cay_ky_tu_tb']}")
                    if bien_dung:
                        dong += f" | Sim_BS {sim_bs(kq['bien_so'], bien_dung.upper()):.3f}"
                    print(dong)
            except Exception as e:
                print(f"LỖI: {type(e).__name__}: {e}")
        self.ban = False

    def thu_mat(self, the):
        """So khuôn mặt trên khung hiện tại với vector mẫu của thẻ; không ghi nhật ký."""
        from khuon_mat import sim_km
        with self._khoa_cam_worker:
            pass
        with contextlib.redirect_stdout(self.ra):
            try:
                v_mau = self.d.mau.get(the)
                if v_mau is None:
                    print(f"  [thử mặt] thẻ {the} chưa có vector mẫu")
                else:
                    _, v, ms = self.d.lay_mat(self.d.cam_mat.chup())
                    print("  [thử mặt] KHÔNG THẤY MẶT" if v is None else
                          f"  [thử mặt] Sim_KM với mẫu thẻ {the} = {sim_km(v, v_mau):.3f} ({ms:.0f} ms)")
            except Exception as e:
                print(f"LỖI: {type(e).__name__}: {e}")
        self.ban = False

    # ------------------------------------------------------------ luồng giao diện
    def ghi(self, s, tag=None):
        self.o_log.configure(state="normal")
        for dong in s.splitlines(keepends=True):
            t = tag
            if t is None and ("CHO VÀO" in dong or "CHO RA" in dong):
                t = "dat"
            elif t is None and ("TỪ CHỐI" in dong or "LỖI" in dong):
                t = "tu_choi"
            self.o_log.insert("end", dong, t)
        self.o_log.see("end")
        self.o_log.configure(state="disabled")

    def _bat_dau_lenh(self):
        with self._khoa_xem:
            self._phien_lenh += 1
            self._ket_qua_xem = None
        self.ban = True

    def _lay_khung_nen(self, phien):
        kq = None
        try:
            with self._khoa_cam_worker:
                khung_goc = self.d.cam_bien.chup()
                khung = cv2.resize(khung_goc, (RONG_XEM, CAO_XEM))
                h, w = khung.shape[:2]
                cv2.line(khung, (w // 2, 0), (w // 2, h), (80, 80, 80), 1)   # đường gióng giữa
                ok, ppm = cv2.imencode(".ppm", khung)
                kq = ("ok", (ppm.tobytes(), w, h)) if ok else ("skip", None)
        except BaseException as e:                      # noqa: BLE001 – CameraNen.chup có thể ném SystemExit
            kq = ("err", str(e))
        finally:
            with self._khoa_xem:
                if kq is not None and phien == self._phien_lenh and not self.ban:
                    self._ket_qua_xem = kq
                self._dang_lay_khung = False

    def nhip(self):
        while not self.q.empty():
            s = self.q.get()
            self.ghi(s)
            if "CHO VÀO" in s or "CHO RA" in s:
                self.trang_thai.configure(text=s.split("→")[-1].split("|")[0].strip(), fg="#5fd75f")
            elif "TỪ CHỐI" in s:
                self.trang_thai.configure(text=s.split("→")[-1].split("|")[0].strip(), fg="#ff5f5f")
        if self.d is not None and not self.ban and not self.dang_dong:
            with self._khoa_xem:
                kq_xem, self._ket_qua_xem = self._ket_qua_xem, None
                if not self._dang_lay_khung:
                    self._dang_lay_khung = True
                    phien = self._phien_lenh
                    threading.Thread(target=self._lay_khung_nen, args=(phien,), daemon=True).start()
            if kq_xem is not None:
                loai, du_lieu = kq_xem
                if loai == "err":
                    self.trang_thai.configure(text=f"Đang chờ camera phục hồi ({du_lieu})...", fg="#ff5f5f")
                elif loai == "ok":
                    ppm_bytes, w, h = du_lieu
                    self.anh = tk.PhotoImage(data=ppm_bytes, format="PPM")
                    self.o_cam.configure(image=self.anh, width=w, height=h)
                    chu = self.trang_thai.cget("text")
                    if chu.startswith("Đang"):
                        self.trang_thai.configure(text="Sẵn sàng – nhập lệnh", fg="#f0c674")
                    elif chu.startswith("ĐANG XỬ LÝ"):
                        self.trang_thai.configure(text="Lỗi – xem ô lệnh bên dưới", fg="#ff5f5f")
                    elif chu.startswith("ĐANG THỬ"):
                        self.trang_thai.configure(text="Thử xong – xem ô lệnh bên dưới", fg="#f0c674")
        if not self.dang_dong:
            self.root.after(NHIP_MS, self.nhip)

    def nhan_lenh(self, _=None):
        p = self.o_lenh.get().strip().split()
        self.o_lenh.delete(0, "end")
        if not p:
            return
        self.ghi("> " + " ".join(p) + "\n", "lenh")
        lenh = p[0].upper()
        if lenh == "Q":
            return self.thoat()
        if self.d is None or self.ban:
            return self.ghi("Đang bận, đợi lượt trước xong rồi nhập lại.\n", "tu_choi")
        if lenh == "B":
            if not self.d.bai_xe:
                self.ghi("  (bãi trống)\n")
            for the, l in self.d.bai_xe.items():
                self.ghi(f"  {the}: {l['bien_so'] or '(không lưu biển)'} vào lúc {l['gio_vao']}\n")
            return
        if lenh == "T" and len(p) <= 2:
            self._bat_dau_lenh()
            self.trang_thai.configure(text="ĐANG THỬ ĐỌC BIỂN...", fg="#f0c674")
            threading.Thread(target=self.thu_bien, args=(p[1] if len(p) == 2 else None,), daemon=True).start()
            return
        if lenh == "M" and len(p) == 2:
            self._bat_dau_lenh()
            self.trang_thai.configure(text="ĐANG THỬ SO MẶT...", fg="#f0c674")
            threading.Thread(target=self.thu_mat, args=(p[1],), daemon=True).start()
            return
        if lenh in ("V", "R") and len(p) == 2:
            self._bat_dau_lenh()                                  # tạm dừng xem trước & hủy khung tồn đọng
            self.trang_thai.configure(text=f"ĐANG XỬ LÝ {lenh} {p[1]}...", fg="#f0c674")
            ham = self.d.xe_vao if lenh == "V" else self.d.xe_ra
            threading.Thread(target=self.xu_ly, args=(ham, p[1]), daemon=True).start()
        else:
            self.ghi("Sai lệnh\n", "tu_choi")

    def thoat(self):
        if self.dang_dong:
            return
        self.dang_dong = True
        if self.d is not None:
            from demo import FILE_NHAT_KY, ram_da_dung_mb
            self.d.dong()
            print(f"RAM tiến trình cuối buổi: {ram_da_dung_mb():.0f} MB. Nhật ký: {FILE_NHAT_KY}")
        self.root.destroy()


class AppThuAnh:
    """Thu bộ ảnh có xem trước camera. Ảnh và kich_ban.txt giống hệt lệnh `demo.py thu-anh`
    (dùng lại TINH_HUONG và tao_kich_ban của demo.py), chỉ thêm cửa sổ để căn chỉnh.
    Enter = chụp | L = chụp lại ảnh vừa rồi | B = bỏ qua tình huống | Esc = dừng"""
    def __init__(self, root, cam, the, ra, so):
        import os
        from demo import TINH_HUONG
        from nhan_dien_bien_so import CameraNen
        self.os, self.root, self.the, self.ra, self.so = os, root, the, ra, so
        self.ds_th = TINH_HUONG
        self.ti, self.i, self.da_chup, self.xong = 0, 1, {}, False
        self._loi_xem = False
        self._khoa_xem = threading.Lock()
        self._khoa_cam_worker = threading.Lock()
        self._dang_lay_khung = False
        self._dang_chup_tinh = False
        self._luong_chup = None
        self._han_dong_mono = None
        self._tep_tam_dang_mo = set()
        self._ket_qua_xem = None
        self._ket_qua_chup = None
        atexit.register(self._don_tat_ca_tep_tam)
        root.title("Thu bộ ảnh – Nhà xe IT")
        root.configure(bg="#1e1e1e")
        self.tieu_de = tk.Label(root, fg="#f0c674", bg="#1e1e1e", font=("DejaVu Sans", 15, "bold"),
                                wraplength=640, justify="center")
        self.tieu_de.pack(padx=8, pady=(8, 2))
        self.dem = tk.Label(root, fg="white", bg="#1e1e1e", font=("DejaVu Sans", 13))
        self.dem.pack()
        self.o_cam = tk.Label(root, bg="black", width=RONG_XEM, height=CAO_XEM)
        self.o_cam.pack(padx=8, pady=4)
        self.trang_thai = tk.Label(root, text="Đang mở camera...", fg="#87afff", bg="#1e1e1e",
                                   font=("DejaVu Sans", 12))
        self.trang_thai.pack(pady=2)
        hang = tk.Frame(root, bg="#1e1e1e")
        hang.pack(pady=(2, 8))
        for chu, ham in (("Chụp (Enter)", self.chup), ("Chụp lại (L)", self.chup_lai),
                         ("Bỏ qua tình huống (B)", self.bo_qua), ("Dừng (Esc)", self.dung)):
            tk.Button(hang, text=chu, command=ham, font=("DejaVu Sans", 11)).pack(side="left", padx=4)
        root.bind("<Return>", lambda e: self.chup())
        for k in ("l", "L"):
            root.bind(k, lambda e: self.chup_lai())
        for k in ("b", "B"):
            root.bind(k, lambda e: self.bo_qua())
        root.bind("<Escape>", lambda e: self.dung())
        root.protocol("WM_DELETE_WINDOW", self.dung)
        root.update()
        self.cam = CameraNen(cam)                       # đợi 3 giây cho camera chỉnh sáng
        os.makedirs(ra, exist_ok=True)
        self.cap_nhat_chu("Sẵn sàng")
        root.after(NHIP_MS, self.nhip)

    def cap_nhat_chu(self, trang_thai=None):
        if self.xong:
            return
        ten, huong_dan, _ = self.ds_th[self.ti]
        self.tieu_de.configure(text=f"[{self.ti + 1}/{len(self.ds_th)}] {ten}: {huong_dan}")
        self.dem.configure(text=f"Ảnh {self.i}/{self.so} – đứng đúng tư thế rồi bấm Enter")
        if trang_thai:
            self.trang_thai.configure(text=trang_thai, fg="#87afff")

    def _lay_khung_nen(self):
        kq = None
        try:
            with self._khoa_cam_worker:
                if not self._dang_chup_tinh and not self.xong:
                    khung_goc = self.cam.chup()
                    khung = cv2.resize(khung_goc, (RONG_XEM, CAO_XEM))
                    h, w = khung.shape[:2]
                    cv2.line(khung, (w // 2, 0), (w // 2, h), (80, 80, 80), 1)
                    ok, ppm = cv2.imencode(".ppm", khung)
                    kq = ("ok", (ppm.tobytes(), w, h)) if ok else ("skip", None)
        except BaseException as e:                      # noqa: BLE001 – CameraNen.chup có thể ném SystemExit
            kq = ("err", str(e))
        finally:
            with self._khoa_xem:
                if kq is not None and not self._dang_chup_tinh:
                    self._ket_qua_xem = kq
                self._dang_lay_khung = False

    def _xoa_tep_tam(self, duong):
        if not duong:
            return
        try:
            self.os.remove(duong)
        except FileNotFoundError:
            pass
        except OSError:
            return
        with self._khoa_xem:
            self._tep_tam_dang_mo.discard(duong)

    def _don_tat_ca_tep_tam(self):
        with self._khoa_xem:
            ds_xoa = list(self._tep_tam_dang_mo)
        for duong in ds_xoa:
            self._xoa_tep_tam(duong)

    def _chup_tinh_nen(self, ten, idx_anh):
        time.sleep(0.3)                                 # tránh ảnh rung lúc vừa bấm phím (chạy ngoài luồng Tk)
        if self.xong:
            with self._khoa_xem:
                self._dang_chup_tinh = False
            return
        duong_tam = None
        try:
            with self._khoa_cam_worker:
                if self.xong:
                    with self._khoa_xem:
                        self._dang_chup_tinh = False
                    return
                anh_moi = self.cam.chup()
            if self.xong:
                with self._khoa_xem:
                    self._dang_chup_tinh = False
                return
        except BaseException as e:                      # noqa: BLE001 – CameraNen.chup có thể ném SystemExit
            with self._khoa_xem:
                if self.xong:
                    self._dang_chup_tinh = False
                else:
                    self._ket_qua_chup = ("err_cam", str(e))
            return

        ten_file = f"{ten}/{idx_anh:02d}.jpg"
        try:
            thu_muc_ten = self.os.path.join(self.ra, ten)
            self.os.makedirs(thu_muc_ten, exist_ok=True)
            duong_chinh = self.os.path.join(self.ra, ten_file)
            ok_enc, buf = cv2.imencode(".jpg", anh_moi)
            if not ok_enc:
                kq_chup = ("err_io", ten_file)
            else:
                # Tạo tệp .part độc quyền bằng mkstemp (O_CREAT|O_EXCL): không bao giờ cắt cụt tệp có sẵn,
                # không trùng đuôi .jpg/.jpeg/.png và chỉ xóa đúng tệp do chính lượt chụp này tạo ra.
                fd, duong_tam = tempfile.mkstemp(prefix=f".{idx_anh:02d}_", suffix=".part", dir=thu_muc_ten)
                with self._khoa_xem:
                    self._tep_tam_dang_mo.add(duong_tam)
                try:
                    with self.os.fdopen(fd, "wb") as fp:
                        fp.write(buf.tobytes())
                except Exception:
                    self._xoa_tep_tam(duong_tam)
                    duong_tam = None
                    raise
                kq_chup = ("ok", (ten, ten_file, duong_tam, duong_chinh))
        except Exception as e:                          # noqa: BLE001
            self._xoa_tep_tam(duong_tam)
            kq_chup = ("err_io", f"{ten_file} ({e})")
        can_xoa_huy = None
        with self._khoa_xem:
            if self.xong:
                if kq_chup[0] == "ok":
                    can_xoa_huy = kq_chup[1][2]
                self._dang_chup_tinh = False
            else:
                # Giữ _dang_chup_tinh = True cho tới khi luồng Tk (nhip) commit tệp tạm sang tệp chính và tăng self.i
                self._ket_qua_chup = kq_chup
        if can_xoa_huy:
            self._xoa_tep_tam(can_xoa_huy)

    def nhip(self):
        if self.xong:
            return
        with self._khoa_xem:
            kq_chup, self._ket_qua_chup = self._ket_qua_chup, None
            if kq_chup is not None:
                self._dang_chup_tinh = False
            kq_xem, self._ket_qua_xem = self._ket_qua_xem, None
            if not self._dang_lay_khung and not self._dang_chup_tinh:
                self._dang_lay_khung = True
                threading.Thread(target=self._lay_khung_nen, daemon=True).start()
        if kq_chup is not None:
            loai_c, dl_c = kq_chup
            if loai_c == "err_cam":
                self._loi_xem = True
                self.trang_thai.configure(text=f"Không chụp được ({dl_c}) – kiểm tra dây camera", fg="#ff5f5f")
            elif loai_c == "err_io":
                self.trang_thai.configure(text=f"Không ghi được {dl_c} – kiểm tra dung lượng đĩa", fg="#ff5f5f")
            elif loai_c == "ok":
                ten_c, ten_file_c, duong_tam_c, duong_chinh_c = dl_c
                try:
                    self.os.replace(duong_tam_c, duong_chinh_c)
                    with self._khoa_xem:
                        self._tep_tam_dang_mo.discard(duong_tam_c)
                except OSError:
                    threading.Thread(target=self._xoa_tep_tam, args=(duong_tam_c,), daemon=True).start()
                    self.trang_thai.configure(text=f"Không lưu được {ten_file_c} – kiểm tra quyền ghi", fg="#ff5f5f")
                else:
                    ds = self.da_chup.setdefault(ten_c, [])
                    if ten_file_c not in ds:
                        ds.append(ten_file_c)
                    msg = f"Đã chụp {ten_file_c}"
                    print(msg)
                    if self.i < self.so:
                        self.i += 1
                        self.cap_nhat_chu(msg)
                    else:
                        self.sang_tinh_huong_sau(msg + " – xong tình huống này")
                        if self.xong:
                            return
        if kq_xem is not None and kq_chup is None:
            loai, du_lieu = kq_xem
            if loai == "err":
                self._loi_xem = True
                self.trang_thai.configure(text=f"Lỗi đọc camera: {du_lieu}", fg="#ff5f5f")
            elif loai == "ok":
                if self._loi_xem:
                    self._loi_xem = False
                    self.trang_thai.configure(text="Camera đã hoạt động lại – sẵn sàng chụp", fg="#87afff")
                ppm_bytes, w, h = du_lieu
                self.anh = tk.PhotoImage(data=ppm_bytes, format="PPM")
                self.o_cam.configure(image=self.anh, width=w, height=h)
        if not self.xong:
            self.root.after(NHIP_MS, self.nhip)

    def chup(self):
        if self.xong:
            return
        with self._khoa_xem:
            if self._dang_chup_tinh:
                return
            self._dang_chup_tinh = True
            self._ket_qua_xem = None
        ten = self.ds_th[self.ti][0]
        self.trang_thai.configure(text=f"Đang chụp {ten}/{self.i:02d}.jpg...", fg="#f0c674")
        t_chup = threading.Thread(target=self._chup_tinh_nen, args=(ten, self.i), daemon=True)
        self._luong_chup = t_chup
        t_chup.start()

    def chup_lai(self):
        if self.xong:
            return
        with self._khoa_xem:
            if self._dang_chup_tinh:
                return
        ten = self.ds_th[self.ti][0]
        if self.i > 1:
            self.i -= 1
            self.cap_nhat_chu(f"Chụp lại ảnh {self.i:02d} của {ten} (bấm Enter)")
        elif self.ti > 0:                               # đang ở ảnh 1: quay về ảnh cuối của tình huống trước
            self.ti -= 1
            self.i = len(self.da_chup.get(self.ds_th[self.ti][0], [])) or 1
            self.cap_nhat_chu(f"Chụp lại ảnh {self.i:02d} của {self.ds_th[self.ti][0]} (bấm Enter)")

    def bo_qua(self):
        if self.xong:
            return
        with self._khoa_xem:
            if self._dang_chup_tinh:
                return
        ten = self.ds_th[self.ti][0]
        print(f"Bỏ qua {ten}")
        self.sang_tinh_huong_sau(f"Đã bỏ qua {ten}")

    def sang_tinh_huong_sau(self, msg):
        self.ti += 1
        self.i = 1
        if self.ti >= len(self.ds_th):
            return self.ket_thuc()
        self.cap_nhat_chu(msg)

    def ket_thuc(self):
        from demo import tao_kich_ban
        with self._khoa_xem:
            self.xong = True
            ton_dong, self._ket_qua_chup = self._ket_qua_chup, None
            self._dang_chup_tinh = False
        if ton_dong is not None and ton_dong[0] == "ok":
            threading.Thread(target=self._xoa_tep_tam, args=(ton_dong[1][2],), daemon=True).start()
        threading.Thread(target=self.cam.dong, daemon=True).start()
        if "ro" not in self.da_chup:
            msg = "Chưa có ảnh 'ro' nên KHÔNG tạo được kịch bản. Chạy lại và chụp tình huống 'ro'."
            self.tieu_de.configure(text=msg, fg="#ff5f5f")
        else:
            tao_kich_ban(self.ra, self.the, self.da_chup)
            so = sum(len(v) for v in self.da_chup.values())
            msg = f"XONG: {so} ảnh trong {self.ra}/ và {self.ra}/kich_ban.txt. Đóng cửa sổ để thoát."
            self.tieu_de.configure(text=msg, fg="#5fd75f")
        print(msg)
        self.dem.configure(text="")
        self.trang_thai.configure(text="")
        self.root.protocol("WM_DELETE_WINDOW", self._dong_cua_so)
        self.root.bind("<Escape>", lambda e: self._dong_cua_so())

    def _dong_cua_so(self):
        # Giới hạn chờ tối đa 0,35 s và luôn đẩy tác vụ xóa tệp tạm sang luồng nền để không bao giờ chặn luồng giao diện Tk.
        if self._han_dong_mono is None:
            self._han_dong_mono = time.monotonic() + 0.35
        luong = self._luong_chup
        if luong is not None and luong.is_alive() and time.monotonic() < self._han_dong_mono:
            self.root.after(25, self._dong_cua_so)
            return
        threading.Thread(target=self._don_tat_ca_tep_tam, daemon=True).start()
        self.root.destroy()

    def dung(self):
        if self.xong:
            return self._dong_cua_so()
        print("Dừng thu ảnh.")
        self.ket_thuc()


def main():
    ap = argparse.ArgumentParser(description="Cửa sổ demo nhà xe (camera + ô lệnh), hoặc thu bộ ảnh có xem trước")
    ap.add_argument("--cam", type=int, default=0)
    ap.add_argument("--thu-anh", action="store_true", help="chế độ thu bộ ảnh (thay cho demo.py thu-anh)")
    ap.add_argument("--the", default=None, help="mã thẻ của chủ thẻ (bắt buộc khi --thu-anh)")
    ap.add_argument("--ra", default="bo_anh")
    ap.add_argument("--so", type=int, default=5, help="số ảnh mỗi tình huống")
    a = ap.parse_args()
    if a.thu_anh and not a.the:
        raise SystemExit("Thiếu --the, ví dụ: --thu-anh --the 002")
    try:
        root = tk.Tk()
    except tk.TclError as e:
        raise SystemExit(f"Không mở được cửa sổ ({e}).\n"
                         "Chạy trong terminal trên màn hình Pi (VNC/HDMI), hoặc thêm DISPLAY=:0 khi chạy qua SSH.")
    if a.thu_anh:
        AppThuAnh(root, a.cam, a.the, a.ra, a.so)
    else:
        App(root, a.cam)
    root.mainloop()


if __name__ == "__main__":
    main()
