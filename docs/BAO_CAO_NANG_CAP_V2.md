# Báo Cáo Kiến Trúc Nâng Cấp & Đánh Giá Định Lượng Phiên Bản V2 (0 VNĐ Phần Cứng)

Tài liệu này tổng hợp toàn bộ cơ sở thiết kế, ánh xạ lý thuyết môn **Kiến trúc Hệ thống Máy tính (C302 – TS. Nguyễn Minh Sơn)** và kết quả kiểm chứng định lượng giữa phiên bản giữa kỳ (`Release V1`) với phiên bản cuối kỳ (`Release V2`) của **Nhóm Nhà xe IT** (phần nghiên cứu/tối ưu mô hình AI biên và thiết kế nâng cấp kiến trúc, hiệu năng, chịu lỗi `Release V2` do **Hồ Thiện Nhân** thực hiện; xem thêm sổ tay trình bày bảo vệ tại [`PHAN_CONG_VA_TRINH_BAY_HO_THIEN_NHAN.md`](./PHAN_CONG_VA_TRINH_BAY_HO_THIEN_NHAN.md)). Nội dung dùng làm tài liệu tham chiếu trực tiếp để biên soạn **Mục 3.4**, **Chương 5** và **5 Phụ lục** trong báo cáo cuối kỳ.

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
| **Lecture 1: Elements of Computer System** | Quản trị độ phức tạp (`Modularity`, `Abstraction`, `Layering`); mô hình RFID IoT/MVC hai chế độ `Online` và `Offline`; bảo mật xuyên tầng. | Đồng bộ tự động bộ nhớ đệm cư dân, trạng thái khóa thẻ, biển số và vector 512 chiều từ Neon xuống trạm biên bằng `ETag` (`HTTP 304`, kiểm tra dấu vân tay siêu nhẹ trước khi đọc vector); chặn tráo xe ở chiều ra bằng bảng quyết định biển số 3 trạng thái; bổ sung API khóa/mở thẻ và gỡ xe kẹt trên Web Admin. | [`backend/app.py`](../backend/app.py), [`frontend/index.html`](../frontend/index.html), [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py), [`edge-pi/tram.py`](../edge-pi/tram.py) |
| **Lecture 2: SoC Technology & Methodology** | Kiến trúc MPSoC không đồng nhất (CPU + GPU + ISP + High/Low-speed Bus + RAM chung); `HW/SW Codesign`; chu trình xoắn ốc `V1 -> V2`; `Executable Specification & Testbench`. | Đồng nhất chuẩn hóa chữ-số và hàm khoảng cách chỉnh sửa **Levenshtein** giữa Backend và Edge; tách tải nén MJPEG trên bus USB 2.0 khỏi bus SPI0; xây dựng Testbench tự động kiểm chứng 6 hợp đồng cốt lõi toàn hệ thống. | [`backend/app.py`](../backend/app.py), [`edge-pi/main_edge.py`](../edge-pi/main_edge.py), [`edge-pi/nhan_dien_bien_so.py`](../edge-pi/nhan_dien_bien_so.py), [`edge-pi/tools/danh_gia_v2.py`](../edge-pi/tools/danh_gia_v2.py) |
| **Lecture 2.1: GPU & Parallel Compute** | Khác biệt giữa CPU (ít nhân, rẽ nhánh phức tạp, trễ thấp ở `batch=1`) và GPU (`NVIDIA Tesla`, hàng nghìn ALU song song, băng thông lớn cho `AI Training` và lô lớn); chi phí chép bộ nhớ `Host <-> Device`. | Tự động nhận độ phân giải gọn `imgsz=320/416` cho mô hình ký tự `m_ky_tu`; bổ sung công cụ xuất NCNN và đo đối chứng định lượng giữa GPU Tesla T4 (CUDA FP16/FP32), CPU x86 và ARM Cortex-A72 NEON theo kích thước lô `batch = 1, 8, 16, 32`. | [`edge-pi/nhan_dien_bien_so.py`](../edge-pi/nhan_dien_bien_so.py), [`edge-pi/tools/benchmark_gpu_soc.py`](../edge-pi/tools/benchmark_gpu_soc.py) |
| **Lecture 3.1: HW/SW Testing** | Đường cong bồn tắm (`Burn-in`, `Useful Life`, `Wear-out`); mô hình chữ V (`V-Model`); 7 bước kiểm thử phần cứng (giả lập linh kiện thiếu, tự động hóa khâu lặp lại). | Xây dựng bộ kiểm thử hợp đồng tự động theo ma trận V-Model (`V-01` đến `V-06`), báo lỗi trung thực khi linh kiện thật vắng mặt ngoài ý muốn và tự thử gắn lại nóng qua SPI. | [`edge-pi/phan_cung.py`](../edge-pi/phan_cung.py), [`edge-pi/tools/danh_gia_v2.py`](../edge-pi/tools/danh_gia_v2.py) |
| **Lecture 3.2: Performance & Evaluation** | Phân cấp độ trễ bộ nhớ/mạng; `Concurrency`, `Caching` ($L = C_{\text{hit}} + P_{\text{miss}} \cdot C_{\text{miss}}$), `Priority Scheduling`, `Dallying`, `Speculation`; **Định luật Amdahl** & trần `Task-DAG`. | Chạy song song 2+2 luồng Biển số + Khuôn mặt trên 4 nhân Cortex-A72 (khóa cứng `SessionOptions` chống tranh chấp luồng); đọc trước suy đoán biển số có kiểm chứng thẻ khung (`Speculation + Tag Verification`, `TTL = 1,8 s`); luồng xả hàng đợi `gui_bu` tự nhường ưu tiên (`uu_tien_cong`) khi có xe quẹt thẻ mới. | [`edge-pi/demo.py`](../edge-pi/demo.py), [`edge-pi/khuon_mat.py`](../edge-pi/khuon_mat.py), [`edge-pi/tram.py`](../edge-pi/tram.py), [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py) |
| **Lecture 4: Fault-Tolerance** | 6 nguồn lỗi; quy trình chịu lỗi 7 bước (gồm Bước 6–7 quan sát lỗi che giấu và phản hồi vận hành); chỉ số `TTF`, `TTR`, `MTTF`, `MTTR`, `Availability`. | Dư thừa không gian chéo 2 camera (`CameraDuPhong`); giảm thời gian chờ mở lại nóng webcam từ `3,0 s` xuống `0,4 s`; phân biệt tắt nguồn nghỉ qua đêm với treo cứng Watchdog bằng `nhip_song`; đẩy `MTTF`, `MTTR`, `Availability` (kèm khoảng tin cậy 95% Wilson) và cảnh báo hậu kiểm lên Web Admin. | [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py), [`edge-pi/nhat_ky_loi.py`](../edge-pi/nhat_ky_loi.py), [`edge-pi/tools/calculate_availability.py`](../edge-pi/tools/calculate_availability.py), [`frontend/index.html`](../frontend/index.html) |
| **Lecture 5: Embedded Software Architecture** | 4 lớp phần mềm nhúng (`Bootloader -> Kernel -> Root FS -> GUI`); dịch vụ `Init/systemd`; chống mòn khối xóa NAND Flash bằng `RAMDISK`; giao diện DVR và phân rã `% exe time`. | Đưa vòng đệm ảnh bằng chứng tạm lên `/dev/shm/nhaxe_it` (`tmpfs` trên RAM, giới hạn 120 tệp) kèm bộ đệm trạng thái lỗi trên RAM; đóng gói `nhaxe-tram.service` (`CFS Nice=-5`, khóa độc quyền `flock`) kèm phần cứng Watchdog `bcm2835_wdt`; hiển thị `% exe time` trên `tram_gui.py` và `tong_ket.py`. | [`edge-pi/luu_tru.py`](../edge-pi/luu_tru.py), [`edge-pi/tram_gui.py`](../edge-pi/tram_gui.py), [`edge-pi/tools/tong_ket.py`](../edge-pi/tools/tong_ket.py), [`edge-pi/deploy/`](../edge-pi/deploy/) |

---

## 3. Kết Quả Kiểm Chứng Tự Động & Đối Sánh V1 vs V2 (Dữ Liệu Cho Chương 5)

Các bảng số liệu dưới đây được sinh tự động và tái lập bằng lệnh:

```bash
python edge-pi/tools/danh_gia_v2.py --md bao_cao_danh_gia_v2.md
```

### 3.1 Kiểm chứng Hợp đồng Hệ thống theo V-Model (Mục 3.4 & 5.1)

| Mã bài đo | Hạng mục kiểm chứng | Kết quả |
|---|---|---|
| `V-01` | Đồng nhất chuẩn hóa biển số và độ đo Levenshtein (`Backend = Edge Server = Edge Local`, ngưỡng `85%`) | **ĐẠT (PASS)** |
| `V-02` | Tách biển 2 dòng xoay nghiêng `25°` (ma trận hóa 81 góc có ràng buộc hình học) và sửa lỗi ký tự theo vị trí | **ĐẠT (PASS)** |
| `V-03` | Phân tách Cosine 512 chiều giữa chủ thẻ (`≥ 0,35`) và người lạ (`< 0,35`) | **ĐẠT (PASS)** |
| `V-04` | Nguồn chân lý `Edge Cache`: chặn thẻ bị khóa, chặn thẻ đã xóa/thu hồi (không rơi về `cu_dan.json` cũ) và duyệt `FaceID` dự phòng | **ĐẠT (PASS)** |
| `V-05` | Bảng quyết định biển số 3 trạng thái ở chiều RA: cho qua khi che biển + đúng mặt, từ chối cứng biển VN hợp lệ của xe khác (`< 55%`) | **ĐẠT (PASS)** |
| `V-06` | Đọc trước suy đoán có kiểm chứng thẻ khung (`Speculation Tag-Verify`): commit khi xe đứng yên, tự hủy (`squash`) khi xe nối đuôi đổi biển | **ĐẠT (PASS)** |
| `V-07` | Gom cụm đa góc trên mặt cầu đơn vị `512-D` (`Spherical k-Center` + Voronoi có trọng số FIQA, bộ nhớ `O(N·D)`): phủ đủ 5 cụm tư thế, chặn tâm nhiễu rìa và bất biến tuyệt đối theo thứ tự tải ảnh | **ĐẠT (PASS)** |
| `V-08` | Kiểm chứng đường chạy thật `LAB-CLAHE` có điều kiện (chỉ thử lại khi lượt đầu lỗi định dạng, kiểm chứng đồng thuận chống biển ảo `L1`) và chọn mặt tiền cảnh kết hợp `FIQA` | **ĐẠT (PASS)** |

### 3.2 Tăng tốc Đa nhân (Amdahl vs Task-DAG) & Độ trễ Đường găng (Mục 5.2)

Ở làn vào của bản `V2`, khối tính toán tại biên gồm phần tuần tự `20 ms` (giải mã khung V4L2 + kiểm chứng thẻ khung + điều khiển PWM) và hai nhánh AI độc lập không đối xứng: nhận diện biển số `144 ms` (`YOLO26n 98 ms + YOLOv10n OCR 320 46 ms`) song song với trích xuất khuôn mặt `175 ms` (`InsightFace buffalo_sc`). Tỷ lệ phần song song hóa đạt $f = 319 / 339 \approx 94,1\%$. Trong khi Định luật Amdahl đồng nhất cho cận trên lý thuyết $S(4) = 3,40\times$ khi chia nhỏ vô hạn, đồ thị tác vụ 2 nhánh (`Task-DAG`) bị chặn dưới bởi nhánh dài nhất $T_{\min} = 20 + \max(144, 175) = 195\text{ ms}$, đạt mức tăng tốc cục bộ tối đa $S_{\text{DAG}}(4) = 339 / 195 = \mathbf{1,74\times}$ khi cấp `2 + 2` luồng vừa khít 4 nhân Cortex-A72:

| Cấu hình vận hành | Độ trễ quyết định (ms) | Thông năng xử lý máy tính (lượt/phút) | Chu kỳ làn gồm `BARRIER_MO_GIAY = 5,0 s` (s) | Thông năng làn tuần tự (xe/phút) |
|---|---:|---:|---:|---:|
| `V1` – Làn vào tuần tự (`OCR 640`) + CSDL nguội | **1343 ms** | 44,7 | 6,34 s | **9,5** |
| `V1` – Làn vào tuần tự (`OCR 640`) + Giữ ấm CSDL | **593 ms** | 101,2 | 5,59 s | **10,7** |
| `V2` – Song song 2+2 nhân Cortex-A72 + `OCR 320` + Giữ ấm CSDL | **380 ms** | 157,9 | 5,38 s | **11,2** |
| `V2` – Biển rõ + Trúng bộ đệm Đọc trước suy đoán (`Speculation Hit`) | **205 ms** | 292,7 | 5,21 s | **11,5** |
| `V2` – Xác thực cục bộ từ `Edge Cache` (`Offline / Local-First`) | **164 ms** | 365,9 | 5,16 s | **11,6** |

### 3.3 Mô hình Toán học Đọc trước trên Luồng Biển số Chính (`ALPR_PRIMARY`): $L_{\text{eff}} = C_{\text{hit}} + P_{\text{miss}} \cdot C_{\text{miss}}$ (Mục 5.2)

Áp dụng phương trình độ trễ phân cấp (Lecture 3.2, slide 18) cho luồng chính `ALPR_PRIMARY` với chi phí trúng bộ đệm đọc trước ở chế độ Online $C_{\text{hit,on}} = 16 + 4 + 185 = 205,0\text{ ms}$, ở chế độ Offline $C_{\text{hit,off}} = 20,0\text{ ms}$ và chi phí phạt khi trượt bộ đệm đọc trước phải chạy lại nhánh YOLO biển số $C_{\text{miss}} = 98 + 46 = 144,0\text{ ms}$ (trường hợp biển bị che như kịch bản `L1` khi đã có `bien_goi_y`, nhánh dự phòng `FACE_BACKUP` chạy tiếp `buffalo_sc` mất thêm `175 ms`, tổng `~524 ms`, vẫn thấp hơn nhiều ngưỡng `S-11 = 1500 ms`):

| Tỷ lệ trúng Speculation (%) | Xác suất trượt $P_{\text{miss}}$ (%) | $L_{\text{eff}}$ chế độ Online (ms) | $L_{\text{eff}}$ chế độ Offline Cache (ms) | Thông năng làn Online (xe/phút) |
|---:|---:|---:|---:|---:|
| 0% | 100% | **349,0 ms** | 164,0 ms | 11,2 |
| 50% | 50% | **277,0 ms** | 92,0 ms | 11,4 |
| 70% | 30% | **248,2 ms** | 63,2 ms | 11,4 |
| 85% | 15% | **226,6 ms** | 41,6 ms | 11,5 |
| 100% | 0% | **205,0 ms** | 20,0 ms | 11,5 |

### 3.4 Mô hình Giải tích Độ tin cậy & Chịu lỗi `M1 (Release V1)` vs `M2 (Release V2)` (Mục 5.3)

Bảng dưới đây đối sánh hai kiến trúc bằng **mô hình giải tích tham số hóa trực tiếp từ hằng số mã nguồn** trên cùng cửa sổ $T = 3600\text{ s}$ (1 giờ) với 6 nguồn lỗi chuẩn hóa (trong đó lỗi reset 2 webcam trên `M2` mất $2,0 + 2,0 + 0,4 + 0,5 = 4,9\text{ s}$, lỗi tiến trình bị `SIGKILL` mất `RestartSec 2,0 s + nạp mô hình 11,5 s = 13,5 s`). Số liệu thực nghiệm hiện trường trên Raspberry Pi 4 được trình bày tách biệt từ `ft_log.db` qua `calculate_availability.py`:

| Chỉ số đo lường | Hệ thống `M1 (Release V1)` | Hệ thống `M2 (Release V2)` | Mức cải thiện `V1 → V2` |
|---|---:|---:|---|
| Tổng thời gian cửa sổ phân tích `T` | 3600 s | 3600 s | Cùng lịch tiêm 6 nguồn lỗi |
| Số lần ngừng phục vụ `N` (`FAILURE`) | 5 lần | **2 lần** | Giảm 3 lần ngừng nhờ che giấu lỗi |
| Số lỗi được che giấu (`MASKED_FAULT`, `TTR = 0`) | 0 lần | **3 lần** | Xe vẫn qua cổng bình thường |
| Tổng thời gian chạy tốt `ΣTTF` | 3370,0 s | **3581,6 s** | +211,6 s phục vụ |
| Tổng thời gian ngừng `ΣTTR` | 230,0 s | **18,4 s** | Giảm **92,0%** thời gian chết |
| `MTTF = ΣTTF / N` | 674,0 s | **1790,8 s** | Tăng gấp **2,66 lần** |
| `MTTR = ΣTTR / N` | 46,0 s | **9,2 s** | Tự hồi phục nhanh gấp **5,0 lần** |
| **Availability = MTTF / (MTTF + MTTR)** | **93,6111%** | **99,4889%** | **+5,8778 điểm %** |
| Số chữ số 9 (`Nines = -log10(1 - A)`) | 1,19 nines | **2,29 nines** | Tăng **+1,10 nines** dưới cùng lịch lỗi |

### 3.5 Biên Giới Chịu Lỗi Phần Cứng & Quỹ Tài Nguyên Đám Mây (Nguyên Tắc "Be Explicit" – Lecture 4)

Do ràng buộc chi phí mua thêm bằng **0 VNĐ**, hệ thống vẫn tồn tại các điểm lỗi đơn phần cứng (`Hardware SPOF`) mắc nối tiếp cần nêu tường minh trong báo cáo:
- **Bo mạch Raspberry Pi 4, thẻ nhớ microSD và nguồn cấp 5V:** Nếu mất điện lưới hoặc hỏng thẻ nhớ gốc thì trạm ngừng hoạt động; bản `V2` giảm thiểu rủi ro bằng cách đưa ảnh tạm lên `RAMDISK /dev/shm`, giữ bộ đệm trạng thái lỗi trên RAM, tách riêng Adapter 5V của Servo SG90 và bật phần cứng Watchdog `bcm2835_wdt` (`15 s`) để tự khởi động lại khi treo nhân.
- **Đầu đọc thẻ MFRC522 (SPI0) và động cơ Servo SG90:** Chỉ có 01 bộ cho sa bàn; khi dây SPI lỏng, `phan_cung.py` tự động báo `FAILURE rfid`, thử khởi tạo lại chip mỗi `2,0 s` và cho phép bảo vệ nhập mã/bấm nút quẹt thẻ ảo trên `tram_gui.py`.
- **Quỹ tính toán Neon Free Tier (`100 CU-giờ/tháng`, tương đương `~400 giờ` hoạt động ở mức `0,25 CU`):** Sau `30 phút` không có xe qua cổng (`GIU_AM_DB_TRONG_GIAY = 1800 s`), trạm biên gửi bản tin xác nhận trạng thái nghỉ tiết kiệm (`online_mode = IDLE`) lên Web Admin rồi tạm ngưng cả `/api/ping-db`, `cache-sync` lẫn `heartbeat` cho tới khi có lượt quẹt thẻ kế tiếp; đồng thời trang Dashboard Web Admin cũng tự dừng làm mới nền mỗi 30 giây khi thấy toàn bộ cổng đang `IDLE` (vẫn giữ nút `↻ Làm mới` thủ công), giúp Neon đưa compute về trạng thái ngủ (`scale-to-zero`) mà không bị hiểu nhầm là mất kết nối (`STALE`).
- **Tối ưu ngầm theo nghiên cứu mới (`2024–2026`, giữ nguyên 100% luồng thao tác của nhóm):** Hệ thống bổ sung 4 cơ chế chạy ngầm không phát sinh thêm lượt gọi mô hình ở điều kiện đủ sáng chuẩn: (1) giữ nguyên quy tắc ưu tiên chủ thể lớn nhất gần camera (`diện tích >= 75%` mặt lớn nhất), phân xử đồng hạng bằng điểm hữu ích sinh trắc học `FIQA` (`MagFace`/`AdaFace` `embedding_norm` + độ đối xứng 5 điểm mốc `kps`, tham chiếu `ISO/IEC 29794-5:2024`, chi phí tính toán `< 0,1 ms`) và gom cụm đăng ký đa tư thế `Spherical k-Center` (`O(N·D)`) bất biến tuyệt đối theo thứ tự tải ảnh; (2) khôi phục tương phản cục bộ có điều kiện `LAB-CLAHE` bỏ qua hoàn toàn khi lượt đầu đã khớp định dạng biển VN hoặc đã thấy mặt, đồng thời kiểm tra độ tin cậy và tính đồng thuận trước khi nhận kết quả thử lại để không sinh biển ảo làm chặn nhầm kịch bản che biển `L1`; (3) đọc thụ động nhiệt độ SoC `BCM2711` và xung nhịp `DVFS` từ `sysfs` (`< 0,1 ms` mỗi chu kỳ nhịp tim) gửi kèm lên Web Admin để cảnh báo sớm hạ xung nhiệt (`>= 80 °C`); (4) giới hạn tốc độ xác thực sai trong bộ nhớ từng tiến trình/instance trên Cloud (`>= 30` lần sai khóa/60 giây theo `scope` và `IP` trả `HTTP 429` mà không chạm kết nối CSDL Neon, trong khi khóa hợp lệ luôn được phép đi qua ngay cả sau cùng một địa chỉ NAT/proxy).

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
   - **Phụ lục 4:** Lược đồ CSDL quan hệ 8 bảng trên Neon PostgreSQL (`init_parking_db.sql`) và 2 tệp CSDL SQLite tại biên chứa 4 bảng cục bộ (`offline_queue.db` gồm `hang_doi`; `ft_log.db` gồm `phien`, `su_kien`, `nhip_song`).
   - **Phụ lục 5:** Bảng tự đánh giá mức độ hoàn thành của từng thành viên (chi tiết phần Mô hình AI + Nâng cấp Kiến trúc & Chịu lỗi `Release V2` của **Hồ Thiện Nhân** đối chiếu tại [`PHAN_CONG_VA_TRINH_BAY_HO_THIEN_NHAN.md`](./PHAN_CONG_VA_TRINH_BAY_HO_THIEN_NHAN.md)).
