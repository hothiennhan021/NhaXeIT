"""
Cấu hình trạm Nhà xe IT. Mọi chân GPIO, camera, thời gian đều sửa ở đây, không sửa trong code.

Số chân: GPIO_* là số BCM (GPIOxx), ghi kèm số chân vật lý trên header J8 để đối chiếu
với sơ đồ nối dây. Quạt tản nhiệt đang dùng chân 4 (5V) và 6 (GND).
Không dùng LCD (bỏ ngày 26/11/2026): thông báo hiện trên tram_gui.py, xem qua VNC.
"""

# ------------------------------------------------------------------ camera
# 2 webcam: mỗi C270 tạo 2 thiết bị (/dev/video0 + video1 là của webcam 1, video2 + video3 của
# webcam 2); dùng số CHẴN. Xem bằng: v4l2-ctl --list-devices
# Thứ tự có thể đổi sau khi khởi động lại → nên dùng đường dẫn cố định theo cổng USB, ví dụ
#   CAM_BIEN = "/dev/v4l/by-path/platform-fd500000.pcie-pci-0000:01:00.0-usb-0:1.3:1.0-video-index0"
# (lấy bằng: ls -l /dev/v4l/by-path/  – chọn dòng kết thúc bằng video-index0)
CAM_BIEN = 0           # camera biển số: đặt thấp, nhìn đuôi/đầu xe
CAM_MAT = 2            # camera khuôn mặt: ngang tầm mặt người. None = dùng chung CAM_BIEN
                       # (không mở được camera mặt thì trạm tự dùng chung camera biển)

# ------------------------------------------------------------------ RFID RC522 (SPI0)
# SDA→24 (GPIO8 CE0) · SCK→23 (GPIO11) · MOSI→19 (GPIO10) · MISO→21 (GPIO9)
# RST→22 (GPIO25) · GND→20 · 3.3V→17 (CHỈ 3.3V)
RFID_SPI_BUS = 0
RFID_SPI_DEVICE = 0
RFID_CHAN_RST_VAT_LY = 22      # thư viện mfrc522 đánh số chân theo kiểu vật lý (BOARD)
RFID_CHONG_DOI_GIAY = 3.0      # bỏ qua cùng 1 thẻ quẹt lại trong khoảng này

# ------------------------------------------------------------------ Servo barrier
# Tín hiệu→12 (GPIO18) · GND nguồn servo→14 · dây đỏ→+5V NGUỒN RIÊNG
SERVO_GPIO = 18
SERVO_GOC_DONG = 0             # độ
SERVO_GOC_MO = 90              # độ
SERVO_XUNG_MIN = 0.0005        # giây (0,5 ms) – SG90/MG996R thường 0,5–2,5 ms
SERVO_XUNG_MAX = 0.0025
BARRIER_MO_GIAY = 5.0          # mở bao lâu rồi tự đóng

# ------------------------------------------------------------------ trạm
# "tu_dong": 1 đầu đọc dùng chung – thẻ chưa có xe trong bãi là VÀO, đã có là RA
# "vao" / "ra": trạm riêng cho từng chiều (khi sa bàn có 2 đầu đọc, chạy 2 tiến trình)
CHIEU = "tu_dong"
THONG_BAO_GIU_GIAY = 4.0       # giữ kết quả trên màn hình rồi quay về "MỜI QUẸT THẺ"
FILE_DO_TRE = "do_tre.csv"     # thời gian từ lúc quẹt thẻ đến lúc lệnh mở barrier (S-11)

# ------------------------------------------------------------------ chịu lỗi (chế độ --server)
# Gọi server quá thời gian này → coi như mất mạng, quyết định cục bộ ngay (xe không phải chờ lâu).
# Lượt đó vẫn được xếp hàng đợi và gửi bù khi có mạng. Neon "ngủ" có thể làm lượt đầu sau lúc vắng
# bị xử lý cục bộ – chấp nhận được vì cùng quy tắc và sẽ được đối chiếu lại khi gửi bù.
SERVER_TIMEOUT_GIAY = 5.0

