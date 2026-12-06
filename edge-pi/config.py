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
# Thẻ vừa được cho qua mà quẹt lại trước khi màn hình về "MỜI QUẸT THẺ" thì bỏ qua: tránh lượt quẹt lặp
# bị xử lý sau như chiều NGƯỢC LẠI và không tạo khoảng chết sau khi đã mời quẹt thẻ.
CHONG_QUET_LAP_GIAY = THONG_BAO_GIU_GIAY
FILE_DO_TRE = "do_tre.csv"     # thời gian từ lúc quẹt thẻ đến lúc lệnh mở barrier (S-11)

# ------------------------------------------------------------------ chịu lỗi (chế độ --server)
# Gọi server quá thời gian này → coi như mất mạng, quyết định cục bộ ngay (xe không phải chờ lâu).
# Lượt đó vẫn được xếp hàng đợi và gửi bù khi có mạng (cùng event_id; server đã xử lý rồi thì trả
# "ignored" và lượt lệch được ghi để hậu kiểm). Tách 2 mốc: không bắt tay được TCP/TLS sau 2 s là mất
# mạng thật; đã kết nối thì chờ server trả lời tối đa 3 s (đủ cho Neon "thức dậy" ~0,8 s).
# Tệ nhất 2 + 3 = 5 s trước khi chuyển sang quyết định cục bộ.
SERVER_CONNECT_TIMEOUT_GIAY = 2.0
SERVER_TIMEOUT_GIAY = 3.0
# Giữ ấm cơ sở dữ liệu: Neon tự ngủ sau ~5 phút không có truy vấn và pool kết nối của server bị làm mới
# sau 4 phút → lượt quẹt đầu tiên sau lúc vắng xe chậm thêm ~0,75 s (đo 04/12/2026). Luồng nền gọi
# /api/ping-db mỗi GIU_AM_DB_GIAY giây, chỉ trong GIU_AM_DB_TRONG_GIAY kể từ lúc mở trạm / lượt quẹt gần
# nhất (để trạm quên tắt qua đêm không làm Neon thức suốt, tốn giờ compute). 0 = tắt.
GIU_AM_DB_GIAY = 60
GIU_AM_DB_TRONG_GIAY = 1800

# ------------------------------------------------------------------ tối ưu V2 (0đ phần cứng)
# 1. Giảm MTTR camera (Lecture 4): mở lại nóng sau khi lỏng cáp chỉ chờ phơi sáng ngắn thay vì 3 s lúc bật máy
CAMERA_MO_LAI_DOI_GIAY = 0.4

# 2. Mô hình ký tự OCR: None = tự đọc imgsz từ metadata.yaml của model NCNN (vd 320/416), mặc định 640
IMGSZ_KY_TU = None

# 3. Song song hóa trên 4 nhân Cortex-A72 (Lecture 3.2 Concurrency & Định luật Amdahl)
SONG_SONG_AI = True
SO_LUONG_MOI_MO_HINH = 2       # 2 luồng biển số + 2 luồng khuôn mặt = vừa khít 4 nhân Cortex-A72

# 4. Đọc trước suy đoán biển số khi xe tiến vào vùng nhìn trước lúc quẹt thẻ (Lecture 3.2 Speculation)
DOC_TRUOC_BIEN_SO = True
DOC_TRUOC_TTL_GIAY = 1.8       # kết quả đọc trước có hiệu lực tối đa bao nhiêu giây
DOC_TRUOC_CHU_KY_GIAY = 0.25   # chu kỳ dò chuyển động ROI khi trạm đang rảnh
DOC_TRUOC_NGUONG_CHUYEN_DONG = 4.0
DOC_TRUOC_SAI_KHAC_HOP_TOI_DA = 18.0  # sai khác mức xám trung bình tối đa tại hộp biển để commit kết quả đọc trước (kèm P95 <= 45)

# 5. Bảo vệ thẻ nhớ microSD NAND Flash bằng RAMDISK /dev/shm (Lecture 5 Embedded FS)
DUNG_RAMDISK = True
SO_ANH_RAM_TOI_DA = 120        # giới hạn vòng đệm trên /dev/shm (~15–20 MB RAM trong tổng 4 GB)

# 6. Đồng bộ bộ nhớ đệm biên (ETag) & gửi Telemetry chịu lỗi Bước 6–7 lên Web Admin
FILE_EDGE_CACHE = "edge_cache_server.json"
DONG_BO_CACHE_GIAY = 60

# 7. Tối ưu ngầm thị giác & sinh trắc học (100% không đổi luồng vận hành, 0 ms tăng thêm ở điều kiện chuẩn)
BAT_CLAHE_BIEN_TOI = True      # tự động cứu biển số tối/ngược sáng bằng LAB-CLAHE khi lượt đọc đầu thất bại
BAT_CLAHE_MAT_TOI = True       # tự động tăng sáng nhẹ vùng mặt khi khung hình tối đặc không phát hiện được mặt


