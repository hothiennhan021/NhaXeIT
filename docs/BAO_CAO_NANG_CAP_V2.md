# Báo Cáo Kiến Trúc Nâng Cấp & Đánh Giá Định Lượng Phiên Bản V2 (0 VNĐ Phần Cứng)

Tài liệu này tổng hợp toàn bộ cơ sở thiết kế, ánh xạ lý thuyết môn **Kiến trúc Hệ thống Máy tính (C302 – TS. Nguyễn Minh Sơn)** và kết quả kiểm chứng định lượng giữa phiên bản giữa kỳ (`Release V1`) với phiên bản cuối kỳ (`Release V2`) của **Nhóm Nhà xe IT**. Nội dung dùng làm tài liệu tham chiếu trực tiếp để biên soạn **Mục 3.4**, **Chương 5** và **5 Phụ lục** trong báo cáo cuối kỳ.

---

## 1. Ràng Buộc Phần Cứng Cố Định (Chi Phí Mua Thêm: 0 VNĐ)

Toàn bộ các nâng cấp ở `Release V2` khai thác tối đa kiến trúc vi xử lý, hệ điều hành nhúng Linux và hạ tầng đám mây miễn phí trên cấu hình phần cứng sẵn có:

- **Nút biên (Edge Node):** 01 Raspberry Pi 4 Model B (SoC Broadcom BCM2711: 4 nhân ARM Cortex-A72 1.5 GHz hỗ trợ tập lệnh SIMD NEON, GPU tích hợp VideoCore VI dùng chung 4 GB LPDDR4, bộ đếm phần cứng Watchdog `bcm2835_wdt`, thẻ nhớ microSD NAND Flash, quạt tản nhiệt chân vật lý 4/6).
- **Ngoại vi gắn trực tiếp:** 01 đầu đọc thẻ RFID MFRC522 (bus SPI0 tốc độ thấp, nguồn 3.3V chân 17), 01 động cơ Servo SG90 làm barrier (chân 12 GPIO18 PWM, nguồn 5V rời nối chung GND chân 14 kèm tụ lọc), 02 webcam USB 2.0 Logitech C270 HD (truyền luồng MJPEG qua V4L2; giao diện [`tram_gui.py`](../edge-pi/tram_gui.py) qua VNC/HDMI thay màn hình LCD 16x2).
- **Máy trạm & Đám mây:** 01 Laptop quản trị chạy công cụ đăng ký khuôn mặt cục bộ ([`registration-tool/`](../registration-tool/)), Vercel Serverless khu vực `sin1` ([`backend/app.py`](../backend/app.py), [`frontend/index.html`](../frontend/index.html)), Neon Serverless PostgreSQL + `pgvector` ([`database/`](../database/)) và Google Colab miễn phí (GPU NVIDIA Tesla T4 dùng huấn luyện, xuất mô hình NCNN và đo đối chứng kiến trúc GPU/SoC).

---

## 2. Bảng Ánh Xạ 7 Chuyên Đề Bài Giảng C302 Sang Các Hạng Mục Nâng Cấp V2

| Chuyên đề bài giảng | Nguyên lý cốt lõi trong học liệu | Giải pháp kỹ thuật đã triển khai ở `Release V2` | Tệp mã nguồn thực thi |
|---|---|---|---|
| **Lecture 1: Elements of Computer System** | Quản trị độ phức tạp (`Modularity`, `Abstraction`, `Layering`); mô hình RFID IoT/MVC hai chế độ `Online` và `Offline`; bảo mật xuyên tầng. | Đồng bộ tự động bộ nhớ đệm cư dân, trạng thái khóa thẻ, biển số và vector 512 chiều từ Neon xuống trạm biên bằng `ETag` (`HTTP 304`); bổ sung API khóa/mở thẻ và gỡ xe kẹt trên Web Admin. | [`backend/app.py`](../backend/app.py), [`frontend/index.html`](../frontend/index.html), [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py), [`edge-pi/tram.py`](../edge-pi/tram.py) |
| **Lecture 2: SoC Technology & Methodology** | Kiến trúc MPSoC không đồng nhất (CPU + GPU + ISP + High/Low-speed Bus + RAM chung); `HW/SW Codesign`; chu trình xoắn ốc `V1 -> V2`; `Executable Specification & Testbench`. | Đồng nhất hàm khoảng cách chỉnh sửa **Levenshtein** giữa Backend và Edge; tách tải nén MJPEG trên bus USB 2.0 khỏi bus SPI0; xây dựng Testbench tự động kiểm chứng chéo toàn hệ thống. | [`backend/app.py`](../backend/app.py), [`edge-pi/main_edge.py`](../edge-pi/main_edge.py), [`edge-pi/nhan_dien_bien_so.py`](../edge-pi/nhan_dien_bien_so.py), [`edge-pi/tools/danh_gia_v2.py`](../edge-pi/tools/danh_gia_v2.py) |
| **Lecture 2.1: GPU & Parallel Compute** | Khác biệt giữa CPU (ít nhân, rẽ nhánh phức tạp, trễ thấp ở `batch=1`) và GPU (`NVIDIA Tesla`, hàng nghìn ALU song song, băng thông lớn cho `AI Training` và lô lớn); chi phí chép bộ nhớ `Host <-> Device`. | Tự động nhận độ phân giải gọn `imgsz=320/416` cho mô hình ký tự `m_ky_tu`; bổ sung công cụ xuất NCNN và đo đối chứng định lượng giữa GPU Tesla T4 (CUDA FP16/FP32), CPU x86 và ARM Cortex-A72 NEON theo kích thước lô `batch = 1, 8, 16, 32`. | [`edge-pi/nhan_dien_bien_so.py`](../edge-pi/nhan_dien_bien_so.py), [`edge-pi/tools/benchmark_gpu_soc.py`](../edge-pi/tools/benchmark_gpu_soc.py) |
| **Lecture 3.1: HW/SW Testing** | Đường cong bồn tắm (`Burn-in`, `Useful Life`, `Wear-out`); mô hình chữ V (`V-Model`); 7 bước kiểm thử phần cứng (giả lập linh kiện thiếu, tự động hóa khâu lặp lại). | Xây dựng bộ kiểm thử hợp đồng tự động theo ma trận V-Model (`V-01` đến `V-04`), chạy độc lập cả khi không cắm camera/RFID thật. | [`edge-pi/phan_cung.py`](../edge-pi/phan_cung.py), [`edge-pi/tools/danh_gia_v2.py`](../edge-pi/tools/danh_gia_v2.py) |
| **Lecture 3.2: Performance & Evaluation** | Phân cấp độ trễ bộ nhớ/mạng; `Concurrency`, `Caching` ($L = C_{\text{cache}} + P_{\text{miss}} \cdot C_{\text{remote}}$), `Priority Scheduling`, `Dallying`, `Speculation`; **Định luật Amdahl**. | Chạy song song 2+2 luồng Biển số + Khuôn mặt trên 4 nhân Cortex-A72; đọc trước suy đoán biển số (`BoDocTruocBienSo`, `TTL = 1,8 s`) khi xe tiến vào vùng nhìn; luồng xả hàng đợi `gui_bu` tự nhường ưu tiên (`uu_tien_cong`) khi có xe quẹt thẻ mới. | [`edge-pi/demo.py`](../edge-pi/demo.py), [`edge-pi/main_edge.py`](../edge-pi/main_edge.py), [`edge-pi/tram.py`](../edge-pi/tram.py), [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py) |
| **Lecture 4: Fault-Tolerance** | 6 nguồn lỗi; quy trình chịu lỗi 7 bước (gồm Bước 6–7 quan sát lỗi che giấu và phản hồi vận hành); chỉ số `TTF`, `TTR`, `MTTF`, `MTTR`, `Availability`. | Dư thừa không gian chéo 2 camera (`CameraDuPhong`); giảm thời gian chờ mở lại nóng webcam từ `3,0 s` xuống `0,4 s` (cắt hơn một nửa `MTTR` camera); đẩy trực tiếp `MTTF`, `MTTR`, `Availability` và cảnh báo lệch kết quả hậu kiểm lên Web Admin. | [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py), [`edge-pi/nhat_ky_loi.py`](../edge-pi/nhat_ky_loi.py), [`edge-pi/tools/calculate_availability.py`](../edge-pi/tools/calculate_availability.py), [`frontend/index.html`](../frontend/index.html) |
| **Lecture 5: Embedded Software Architecture** | 4 lớp phần mềm nhúng (`Bootloader -> Kernel -> Root FS -> GUI`); dịch vụ `Init/systemd`; chống mòn khối xóa NAND Flash bằng `RAMDISK`; giao diện DVR và phân rã `% exe time`. | Đưa vòng đệm ảnh bằng chứng tạm lên `/dev/shm/nhaxe_it` (`tmpfs` trên RAM, giới hạn 120 tệp); đóng gói `nhaxe-tram.service` (`Nice=-5`) kèm kích hoạt phần cứng Watchdog `bcm2835_wdt`; hiển thị `% exe time` trên `tram_gui.py` và `tong_ket.py`. | [`edge-pi/luu_tru.py`](../edge-pi/luu_tru.py), [`edge-pi/tram_gui.py`](../edge-pi/tram_gui.py), [`edge-pi/tools/tong_ket.py`](../edge-pi/tools/tong_ket.py), [`edge-pi/deploy/`](../edge-pi/deploy/) |

---

## 3. Kết Quả Kiểm Chứng Tự Động & Đối Sánh V1 vs V2 (Dữ Liệu Cho Chương 5)

Các bảng số liệu dưới đây được sinh tự động và tái lập hoàn toàn bằng lệnh:

```bash
python edge-pi/tools/danh_gia_v2.py --md bao_cao_danh_gia_v2.md
```

### 3.1 Kiểm chứng Hợp đồng Hệ thống theo V-Model (Mục 3.4 & 5.1)

| Mã bài đo | Hạng mục kiểm chứng | Kết quả |
|---|---|---|
| `V-01` | Đồng nhất độ đo Levenshtein (`Backend = Edge Server = Edge Local`, ngưỡng `85%`) | **ĐẠT (PASS)** |
| `V-02` | Tách biển 2 dòng xoay nghiêng `25°` (ma trận hóa 81 góc) và sửa lỗi ký tự theo vị trí | **ĐẠT (PASS)** |
| `V-03` | Phân tách Cosine 512 chiều giữa chủ thẻ (`≥ 0,35`) và người lạ (`< 0,35`) | **ĐẠT (PASS)** |
| `V-04` | Xác thực Offline qua `Edge Cache`: chặn thẻ vừa bị khóa trên Web và duyệt `FaceID` dự phòng | **ĐẠT (PASS)** |

### 3.2 Tăng tốc Đa nhân theo Định luật Amdahl & Độ trễ Đường găng (Mục 5.2)

Với tỷ lệ phần tính toán suy luận song song hóa được ở làn vào $f \approx 95,1\%$ trên tổng thời gian xử lý tại biên:

| Cấu hình vận hành | Độ trễ quẹt thẻ → lệnh mở cổng (ms) | Chu kỳ phục vụ gồm cơ khí 1,2 s (s) | Thông năng cực đại (xe/phút) |
|---|---:|---:|---:|
| `V1` – Làn vào tuần tự + CSDL nguội (chưa giữ ấm) | **1343 ms** | 2,54 s | **23,6** |
| `V1` – Làn vào tuần tự + Giữ ấm kết nối CSDL | **593 ms** | 1,79 s | **33,5** |
| `V2` – Song song 2+2 nhân Cortex-A72 + OCR `imgsz=320` + Giữ ấm CSDL | **380 ms** | 1,58 s | **38,0** |
| `V2` – Biển rõ + Trúng bộ đệm Đọc trước suy đoán (`Speculation Hit`) | **205 ms** | 1,41 s | **42,7** |
| `V2` – Xác thực cục bộ từ `Edge Cache` (`Offline / Local-First`) | **164 ms** | 1,36 s | **44,0** |

### 3.3 Mô hình Toán học Bộ nhớ đệm & Đọc trước: $L_{\text{eff}} = C_{\text{cache}} + P_{\text{miss}} \cdot C_{\text{remote}}$ (Mục 5.2)

| Tỷ lệ trúng Đọc trước / Cache (%) | Xác suất trượt $P_{\text{miss}}$ (%) | Độ trễ hiệu dụng $L_{\text{eff}}$ (ms) | Thông năng cổng (xe/phút) |
|---:|---:|---:|---:|
| 0% | 100% | **349,0 ms** | 38,7 |
| 50% | 50% | **184,5 ms** | 43,3 |
| 70% | 30% | **118,7 ms** | 45,5 |
| 85% | 15% | **69,4 ms** | 47,3 |
| 95% | 5% | **36,5 ms** | 48,5 |

### 3.4 Bảng Đối sánh Độ tin cậy & Chịu lỗi `M1 (Release V1)` vs `M2 (Release V2)` (Mục 5.3)

Áp cùng lịch tiêm 6 nguồn lỗi chuẩn hóa trên cửa sổ quan sát $T = 3600\text{ s}$ (1 giờ):

| Chỉ số đo lường | Hệ thống `M1 (Release V1)` | Hệ thống `M2 (Release V2)` | Mức cải thiện `V1 → V2` |
|---|---:|---:|---|
| Tổng thời gian phiên quan sát `T` | 3600 s | 3600 s | Cùng lịch tiêm 6 nguồn lỗi |
| Số lần ngừng phục vụ `N` (`FAILURE`) | 5 lần | **2 lần** | Giảm 3 lần ngừng nhờ che giấu lỗi |
| Số lỗi được che giấu (`MASKED_FAULT`, `TTR = 0`) | 0 lần | **3 lần** | Xe vẫn qua cổng bình thường |
| Tổng thời gian chạy tốt `ΣTTF` | 3370,0 s | **3593,4 s** | +223,4 s phục vụ |
| Tổng thời gian ngừng `ΣTTR` | 230,0 s | **6,6 s** | Giảm **97,1%** thời gian chết |
| `MTTF = ΣTTF / N` | 674,0 s | **1796,7 s** | Tăng gấp **2,67 lần** |
| `MTTR = ΣTTR / N` | 46,0 s | **3,3 s** | Tự hồi phục nhanh gấp **13,9 lần** |
| **Availability = MTTF / (MTTF + MTTR)** | **93,6111%** | **99,8167%** | **+6,2056 điểm %** |
| Số chữ số 9 (`Nines = -log10(1 - A)`) | 1,19 nines | **2,74 nines** | Tiệm cận mốc 3 chữ số 9 dù tiêm lỗi dày |

---

## 4. Danh Mục Kiểm Tra Hoàn Thiện Báo Cáo Cuối Kỳ (Tuần 13–15)

1. **Mục 3.4 (*Thiết kế kiểm tra và đánh giá hệ thống*):** Đưa sơ đồ V-Model từ Bảng 3.1, định nghĩa công thức `Latency`, `Throughput`, `FAR/FRR` và chuỗi `TTF / TTR / MTTF / MTTR / Availability`.
2. **Chương 5 (*Đánh giá và kiểm tra*):**
   - Kịch bản kiểm tra thực tế trên Pi 4 (`tools/tiem_loi.md`, `kich_ban_A_khong_bien.md`, `kich_ban_B_co_bien.md`) kết hợp số liệu chuẩn hóa từ `tools/danh_gia_v2.py`.
   - Bảng phân rã `% exe time` xuất từ `python tools/tong_ket.py` và bảng đối chứng `Tesla T4 GPU vs CPU vs Pi 4 NEON` xuất từ `python tools/benchmark_gpu_soc.py`.
   - Bảng `Availability` thực nghiệm từ `python tools/calculate_availability.py --phien all --md` đặt cạnh Bảng đối sánh kiến trúc `M1 vs M2` ở Mục 3.4.
3. **Năm Phụ lục bắt buộc cuối báo cáo:**
   - **Phụ lục 1:** Đề cương (Proposal), phân công nhiệm vụ, quy chế làm việc nhóm và biểu đồ Gantt tuần 1–15.
   - **Phụ lục 2:** Sơ đồ nguyên lý đấu nối Header J8 40 chân (nguồn rời Servo + tụ lọc, SPI0 RC522, 2 Webcam USB) và sơ đồ khối SoC Broadcom BCM2711.
   - **Phụ lục 3:** Sơ đồ kiến trúc phần mềm nhúng 4 lớp và lưu đồ giải thuật xác thực kép + đồng bộ `Edge Cache ETag`.
   - **Phụ lục 4:** Lược đồ CSDL quan hệ 8 bảng trên Neon PostgreSQL (`init_parking_db.sql`) và 2 bảng SQLite tại biên (`offline_queue.db`, `ft_log.db`).
   - **Phụ lục 5:** Bảng tự đánh giá mức độ hoàn thành của từng thành viên.
