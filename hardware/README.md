# Hardware – Phần cứng & Sa bàn

Thư mục lưu trữ sơ đồ nguyên lý, bảng phân chân GPIO (Header J8 40 chân) và hình ảnh thi công sa bàn trạm kiểm soát bãi xe.

## Cấu hình phần cứng trạm biên (0 VNĐ mua thêm ở bản V2)

- **Khối xử lý trung tâm:** Raspberry Pi 4 Model B (SoC Broadcom BCM2711 4 nhân ARM Cortex-A72, 4 GB LPDDR4, kích hoạt khối phần cứng Watchdog `bcm2835_wdt`, quạt tản nhiệt tại chân vật lý 4 và 6).
- **Đầu đọc thẻ RFID MFRC522 (Giao tiếp SPI0 – chỉ cấp nguồn 3.3V):**
  - `3.3V -> Chân 17`, `MOSI -> Chân 19`, `GND -> Chân 20`, `MISO -> Chân 21`, `RST -> Chân 22 (GPIO25)`, `SCK -> Chân 23`, `SDA -> Chân 24 (CE0)`.
- **Động cơ Servo SG90 điều khiển Barrier:**
  - `PWM -> Chân 12 (GPIO18)`, `GND -> Chân 14` (nối mass chung với nguồn ngoài), `+5V -> Nguồn 5V rời` kèm tụ lọc chống sụt áp đường nguồn Pi.
- **Khối thu nhận hình ảnh & Hiển thị:**
  - 02 Webcam USB 2.0 Logitech C270 HD (1 camera biển số, 1 camera khuôn mặt; truyền khung nén MJPEG qua V4L2).
  - Giao diện màn hình trạm `edge-pi/tram_gui.py` xuất qua VNC/HDMI thay thế màn hình LCD 16x2 vật lý.
