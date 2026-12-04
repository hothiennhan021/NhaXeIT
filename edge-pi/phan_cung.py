"""
Lớp phần cứng của trạm: đầu đọc thẻ RFID, barrier servo, bảng thông báo (không có LCD).

Mỗi linh kiện có 2 bản: bản THẬT và bản GIẢ LẬP. Hàm tao_*() thử bản thật trước;
không được (chưa cắm, chưa cài thư viện, chạy trên laptop) thì tự chuyển sang giả lập
và in lý do. Nhờ vậy tram.py chạy được ngay cả khi mới có camera.

  - RFID giả lập: gõ mã thẻ rồi Enter trong terminal
  - Barrier giả lập: in "MỞ"/"ĐÓNG"
"""
import queue
import sys
import threading
import time

import config as cf


# ===================================================================== RFID
class DauDocTheThat:
    """RC522 qua SPI, dùng thư viện mfrc522 (pip install mfrc522)."""
    ten = "RC522"

    def __init__(self):
        import RPi.GPIO as GPIO
        from mfrc522 import MFRC522
        # mfrc522 dùng lại chế độ đánh số chân đã đặt trước đó (nếu có): BCM → RST là GPIO25,
        # BOARD (mặc định) → RST là chân vật lý 22. Cả hai cùng là 1 chân.
        rst = 25 if GPIO.getmode() == GPIO.BCM else cf.RFID_CHAN_RST_VAT_LY
        self.r = MFRC522(bus=cf.RFID_SPI_BUS, device=cf.RFID_SPI_DEVICE, pin_rst=rst)
        self.uid_cuoi, self.luc_cuoi = None, 0.0
        self.ok, self._luc_kiem = True, 0.0
        if not self._con_song():
            raise RuntimeError("RC522 không phản hồi qua SPI (kiểm tra dây 17/19/20/21/22/23/24)")

    # --------------------------------------------------------- chịu lỗi
    def _con_song(self):
        """Đọc thanh ghi VersionReg (0x37): chip thật trả 0x91/0x92 (bản nhái 0x88/0x12...).
        Rút dây / mất nguồn → đọc ra 0x00 hoặc 0xFF."""
        try:
            v = self.r.Read_MFRC522(self.r.VersionReg)
        except Exception:                               # noqa: BLE001
            return False
        return v not in (0x00, 0xFF)

    def _kiem_tra_dinh_ky(self):
        """2 s/lần: chip chết → ok=False, thử khởi tạo lại (MFRC522_Init) tới khi sống lại."""
        if time.time() - self._luc_kiem < 2.0:
            return
        self._luc_kiem = time.time()
        if self._con_song():
            if not self.ok:
                try:
                    self.r.MFRC522_Init()               # cấu hình lại chip sau khi có điện lại
                except Exception:                       # noqa: BLE001
                    return
                print("[RFID] RC522 hoạt động lại", flush=True)
            self.ok = True
        else:
            if self.ok:
                print("[RFID] RC522 không phản hồi → thử khởi tạo lại mỗi 2 s", flush=True)
            self.ok = False
            try:
                self.r.MFRC522_Init()
            except Exception:                           # noqa: BLE001
                pass

    def doc(self, cho_giay=0.1):
        """Trả về UID dạng chuỗi hex (vd '3A5F2C1B') hoặc None nếu chưa có thẻ.
        Không bao giờ ném lỗi: lỗi SPI chỉ làm ok=False (luồng giám sát ghi FAILURE)."""
        try:
            self._kiem_tra_dinh_ky()
            if not self.ok:
                time.sleep(cho_giay)
                return None
            return self._doc(cho_giay)
        except Exception as e:                          # noqa: BLE001
            print(f"[RFID] lỗi SPI: {e}", flush=True)
            self.ok = False
            time.sleep(cho_giay)
            return None

    def _doc(self, cho_giay):
        han = time.time() + cho_giay
        while time.time() < han:
            st, _ = self.r.MFRC522_Request(self.r.PICC_REQIDL)
            if st == self.r.MI_OK:
                st, uid = self.r.MFRC522_Anticoll()
                if st == self.r.MI_OK and len(uid) >= 4:
                    ma = "".join(f"{b:02X}" for b in uid[:4])
                    bay_gio = time.time()
                    if ma == self.uid_cuoi and bay_gio - self.luc_cuoi < cf.RFID_CHONG_DOI_GIAY:
                        self.luc_cuoi = bay_gio
                        return None                     # vẫn là lần quẹt cũ
                    self.uid_cuoi, self.luc_cuoi = ma, bay_gio
                    return ma
            time.sleep(0.03)
        return None

    def dong(self):
        try:
            self.r.Close_MFRC522()          # đóng SPI + GPIO.cleanup()
        except Exception:
            pass


class DauDocTheGiaLap:
    """Gõ mã thẻ + Enter thay cho quẹt thẻ. Gõ q để thoát."""
    ten = "giả lập (bàn phím)"

    def __init__(self):
        self.q = queue.Queue()
        threading.Thread(target=self._nghe, daemon=True).start()

    def _nghe(self):
        for dong in sys.stdin:
            dong = dong.strip()
            if dong:
                self.q.put(dong)

    def doc(self, cho_giay=0.1):
        try:
            return self.q.get(timeout=cho_giay)
        except queue.Empty:
            return None

    def dong(self):
        pass


def tao_dau_doc(gia_lap=False):
    if not gia_lap:
        try:
            return DauDocTheThat()
        except Exception as e:
            print(f"[RFID] Không dùng được RC522 ({type(e).__name__}: {e}) → chuyển sang giả lập")
    return DauDocTheGiaLap()


# ============================================================ Bảng thông báo
class BangThongBao:
    """Nhóm KHÔNG dùng LCD: thông báo 2 dòng hiện trên giao diện tram_gui.py (xem qua VNC).
    Chạy không có cửa sổ (tram.py, main_edge.py) thì in ra terminal."""
    ten = "terminal"

    def hien(self, *dong):
        print("  ┃ " + "  |  ".join(dong[:2]), flush=True)

    def dong(self):
        pass


def tao_bang_thong_bao():
    return BangThongBao()


# ================================================================== Barrier
class BarrierThat:
    """Servo qua gpiozero. Luôn ĐÓNG khi khởi tạo và khi tắt chương trình.
    Mỗi lệnh mở/đóng tăng "thế hệ" (_the_he) trong khoá: hẹn giờ tự đóng và việc ngắt xung (detach) của lệnh cũ
    không được đè lên lệnh mới (xe thứ 2 được cho qua đúng lúc barrier đang tự đóng sau xe thứ nhất)."""
    ten = "servo"

    def __init__(self):
        from gpiozero import AngularServo, Device
        try:
            # Ép dùng lgpio: thư viện mfrc522 dùng RPi.GPIO; nếu gpiozero cũng dùng RPi.GPIO
            # thì 2 bên tranh nhau chế độ đánh số chân (BCM/BOARD)
            from gpiozero.pins.lgpio import LGPIOFactory
            Device.pin_factory = LGPIOFactory()
        except Exception:
            pass
        self.servo = AngularServo(cf.SERVO_GPIO, min_angle=0, max_angle=180,
                                  min_pulse_width=cf.SERVO_XUNG_MIN,
                                  max_pulse_width=cf.SERVO_XUNG_MAX)
        self._hen = None
        self._khoa = threading.Lock()
        self._the_he = 0
        self.dong()

    def _ngat_xung_sau(self, the_he):
        time.sleep(0.6)                       # đợi servo quay xong
        with self._khoa:
            if the_he == self._the_he:        # chưa có lệnh mới chen vào
                self.servo.detach()           # ngắt xung để servo không rung

    def _quay(self, goc):
        """Quay tới góc bất kỳ rồi ngắt xung, có chờ (tools/thu_servo.py dùng khi chỉnh góc)."""
        with self._khoa:
            self._the_he += 1
            g = self._the_he
            self.servo.angle = goc
        self._ngat_xung_sau(g)

    def mo(self):
        """Mở barrier rồi tự đóng sau BARRIER_MO_GIAY. Trả về ngay, không chờ."""
        with self._khoa:
            self._the_he += 1
            g = self._the_he
            if self._hen:
                self._hen.cancel()
            self.servo.angle = cf.SERVO_GOC_MO    # gửi lệnh ngay (đây là mốc đo độ trễ)
            # self.dong tra cứu lúc hẹn giờ chạy → vẫn đi qua bản bọc của tram_gui.py nếu có
            self._hen = threading.Timer(cf.BARRIER_MO_GIAY, lambda: self.dong(chi_khi=g))
            self._hen.daemon = True
            self._hen.start()
        threading.Thread(target=self._ngat_xung_sau, args=(g,), daemon=True).start()

    def dong(self, chi_khi=None):
        """Đóng barrier (chờ servo quay xong). chi_khi: thế hệ của lệnh mở đã hẹn – đã có lệnh mới thì bỏ qua.
        Trả về False nếu bỏ qua."""
        with self._khoa:
            if chi_khi is not None and chi_khi != self._the_he:
                return False
            self._the_he += 1
            g = self._the_he
            if self._hen:
                self._hen.cancel()
                self._hen = None
            self.servo.angle = cf.SERVO_GOC_DONG
        self._ngat_xung_sau(g)
        return True

    def tat(self):
        try:
            self.dong()
            self.servo.close()
        except Exception:
            pass


class BarrierGiaLap:
    ten = "giả lập (in màn hình)"

    def __init__(self):
        self._hen = None
        self._khoa = threading.Lock()
        self._the_he = 0
        print("[BARRIER] ĐÓNG")

    def mo(self):
        with self._khoa:
            self._the_he += 1
            g = self._the_he
            if self._hen:
                self._hen.cancel()
            print(f"[BARRIER] MỞ (tự đóng sau {cf.BARRIER_MO_GIAY:g} s)", flush=True)
            self._hen = threading.Timer(cf.BARRIER_MO_GIAY, lambda: self.dong(chi_khi=g))
            self._hen.daemon = True
            self._hen.start()

    def dong(self, chi_khi=None):
        with self._khoa:
            if chi_khi is not None and chi_khi != self._the_he:
                return False
            self._the_he += 1
            if self._hen:
                self._hen.cancel()
                self._hen = None
        print("[BARRIER] ĐÓNG", flush=True)
        return True

    def tat(self):
        self.dong()


def tao_barrier(gia_lap=False):
    if not gia_lap:
        try:
            return BarrierThat()
        except Exception as e:
            print(f"[BARRIER] Không dùng được servo ({type(e).__name__}: {e}) → chuyển sang giả lập")
    return BarrierGiaLap()
