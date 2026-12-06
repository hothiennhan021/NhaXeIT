"""
TRẠM NHÀ XE IT có cửa sổ – đây là MÀN HÌNH CỦA TRẠM (nhóm không dùng LCD), xem qua VNC/HDMI.
Cùng logic với tram.py, thêm: camera trực tiếp, ô thông báo cho người gửi xe, đèn barrier
(phản chiếu đúng servo thật), nút quẹt thẻ ảo, danh sách xe trong bãi, nhật ký.

Chạy trên desktop của Pi (VNC) hoặc từ SSH thêm DISPLAY=:0:
    DISPLAY=:0 python tram_gui.py --gia-lap          # chưa có phần cứng
    DISPLAY=:0 python tram_gui.py                    # có RC522/servo: quẹt thẻ thật hoặc bấm nút
    DISPLAY=:0 python tram_gui.py --toan-man-hinh    # khi demo (Esc để thoát)
    DISPLAY=:0 python tram_gui.py --cam-mat none     # chỉ 1 webcam
    DISPLAY=:0 python tram_gui.py --server           # SERVER quyết định (luồng main_edge.py)
                                                     #   cần: export DEVICE_API_KEY="..." trước khi chạy
2 webcam: 2 khung xem trước cạnh nhau (BIEN SO | KHUON MAT); 1 webcam: 1 khung lớn.
Khung hình xem trước TẠM DỪNG trong lúc xử lý 1 lượt (để thời gian đo giống tram.py).
"""
import io
import os
import queue
import signal
import sys
import threading
import time
import tkinter as tk

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")

import cv2
import numpy as np

cv2.setNumThreads(2)

import tram as tr                     # tram.py đã tự chdir về thư mục dự án
import config as cf

RONG_XEM, CAO_XEM = 640, 360        # 1 camera
RONG_2, CAO_2 = 400, 225             # 2 camera: 2 khung cạnh nhau (vừa màn hình VNC 1280x720)
NHIP_MS = 100
NEN, CHU = "#1e1e1e", "#d0d0d0"
MAU_TB = {"dat": "#1f7a1f", "du_phong": "#6b7a00", "tu_choi": "#8b0000", "xu_ly": "#9a6a00", "cho": "#2d3e50"}


class GhiRaHaiNoi(io.TextIOBase):
    """Những gì tram.py/demo.py in ra: vào ô nhật ký trên cửa sổ, đồng thời ra terminal."""
    def __init__(self, q):
        self.q = q

    def write(self, s):
        self.q.put(s)
        sys.__stdout__.write(s)
        sys.__stdout__.flush()
        return len(s)


class TramGUI:
    def __init__(self, root, a):
        self.root, self.a = root, a
        self.q_log, self.q_the = queue.Queue(), queue.Queue(maxsize=8)
        self.ban, self.dang_dong, self.san_sang = True, False, False
        self.tb_dong, self.barrier_mo_luc = ("NHÀ XE IT", "Đang khởi động..."), None
        self._ve_cho = None

        root.title("Trạm Nhà xe IT")
        root.configure(bg=NEN)
        trai = tk.Frame(root, bg=NEN)
        trai.pack(side="left", padx=8, pady=8)
        phai = tk.Frame(root, bg=NEN)
        phai.pack(side="left", fill="y", padx=(0, 8), pady=8)

        hang_cam = tk.Frame(trai, bg=NEN)
        hang_cam.pack()
        self.o_cam = tk.Label(hang_cam, bg="black", width=RONG_XEM, height=CAO_XEM)
        self.o_cam.pack(side="left")
        self.o_cam_mat = tk.Label(hang_cam, bg="black")   # chỉ hiện khi có camera mặt riêng
        self.anh = self.anh_mat = None
        self.o_log = tk.Text(trai, height=11, width=80, bg="black", fg=CHU, state="disabled",
                             font=("DejaVu Sans Mono", 10), wrap="word")
        for tag, mau in (("dat", "#5fd75f"), ("tu_choi", "#ff5f5f"), ("the", "#87afff")):
            self.o_log.tag_config(tag, foreground=mau)
        self.o_log.pack(pady=(6, 0), fill="x")

        # --- ô thông báo cho người gửi xe (thay LCD)
        self.o_tb1 = tk.Label(phai, text="", bg=MAU_TB["cho"], fg="white", width=17,
                              font=("DejaVu Sans", 20, "bold"), pady=10)
        self.o_tb1.pack(fill="x")
        self.o_tb2 = tk.Label(phai, text="", bg=MAU_TB["cho"], fg="white", wraplength=320,
                              font=("DejaVu Sans", 14), pady=8)
        self.o_tb2.pack(fill="x", pady=(0, 10))
        # --- đèn barrier
        self.o_barrier = tk.Label(phai, text="BARRIER: ĐÓNG", bg="#8b0000", fg="white",
                                  font=("DejaVu Sans", 14, "bold"), pady=6)
        self.o_barrier.pack(fill="x", pady=(0, 10))
        # --- trạng thái chịu lỗi: ONLINE / OFFLINE (dự phòng) / thiết bị hỏng
        self.o_trang_thai = tk.Label(phai, text="", bg=NEN, fg="white", justify="left", anchor="w",
                                     font=("DejaVu Sans", 10, "bold"), padx=6, pady=4)
        self.o_trang_thai.pack(fill="x", pady=(0, 8))
        self._luc_tt, self.loi_khoi_dong, self.ma_thoat = 0.0, False, 0
        self.o_thiet_bi = tk.Label(phai, text="", fg="#888", bg=NEN, justify="left",
                                   font=("DejaVu Sans", 9))
        self.o_thiet_bi.pack(anchor="w", pady=(0, 4))
        self.o_profile = tk.Label(phai, text="", fg="#7dd3fc", bg=NEN, justify="left", wraplength=320,
                                  font=("DejaVu Sans Mono", 8))
        self.o_profile.pack(anchor="w", pady=(0, 8))

        # --- quẹt thẻ ảo
        tk.Label(phai, text="Quẹt thẻ ảo (mã cư dân hoặc UID):", fg=CHU, bg=NEN).pack(anchor="w")
        hang = tk.Frame(phai, bg=NEN)
        hang.pack(fill="x")
        self.o_the = tk.Entry(hang, width=14, bg="black", fg="white", insertbackground="white",
                              font=("DejaVu Sans Mono", 12))
        self.o_the.pack(side="left")
        self.o_the.bind("<Return>", lambda e: self.quet(self.o_the.get()))
        tk.Button(hang, text="Quẹt", command=lambda: self.quet(self.o_the.get())).pack(side="left", padx=4)
        self.o_nut = tk.Frame(phai, bg=NEN)
        self.o_nut.pack(fill="x", pady=4)
        self.o_bai = tk.Label(phai, text="", fg=CHU, bg=NEN, justify="left", font=("DejaVu Sans Mono", 10))
        self.o_bai.pack(anchor="w", pady=(10, 0))

        sys.stdout = GhiRaHaiNoi(self.q_log)
        root.protocol("WM_DELETE_WINDOW", self.thoat)
        root.bind("<Escape>", lambda e: self.thoat())
        threading.Thread(target=self.khoi_dong, daemon=True).start()
        root.after(NHIP_MS, self.nhip)

    # ------------------------------------------------------------ luồng phụ
    def khoi_dong(self):
        try:
            self.tram = tr.Tram(self.a)
            self.guong_phan_cung()
            self.tram.tb.hien("NHÀ XE IT", "Đang tải mô hình AI...")
            self.tram.khoi_dong_ai(self.a)
        except BaseException as e:                      # SystemExit của CameraNen cũng bắt
            print(f"LỖI KHỞI ĐỘNG: {type(e).__name__}: {e} → thoát mã 1 để chay_tram.sh khởi động lại")
            self.loi_khoi_dong = True
            return
        self.tram.tb.hien("NHÀ XE IT", tr.CHO)
        t = self.tram
        self.thiet_bi = (f"RFID: {t.dau_doc.ten}\nBarrier: {t.barrier.ten}\nChiều: {t.chieu}\n"
                         f"Camera: {'2 webcam (biển + mặt)' if t.hai_cam else '1 webcam dùng chung'}\n"
                         + (f"Quyết định: SERVER (cổng #{t.gate_id})" if t.server else "Quyết định: tại trạm"))
        self.san_sang, self.ban = True, False
        threading.Thread(target=self.nghe_the, daemon=True).start()
        threading.Thread(target=self.tho, daemon=True).start()

    def guong_phan_cung(self):
        """Bọc thông báo/barrier để cửa sổ hiện đúng những gì trạm đang làm."""
        tb, b = self.tram.tb, self.tram.barrier
        mo_goc, dong_goc = b.mo, b.dong

        khoa_gui = threading.Lock()
        the_he = [0]

        def hien(*dong):                                # đã có ô thông báo trên cửa sổ, không in ra nữa
            self.tb_dong = (tuple(dong) + ("", ""))[:2]

        def mo():
            with khoa_gui:
                the_he[0] += 1
                self.barrier_mo_luc = time.monotonic()
            mo_goc()
            with khoa_gui:
                the_he[0] += 1
                if self.barrier_mo_luc is None:
                    self.barrier_mo_luc = time.monotonic()

        def dong(*a, **k):                              # chi_khi=... từ hẹn giờ tự đóng của phan_cung
            with khoa_gui:
                g0 = the_he[0]
            da_dong = dong_goc(*a, **k)
            if da_dong is not False:                    # chỉ tắt đèn MỞ khi chưa có xe mới mở chen vào lúc chờ ngắt xung
                with khoa_gui:
                    if the_he[0] == g0:
                        self.barrier_mo_luc = None
            return da_dong

        tb.hien, b.mo, b.dong = hien, mo, dong       # Timer tự đóng gọi self.dong → cũng qua bản bọc

    def _dua_vao_hang_the(self, ma):
        try:
            self.q_the.put_nowait((time.monotonic(), ma))
        except queue.Full:
            print(f"[HÀNG ĐỢI] Quá tải hàng đợi thẻ, không phục vụ được lượt {ma}", flush=True)
            if getattr(self, "tram", None):
                self.tram._an_toan("ghi do_tre.csv", self.tram.ghi_do_tre,
                                   self.tram.chieu, ma, "", "LOI", "hàng đợi thẻ đầy", 0, "KHONG")

    def nghe_the(self):
        """Thẻ thật (hoặc gõ ở terminal khi giả lập) → hàng đợi có giới hạn chung với nút trên cửa sổ."""
        while not self.dang_dong:
            uid = self.tram.dau_doc.doc(0.1)
            if uid:
                self._dua_vao_hang_the(uid)

    def tho(self):
        """1 luồng xử lý duy nhất: mỗi lúc chỉ 1 lượt, đúng thứ tự quẹt; tự bỏ lượt cũ kẹt quá 5 s."""
        while not self.dang_dong:
            try:
                muc = self.q_the.get(timeout=0.1)
            except queue.Empty:
                if self._ve_cho and time.monotonic() >= self._ve_cho:
                    self.tram.tb.hien("NHÀ XE IT", tr.CHO)
                    self._ve_cho = None
                continue
            if muc is None or (isinstance(muc, tuple) and muc[1] is None):
                break
            ts_quet, uid = muc if isinstance(muc, tuple) else (time.monotonic(), muc)
            cho_ms = (time.monotonic() - ts_quet) * 1000.0
            if cho_ms > 5000.0:
                print(f"[HÀNG ĐỢI] Bỏ lượt quẹt cũ {uid} (đã chờ {cho_ms / 1000:.1f} s lúc cổng đang bận)")
                self.tram._an_toan("ghi do_tre.csv", self.tram.ghi_do_tre,
                                   self.tram.chieu, uid, "", "LOI", "quá hạn chờ hàng đợi > 5 s", cho_ms, "KHONG")
                continue
            self.ban = True
            try:
                self.tram.xu_ly(uid)
            except BaseException as e:                   # cả SystemExit: luồng xử lý KHÔNG được chết
                if isinstance(e, KeyboardInterrupt):
                    raise
                print(f"LỖI: {type(e).__name__}: {e}")
                self.tram.barrier.dong()
                self.tram.tb.hien("LỖI HỆ THỐNG", "Quẹt lại thẻ")
                self.tram._an_toan("ghi do_tre.csv", self.tram.ghi_do_tre, self.tram.chieu, uid, "",
                                   "LOI", f"{type(e).__name__}: {e}", (time.monotonic() - ts_quet) * 1000.0, "KHONG")
            self.ban = False
            self._ve_cho = time.monotonic() + cf.THONG_BAO_GIU_GIAY

    # ------------------------------------------------------------ cửa sổ
    def quet(self, ma):
        ma = ma.strip()
        self.o_the.delete(0, "end")
        if ma and self.san_sang:
            self._dua_vao_hang_the(ma)

    def ghi(self, s):
        tag = ("dat" if ("CHO VÀO" in s or "CHO RA" in s) else "tu_choi" if "TỪ CHỐI" in s
               else "the" if s.startswith("\n--- Quẹt") or s.startswith("--- Quẹt") else None)
        self.o_log.configure(state="normal")
        self.o_log.insert("end", s, tag)
        if int(self.o_log.index("end-1c").split(".")[0]) > 500:
            self.o_log.delete("1.0", "end-400l")
        self.o_log.see("end")
        self.o_log.configure(state="disabled")

    def nhip(self):
        try:
            self._nhip()
        except Exception as e:                           # noqa: BLE001 – nhịp vẽ không được chết: chết là cửa sổ đứng hình
            sys.__stdout__.write(f"[GUI] lỗi nhịp vẽ: {type(e).__name__}: {e}\n")
        finally:
            if not self.dang_dong:
                self.root.after(NHIP_MS, self.nhip)

    def _nhip(self):
        if self.loi_khoi_dong and not self.dang_dong:
            self.ma_thoat = 1
            return self.thoat(binh_thuong=False)
        while not self.q_log.empty():
            self.ghi(self.q_log.get())
        d1, d2 = self.tb_dong
        loai = ("du_phong" if "DỰ PHÒNG" in d1 or "OFFLINE" in d1 else "dat" if d1.startswith("CHO") else "tu_choi" if d1.startswith(("TỪ", "LỖI")) else
                "xu_ly" if d1.startswith("ĐANG") else "cho")
        self.o_tb1.configure(text=d1, bg=MAU_TB[loai])
        self.o_tb2.configure(text=d2, bg=MAU_TB[loai])
        if self.barrier_mo_luc is not None:
            con = max(0.0, cf.BARRIER_MO_GIAY - (time.monotonic() - self.barrier_mo_luc))
            self.o_barrier.configure(text=f"BARRIER: MỞ  ({con:.1f} s)", bg="#1f7a1f")
        else:
            self.o_barrier.configure(text="BARRIER: ĐÓNG", bg="#8b0000")

        if self.san_sang:
            if not self.o_nut.winfo_children():          # nút nhanh cho từng cư dân + thẻ lạ
                # Chế độ server gửi UID thô → nút của cư dân bấm ra UID đã gán trong the_rfid.json
                uid_cua = {m: u for u, m in tr.doc_json(tr.FILE_THE_RFID).items()} if self.tram.server else {}
                for ma, cd in list(self.tram.ai.cu_dan.items()) + [("999", {"ten": "thẻ lạ"})]:
                    gui = uid_cua.get(ma, ma)
                    tk.Button(self.o_nut, text=f"{ma} {cd['ten']}" + (f" ({gui})" if gui != ma else ""),
                              command=lambda m=gui: self.quet(m)).pack(fill="x", pady=1)
                self.o_thiet_bi.configure(text=self.thiet_bi)
            if time.monotonic() - self._luc_tt > 1.0:
                self._luc_tt = time.monotonic()
                self.cap_nhat_trang_thai()
            bai = self.tram.xe_trong_bai()
            self.o_bai.configure(text=("Xe trong bãi (theo trạm):\n" if self.tram.server else "Xe trong bãi:\n")
                                 + ("\n".join(f"  {t}: {b or '(theo mặt)'}" for t, b in bai.items()) or "  (trống)"))
            if not self.ban:
                if self.tram.hai_cam:
                    if not self.o_cam_mat.winfo_ismapped():
                        self.o_cam_mat.pack(side="left", padx=(6, 0))
                    self.anh = self.ve(self.o_cam, self.khung(self.tram.cam_bien), RONG_2, CAO_2, "BIEN SO")
                    self.anh_mat = self.ve(self.o_cam_mat, self.khung(self.tram.cam_mat), RONG_2, CAO_2, "KHUON MAT")
                else:
                    self.anh = self.ve(self.o_cam, self.khung(self.tram.cam_bien), RONG_XEM, CAO_XEM,
                                       "BIEN SO + KHUON MAT")

    @staticmethod
    def khung(cam):
        """Camera hỏng thì hiện khung đen 'MAT TIN HIEU' thay vì làm đứng giao diện."""
        try:
            return cam.chup()
        except Exception:                                # CameraLoi
            k = np.zeros((360, 640, 3), np.uint8)
            cv2.putText(k, "MAT TIN HIEU - DANG MO LAI CAMERA", (40, 190), cv2.FONT_HERSHEY_SIMPLEX,
                        0.8, (0, 0, 255), 2, cv2.LINE_AA)
            return k

    def cap_nhat_trang_thai(self):
        tt = self.tram.trang_thai()
        dong, mau = [], "#1f7a1f"
        if tt.get("online") is True:
            dong.append("● SERVER: ONLINE")
        elif tt.get("online") is False:
            dong.append("● SERVER: OFFLINE – quyết định cục bộ")
            mau = "#9a6a00"
        else:
            dong.append("● Quyết định tại trạm")
        if tt.get("cho_gui"):
            dong.append(f"   {tt['cho_gui']} lượt chờ gửi bù lên server")
        if tt.get("camera_bien") is False:
            dong.append("✖ Camera biển hỏng – đang mở lại" + (" (dùng camera mặt)" if tt.get("camera_mat") else ""))
            mau = "#9a6a00" if tt.get("camera_mat") else "#8b0000"
        if tt.get("camera_mat") is False:
            dong.append("✖ Camera mặt hỏng – đang mở lại" + (" (dùng camera biển)" if tt.get("camera_bien") else ""))
            mau = "#9a6a00" if tt.get("camera_bien") else "#8b0000"
        if tt.get("rfid") is False:
            dong.append("✖ Đầu đọc thẻ hỏng – dùng nút quẹt thẻ ảo")
            mau = "#8b0000"
        if tt.get("barrier") is False:
            dong.append("✖ Servo barrier lỗi kết nối GPIO")
            mau = "#9a6a00" if mau == "#1f7a1f" else mau
        self.o_trang_thai.configure(text="\n".join(dong), bg=mau)
        st = getattr(self.tram, "stage_cuoi", None) or {}
        muc = [("Chụp", st.get("chup_ms")), ("Biển", st.get("bien_ms")),
               ("OCR", st.get("ky_tu_ms")), ("Mặt", st.get("mat_ms")), ("Mạng", st.get("mang_ms"))]
        co_so = [(ten, float(v)) for ten, v in muc if v not in (None, "") and float(v) > 0]
        tong_st = sum(v for _, v in co_so)
        if tong_st > 0:
            phan_tram = " · ".join(f"{ten} {v / tong_st * 100:.0f}%" for ten, v in co_so)
            nhan_sp = " [ĐỌC TRƯỚC]" if st.get("spec_hit") else ""
            self.o_profile.configure(text=f"% exe: {phan_tram}{nhan_sp}")

    @staticmethod
    def ve(o, anh, rong, cao, nhan):
        """Thu nhỏ khung, vẽ vạch giữa + nhãn camera, đưa lên ô Label. Trả về ảnh để giữ tham chiếu."""
        khung = cv2.resize(anh, (rong, cao))
        cv2.line(khung, (rong // 2, 0), (rong // 2, cao), (80, 80, 80), 1)
        cv2.rectangle(khung, (0, 0), (12 + 9 * len(nhan), 22), (0, 0, 0), -1)
        cv2.putText(khung, nhan, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
        ok, ppm = cv2.imencode(".ppm", khung)
        if not ok:
            return None
        hinh = tk.PhotoImage(data=ppm.tobytes(), format="PPM")
        o.configure(image=hinh, width=rong, height=cao)
        return hinh

    def thoat(self, binh_thuong=True):
        if getattr(self, "_da_thoat", False):           # Esc + SIGTERM cùng lúc: chỉ đóng 1 lần
            return
        self._da_thoat = True
        self.dang_dong = True
        while not self.q_the.empty():
            try:
                self.q_the.get_nowait()
            except queue.Empty:
                break
        try:
            self.q_the.put_nowait((0.0, None))
        except queue.Full:
            pass
        time.sleep(0.2)
        try:
            if getattr(self, "tram", None):
                self.tram.dong(binh_thuong)              # barrier đóng; tắt bình thường thì đóng phiên đo
        except Exception:                                # noqa: BLE001
            pass
        finally:
            sys.stdout = sys.__stdout__
            self.root.destroy()


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Trạm Nhà xe IT (có cửa sổ)")
    ap.add_argument("--gia-lap", action="store_true")
    ap.add_argument("--chieu", choices=["tu_dong", "vao", "ra"], default=cf.CHIEU)
    ap.add_argument("--cam", type=tr.kieu_cam, default=cf.CAM_BIEN, help="camera biển số")
    ap.add_argument("--cam-mat", type=tr.kieu_cam, default=cf.CAM_MAT, help="camera khuôn mặt; none = dùng chung")
    ap.add_argument("--toan-man-hinh", action="store_true", help="phủ kín màn hình khi demo (Esc để thoát)")
    tr.them_tuy_chon_server(ap)
    a = ap.parse_args()
    tr.giu_khoa_don_thuc()
    try:
        root = tk.Tk()
    except tk.TclError:
        raise SystemExit("Không mở được cửa sổ. Chạy trên màn hình Pi (HDMI/VNC) hoặc thêm DISPLAY=:0 khi chạy qua SSH.")
    if a.toan_man_hinh:
        root.attributes("-fullscreen", True)
    app = TramGUI(root, a)
    # systemctl stop / kill (SIGTERM): đóng trạm bình thường (barrier đóng, đóng phiên đo) thay vì chết ngang
    # để barrier có thể còn mở. Nhịp vẽ 100 ms cho Python cơ hội chạy trình xử lý tín hiệu.
    signal.signal(signal.SIGTERM, lambda *_: root.after(0, app.thoat))
    root.mainloop()
    sys.exit(app.ma_thoat)                               # ≠ 0 → chay_tram.sh khởi động lại


if __name__ == "__main__":
    main()
