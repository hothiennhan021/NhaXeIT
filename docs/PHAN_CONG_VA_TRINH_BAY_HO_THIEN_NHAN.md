# Tổng Hợp Phần Thực Hiện & Ghi Chú Trình Bày Bảo Vệ Cuối Kỳ – Hồ Thiện Nhân

- **Họ và tên:** Hồ Thiện Nhân (Nhóm Nhà xe IT)
- **Môn học:** Kiến trúc Hệ thống Máy tính (C302) · **GVHD:** TS. Nguyễn Minh Sơn
- **Phạm vi phụ trách chính:** (1) Toàn bộ mảng Khảo sát, Huấn luyện, Tối ưu và Triển khai Mô hình AI Biên (`V1 -> V2`); (2) Thiết kế và Hiện thực Nâng cấp Kiến trúc Hệ thống, Hiệu năng Đa nhân, Cơ chế Chịu lỗi, Hệ điều hành Nhúng và Bộ Kiểm chứng Định lượng `Release V2` (chi phí mua thêm phần cứng: **0 VNĐ**).

---

## 1. Bảng Chi Tiết Khối Lượng Công Việc Đã Thực Hiện (Dùng Cho Phụ Lục 1, Phụ Lục 5 & Slide Cá Nhân)

### 1.1 Mảng Mô hình AI trên Biên & Trạm Đăng ký (Từ Giai đoạn Giữa kỳ V1 đến V2)

| Hạng mục phụ trách | Nội dung kỹ thuật đã giải quyết | Tệp mã nguồn / Minh chứng |
|---|---|---|
| **Khảo sát & Huấn luyện mô hình trên GPU Colab (Tesla T4)** | Thực hiện khảo sát 3 vòng trên Google Colab (`YOLOv10n`, `YOLO11n`, `YOLO26n` cho phát hiện biển số; `YOLOv10n`, `YOLO11n` cho nhận dạng ký tự OCR; `InsightFace buffalo_sc` cho khuôn mặt). Chọn cặp tối ưu độ chính xác/độ trễ trên ARM CPU: `YOLO26n` (phát hiện biển) + `YOLOv10n` (đọc ký tự). | Thư mục Colab `Khao_Sat_Mo_Hinh/`, [`edge-pi/DOC_TRUOC.md`](../edge-pi/DOC_TRUOC.md) |
| **Biên dịch NCNN & Đối chứng kiến trúc GPU vs SoC (Lecture 2.1)** | Xuất trọng số sang định dạng `NCNN` tối ưu tập lệnh SIMD NEON của ARM Cortex-A72; nâng cấp bộ nạp tự nhận `imgsz=320/416/640` từ `metadata.yaml` (giảm thời gian OCR ký tự từ `115 ms` xuống `46 ms`); viết công cụ đo Latency (`batch=1`) và Throughput (`batch=1..32`) giữa GPU Tesla T4, CPU x86 và Pi 4. | [`edge-pi/nhan_dien_bien_so.py`](../edge-pi/nhan_dien_bien_so.py), [`edge-pi/tools/benchmark_gpu_soc.py`](../edge-pi/tools/benchmark_gpu_soc.py) |
| **Giải thuật Hậu xử lý Biển số Việt Nam & Tách dòng nghiêng** | Thiết kế `CameraNen` đọc luồng V4L2 MJPEG chỉ giải mã khi chụp (tiết kiệm `60–100 ms` CPU); ma trận hóa phép chiếu 81 góc (`-40°..+40°`) có ràng buộc hình học tách biển 2 dòng nghiêng; sửa nhầm ký tự theo vị trí (`O/D/Q -> 0`, `B -> 8`, `S -> 5`...), chuẩn hóa độ đo **Levenshtein** ngưỡng `Sim_BS >= 85%` và bổ sung nhánh cứu tương phản có điều kiện `LAB-CLAHE` có kiểm chứng đồng thuận khi biển bị tối/lóa (không tăng số lần suy luận khi lượt đọc đầu đã hợp lệ). | [`edge-pi/nhan_dien_bien_so.py`](../edge-pi/nhan_dien_bien_so.py), bài kiểm chứng `V-01`, `V-02`, `V-08` |
| **Nhận diện Khuôn mặt 512 chiều, FIQA & Khóa luồng ONNX** | Triển khai trích xuất vector chuẩn hóa L2 512 chiều bằng `buffalo_sc` (`det_size=320x320`), viết lệnh `chon-nguong` phân tích thực nghiệm `FAR / FRR / EER` xác lập ngưỡng an toàn `Sim_KM = 0,35` (`35%`); ưu tiên chủ thể tiền cảnh kết hợp điểm hữu ích sinh trắc học `FIQA` (`embedding_norm` theo `MagFace`/`ISO 29794-5:2024` + độ đối xứng 5 điểm mốc `kps`) và cứu sáng `LAB-CLAHE` cho ảnh tối; gắn lại `PickableInferenceSession` khóa cứng `intra_op_num_threads=2, inter_op_num_threads=1, allow_spinning=0`. | [`edge-pi/khuon_mat.py`](../edge-pi/khuon_mat.py), [`edge-pi/chup_mat.py`](../edge-pi/chup_mat.py), bài kiểm chứng `V-03`, `V-08` |
| **Trạm đăng ký Khuôn mặt cục bộ & Gom cụm đa tư thế `Spherical k-Center`** | Xây dựng công cụ thu thập 20 tư thế / 6 pha sáng tối trên máy quản trị, lọc nhiễu và gom tối đa 5 vector 512-D bằng giải thuật tất định `Spherical k-Center + Voronoi FIQA` bộ nhớ `O(N·D)` trên mặt cầu đơn vị (bất biến tuyệt đối theo thứ tự tải ảnh, tự gộp cụm đơn lẻ nhiễu, ảnh gốc giữ cục bộ, bảo vệ `X-Local-Token` + `Origin`); xây dựng luồng `demo.py` hỗ trợ quay/phát lại kịch bản kiểm thử tự động. | [`registration-tool/tram_dang_ky.py`](../registration-tool/tram_dang_ky.py), [`registration-tool/web_ui.py`](../registration-tool/web_ui.py), [`edge-pi/demo.py`](../edge-pi/demo.py), bài đo `V-07` |

### 1.2 Mảng Nâng cấp Kiến trúc Hệ thống, Hiệu năng, Chịu lỗi & OS Nhúng (`Release V2` – 0 VNĐ Phần cứng)

| Hạng mục nâng cấp V2 | Vấn đề kỹ thuật đã xử lý triệt để | Tệp mã nguồn thực thi |
|---|---|---|
| **1. Bảng quyết định biển số 3 trạng thái & Khóa giao dịch (Lecture 1)** | Chặn lỗ hổng tráo xe ở chiều `RA` (dùng thẻ + mặt thật của mình để dắt xe người khác ra khỏi bãi): nếu đọc rõ biển số VN hợp lệ nhưng `< 55%` so với biển đăng ký thì từ chối cứng, trong khi che biển/mờ biển vẫn cho dự phòng `FaceID` (`L1`). Tuần tự hóa lượt quẹt theo UID bằng `pg_advisory_xact_lock` trước khi đọc snapshot `READ COMMITTED`. | [`backend/app.py`](../backend/app.py), [`edge-pi/tram.py`](../edge-pi/tram.py), [`edge-pi/demo.py`](../edge-pi/demo.py), bài đo `V-05` |
| **2. Song song hóa 2+2 luồng AI & Định luật Amdahl / Task-DAG (Lecture 3.2)** | Chạy đồng thời nhánh Biển số (`144 ms`) và nhánh Khuôn mặt (`175 ms`) trên `ThreadPoolExecutor` chia khít `2 + 2` luồng cho 4 nhân Cortex-A72, rút thời gian AI cục bộ từ `339 ms` xuống `195 ms` (`S_DAG = 1,74x`), giảm độ trễ tổng thể làn vào từ `593 ms` xuống `380 ms`. | [`edge-pi/demo.py`](../edge-pi/demo.py), [`edge-pi/main_edge.py`](../edge-pi/main_edge.py), [`edge-pi/khuon_mat.py`](../edge-pi/khuon_mat.py) |
| **3. Đọc trước suy đoán có kiểm chứng thẻ khung (Speculation – Lecture 3.2)** | Xây dựng `BoDocTruocBienSo` nhận diện sẵn biển số khi xe vừa tiến vào vùng nhìn lúc cổng rảnh (`TTL = 1,8 s`). Trước khi commit tại thời điểm quẹt thẻ, kiểm chứng đồng thời độ lệch mức xám trung bình (`<= 18`) và phân vị `95%` (`<= 45`) trên hộp biển (`< 0,3 ms`) để tự hủy (`squash`) nếu xe nối đuôi đổi biển hoặc mất camera; rút độ trễ Online khi trúng bộ đệm xuống `205 ms`. | [`edge-pi/tram.py`](../edge-pi/tram.py), [`edge-pi/config.py`](../edge-pi/config.py), bài đo `V-06` |
| **4. Đồng bộ Bộ nhớ đệm Biên `ETag` & Chế độ `IDLE` (Lecture 1 & 3.2)** | Đồng bộ tự động thẻ, trạng thái khóa, biển số và vector 512 chiều từ Neon về `edge_cache_server.json` trong giao dịch `REPEATABLE READ` (kiểm tra dấu vân tay siêu nhẹ, trả `HTTP 304` tốn 0 byte khi không đổi). Đặt `edge_cache_server.json` làm nguồn chân lý duy nhất khi mất mạng (chặn cứng thẻ đã thu hồi, không rơi về `cu_dan.json` cũ). Tự chuyển sang `IDLE` sau 30 phút vắng xe để bảo toàn hạn mức `100 CU-giờ/tháng` của Neon. | [`backend/app.py`](../backend/app.py), [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py), [`edge-pi/tram.py`](../edge-pi/tram.py), bài đo `V-04` |
| **5. Chịu lỗi khép kín 7 bước & Hậu kiểm Offline (Lecture 4)** | Dư thừa không gian chéo 2 camera (`CameraDuPhong`), giới hạn khóa chụp `1,5 s`, rút `MTTR` mở lại nóng camera từ `7,5 s` xuống `4,9 s`; nhường ưu tiên mạng `uu_tien_cong` khi có xe mới; gắn cờ `offline_replay` bảo vệ thứ tự thời gian `is_inside`; dùng bảng `nhip_song` tách biệt tắt nguồn qua đêm (`> 5 phút`) với lỗi treo máy; đẩy `MTTF`, `MTTR`, `Availability (%)` và cảnh báo hậu kiểm lên Web Admin (lọc sạch XSS bằng schema Pydantic). | [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py), [`edge-pi/nhat_ky_loi.py`](../edge-pi/nhat_ky_loi.py), [`frontend/index.html`](../frontend/index.html) |
| **6. Hệ điều hành nhúng Linux, Telemetry SoC & Bảo vệ NAND Flash (Lecture 5)** | Đưa vòng đệm ảnh bằng chứng tạm (`120` tệp) lên `RAMDISK /dev/shm/nhaxe_it` (`tmpfs` trên LPDDR4 RAM) và giữ bộ đệm trạng thái lỗi trên RAM (`0` truy vấn SQLite khi thiết bị khỏe); đọc thụ động nhiệt độ SoC `BCM2711` và xung nhịp `DVFS` từ nhân Linux `sysfs` đẩy lên Web Admin; đóng gói `nhaxe-tram.service` (`CFS Nice=-5`, khóa độc quyền `/tmp/nhaxe_tram.lock`) kèm phần cứng Watchdog `bcm2835_wdt` (`15 s`). | [`edge-pi/luu_tru.py`](../edge-pi/luu_tru.py), [`edge-pi/chiu_loi.py`](../edge-pi/chiu_loi.py), [`edge-pi/deploy/`](../edge-pi/deploy/) |
| **7. Testbench V-Model & Công cụ Thống kê Chương 5 (Lecture 2, 3.1, 4)** | Xây dựng bộ kiểm chứng tự động 8 hợp đồng `V-01..V-08` và mô hình đối sánh `M1 (V1) vs M2 (V2)`; bổ sung khoảng tin cậy **95% Wilson** cho `Service Availability`, giới hạn tốc độ chống dò khóa trên API Cloud và bảng phân rã `% exe time` từng khâu. | [`edge-pi/tools/danh_gia_v2.py`](../edge-pi/tools/danh_gia_v2.py), [`edge-pi/tools/calculate_availability.py`](../edge-pi/tools/calculate_availability.py), [`edge-pi/tools/tong_ket.py`](../edge-pi/tools/tong_ket.py) |

---

## 2. Dàn Ý Trình Bày 5–7 Phút Dành Cho Hồ Thiện Nhân Khi Báo Cáo Trước Giảng Viên

1. **Đặt vấn đề từ góc độ Kiến trúc Hệ thống (45 giây):**
   - Nút biên chỉ là Raspberry Pi 4 (4 nhân ARM Cortex-A72 1.5 GHz, không có NPU rời, thẻ nhớ microSD dễ mòn, không có pin RTC) nối với Cloud Serverless (Vercel + Neon PostgreSQL có độ trễ đánh thức lạnh `~750 ms` và giới hạn `100 CU-giờ/tháng`). Mục tiêu của phần em phụ trách là đạt độ trễ mở cổng `< 400 ms` (vượt xa ngưỡng yêu cầu `S-11 <= 1500 ms`) và khả năng chịu lỗi tự phục hồi mà **không mua thêm bất kỳ phần cứng nào (0 VNĐ)**.
2. **Thiết kế Chuỗi Mô hình AI Biên & Đối chứng GPU vs SoC – Lecture 2 & 2.1 (1 phút 30 giây):**
   - Trình bày lý do huấn luyện trên GPU Tesla T4 (mạnh về thông năng lô lớn `batch=16..32`), nhưng khi suy luận thời gian thực từng xe (`batch=1`) tại cổng thì biên dịch sang `NCNN` chạy trực tiếp trên CPU Cortex-A72 NEON để triệt tiêu độ trễ truyền ảnh lên mạng và giữ quyền tự chủ khi đứt Internet.
   - Nêu 3 điểm tối ưu đặc thù cho bài toán Việt Nam: (1) `CameraNen` chỉ `grab` bỏ khung cũ ở nền và chỉ giải mã JPEG đúng khung cần xử lý; (2) tách biển 2 dòng xoay nghiêng `±40°` bằng phép chiếu ma trận 81 góc + sửa lỗi OCR theo vị trí biển số Việt Nam + độ đo `Levenshtein` đồng nhất `85%` giữa Edge và Cloud; (3) thu gọn đầu vào mô hình ký tự `imgsz=320` giúp cắt giảm thời gian OCR từ `115 ms` xuống `46 ms`, kết hợp `buffalo_sc` 512 chiều ở ngưỡng thực nghiệm `0,35` (`FAR ≈ 0` trên tập thử).
3. **Tăng tốc Đa nhân, Đọc trước Suy đoán & Bộ nhớ đệm Biên – Lecture 3.2 (1 phút 30 giây):**
   - Chỉ rõ sự khác biệt giữa **trần lý thuyết Amdahl đồng nhất** ($S(4) = 3,40\times$ với $f = 94,1\%$) và **trần đồ thị tác vụ 2 nhánh `Task-DAG`** ($S_{\text{DAG}} = 339 / 195 = 1,74\times$ do bị chặn bởi nhánh `FaceID 175 ms`). Để đạt sát trần này trên Pi 4, em phải gắn lại phiên `PickableInferenceSession` khóa cứng `2` luồng cho mỗi mô hình (`2 + 2 = 4` nhân, tắt `allow_spinning`) để hai runtime NCNN và ONNX không giành CPU của nhau.
   - Trình bày cơ chế **Speculation + Tag Verification**: đọc trước biển số khi xe vừa dừng trước cổng (`TTL = 1,8 s`), lúc quẹt thẻ kiểm tra sai khác mức xám trung bình và phân vị `95%` của hộp biển trong `< 0,3 ms` (trúng thì độ trễ Online giảm từ `349 ms` xuống `205 ms`, xe nối đuôi đổi 1 chữ số thì tự hủy để đọc lại chính xác).
4. **Chịu lỗi 7 Bước, Bảo mật Chiều Ra & Hệ điều hành Nhúng – Lecture 1, 4, 5 (1 phút 45 giây):**
   - **An ninh nghiệp vụ:** Bảng quyết định biển số 3 trạng thái ở chiều ra (vẫn cho chủ xe qua bằng `FaceID` khi biển bị che/bùn bẩn theo kịch bản `L1`, nhưng chặn cứng nếu gắn biển số hợp lệ của xe khác `< 55%`).
   - **Chịu lỗi & Đồng bộ `ETag`:** Dư thừa chéo 2 webcam (`TTR = 0` khi rớt 1 cam), giảm `MTTR` khi cả 2 cam sụt áp từ `7,5 s` xuống `4,9 s`; đồng bộ `Edge Cache` bằng `ETag` (`HTTP 304`) làm nguồn chân lý duy nhất khi mất mạng (thẻ khóa/xóa trên Web bị chặn ngay tại cổng); tự nghỉ `IDLE` sau 30 phút vắng xe.
   - **Bảo vệ phần cứng nhúng:** Đưa vòng đệm ảnh lên `RAMDISK /dev/shm` + đệm trạng thái lỗi trên RAM chống mòn khối xóa NAND Flash microSD; đóng gói `systemd` (`Nice=-5`, `flock`) + Watchdog phần cứng `bcm2835_wdt 15 s`.
   - Chiếu nhanh bảng kết quả từ `danh_gia_v2.py`: `Availability` giải tích dưới cùng lịch 6 lỗi tăng từ **`93,61%` (`1,19 nines`) lên `99,49%` (`2,29 nines`)**, thời gian chết giảm **`92,0%`**.

---

## 3. Bộ Câu Hỏi Phản Biện Dễ Gặp Từ Giảng Viên & Gợi Ý Trả Lời Ngắn Gọn

1. **Câu hỏi:** *"Tại sao ở Bảng Amdahl tỷ lệ song song hóa $f = 94,1\%$ trên 4 nhân mà độ trễ AI cục bộ chỉ tăng tốc $1,74\times$ thay vì $3,40\times$?"*
   - **Trả lời:** Công thức Amdahl cổ điển giả định khối lượng công việc song song chia đều vô hạn lên cả 4 nhân. Trong kiến trúc thực tế của trạm, đồ thị tác vụ (`Task-DAG`) chỉ gồm 2 nhánh mô hình độc lập không đối xứng là `ALPR` (`144 ms`) và `FaceID` (`175 ms`) chạy cùng phần tuần tự `20 ms`. Ngay cả khi không nghẽn tài nguyên, thời gian hoàn thành vẫn bị chặn dưới bởi nhánh dài nhất là $20 + \max(144, 175) = 195\text{ ms}$, nên trần vật lý của đồ thị 2 nhánh là $339 / 195 = 1,74\times$. Cấp `2 + 2` luồng giúp từng mô hình chạy song song nội bộ toán tử để chạm đúng trần `195 ms` này mà không gây quá tải chuyển ngữ cảnh (`context switch`).

2. **Câu hỏi:** *"Đọc trước suy đoán (`Speculation`) lỡ xe trước vừa đi qua hoặc xe sau bám sát đuôi thì có mở nhầm bằng biển số xe trước không?"*
   - **Trả lời:** Nhóm đã cài đặt đầy đủ bước **Tag-Verify & Squash** giống suy đoán rẽ nhánh trong vi kiến trúc CPU (Lecture 3.2): (1) Ngưng đọc trước trong suốt lúc cần gạt barrier đang mở và `1,0 s` sau khi đóng; (2) Xóa sạch bộ đệm sau mỗi lượt quẹt; (3) Tại thời điểm quẹt thẻ luôn chụp khung hình trực tiếp mới nhất (`~16 ms`) và so khớp vùng hộp biển `64x32` với khung đọc trước bằng cả trung bình sai khác mức xám (`<= 18`) lẫn phân vị `95%` (`<= 45`). Chỉ cần đổi 1 chữ số trên biển (`~7%` diện tích hộp đổi màu đen-trắng), phân vị `95%` vọt lên `> 120` và hệ thống tự hủy kết quả đoán trước để chạy lại YOLO trên khung mới.

3. **Câu hỏi:** *"Nếu kẻ gian lấy thẻ của mình, đi vào bằng xe của mình nhưng lúc ra lại dắt trộm xe máy của hàng xóm (mặt vẫn là mặt chủ thẻ) thì sao?"*
   - **Trả lời:** Bản V2 áp dụng **bảng quyết định biển số 3 trạng thái** ở chiều ra trên cả Cloud lẫn Edge Offline: nếu biển số bị che khuất hoặc mờ nhẹ thì mới cho phép dùng `FaceID` dự phòng (đáp ứng yêu cầu che biển `L1`); ngược lại, nếu camera đọc rõ một biển số đúng chuẩn định dạng Việt Nam nhưng độ tương đồng `Levenshtein < 55%` so với biển số đăng ký của thẻ đó, hệ thống kết luận đây là phương tiện khác và **từ chối cứng ngay lập tức**, không cho `FaceID` ghi đè.

4. **Câu hỏi:** *"Khi mất mạng chuyển sang chạy Offline, nếu quản trị viên vừa khóa hoặc hủy thẻ trên Web trước đó thì trạm Pi có cho lọt qua do đọc file `cu_dan.json` cũ không?"*
   - **Trả lời:** Không bị lọt. Ngay từ lần đầu kết nối thành công với Server, trạm biên đánh dấu cờ `synced_from_server = True` trong `edge_cache_server.json`. Khi đã có cờ này, `quyet_dinh_cuc_bo` dùng `edge_cache_server.json` làm nguồn chân lý duy nhất: thẻ bị `locked` hoặc đã bị xóa khỏi Server sẽ bị từ chối ngay, tuyệt đối không rơi ngược về `cu_dan.json` tĩnh. Dữ liệu tĩnh chỉ dùng khi trạm mới lắp chưa từng nối mạng lần nào.

5. **Câu hỏi:** *"Raspberry Pi 4 không có pin CMOS/RTC, nếu cúp điện có lại mà mạng chậm đồng bộ giờ NTP thì gửi sự kiện lên Server có làm loạn thứ tự xe trong bãi (`is_inside`) không?"*
   - **Trả lời:** Toàn bộ bộ đếm độ trễ, chống dội thẻ, TTL đọc trước và phát hiện treo camera trên Pi đều dùng đồng hồ đơn điệu `time.monotonic()` nên miễn nhiễm hoàn toàn với nhảy giờ NTP. Với cơ sở dữ liệu Server, các lượt trực tuyến luôn lấy `CLOCK_TIMESTAMP()` của PostgreSQL ngay sau khi giữ khóa làm mốc chuẩn; trường `occurred_at` của Pi chỉ dùng khi gửi bù hàng đợi `offline_replay=True` và bị kẹp trần `<= now_server` (riêng trường hợp hi hữu mất nguồn đồng thời mất mạng làm `fake-hwclock` tụt lùi giờ do Pi 4 không có pin RTC phần cứng theo ràng buộc `0 VNĐ`, quản trị viên có thể đối soát bằng nút `⇄ Vị trí` trên Web Admin có bảo vệ khóa `pg_advisory_xact_lock`).

6. **Câu hỏi:** *"Hệ thống đạt Availability `99,49%` nghĩa là không còn điểm chết nào đúng không?"*
   - **Trả lời:** Theo nguyên tắc *"Be explicit"* trong Lecture 4, con số `99,4889%` (`2,29 nines`) là kết quả của mô hình giải tích dưới lịch tiêm 6 nguồn lỗi phần mềm/camera/mạng chuẩn hóa (nhờ che giấu 3 lỗi `TTR = 0` và tự phục hồi 2 lỗi trong `18,4 s`). Do ràng buộc **0 VNĐ phần cứng**, hệ thống vẫn còn các điểm lỗi đơn phần cứng (`Hardware SPOF`) mắc nối tiếp gồm: 01 bo mạch Pi 4, 01 nguồn điện tổng, 01 đầu đọc SPI RC522 và 01 động cơ Servo SG90; các giới hạn này đã được nhóm phân tích tường minh ở Mục 3.5 của báo cáo kèm giải pháp giảm thiểu bằng nguồn Servo rời, Watchdog `bcm2835_wdt` và nút quẹt thẻ ảo cho bảo vệ.

7. **Câu hỏi nâng cao (Hướng phát triển Chương 6):** *"Nếu kẻ gian giơ ảnh in màu hoặc mở video khuôn mặt chủ thẻ trên điện thoại trước webcam C270, hoặc muốn nâng cấp kiến trúc hiện tại lên chuẩn nghiên cứu mới nhất 2025–2026 thì nhóm đề xuất gì?"*
   - **Trả lời:** Với phần cứng webcam RGB đơn kênh `Logitech C270` (`0 VNĐ` mua thêm), hệ thống hiện dùng khuôn mặt làm **nhánh dự phòng xác thực đa nhân tố** đi kèm thẻ vật lý `RFID UID` và kiểm tra xung đột biển số chiều ra (`< 55%` chặn cứng), kết hợp chấm điểm hữu ích sinh trắc học `FIQA` (`MagFace`/`ISO/IEC 29794-5:2024`) và gom cụm `Spherical k-Center` để giảm từ chối nhầm chủ xe dưới hầm tối. Để chống giả mạo trình chiếu (`PAD` cấp độ `ISO/IEC 30107-3`) mà không làm tăng tỷ lệ từ chối nhầm người thật do lóa đèn hầm, hướng phát triển ở Chương 6 là: (1) bổ sung mô hình nhẹ `MiniFASNetV2SE` kết hợp kiểm tra phản xạ chớp đèn LED/màn hình theo pha (`Active Flash-Challenge`) hoặc camera hồng ngoại `NIR`; (2) thay thẻ UID tĩnh `MIFARE Classic` bằng xác thực thách-đáp `AES-128` trên `MIFARE DESFire EV3` để chống sao chép thẻ gốc; (3) lượng tử hóa `INT8` đối xứng cho nhánh `MobileFaceNet` trên tập lệnh `ARMv8 NEON`.

---

## 4. Lệnh Chạy Minh Chứng Nhanh Khi Bảo Vệ Đồ Án

```bash
# 1. Chạy bộ kiểm chứng tự động 8 hợp đồng V-Model + bảng Amdahl, Speculation & Availability M1 vs M2:
python edge-pi/tools/danh_gia_v2.py

# 2. Chạy tổng kết độ trễ S-11 và bảng phân rã % exe time từng khâu xử lý (Lecture 5):
cd edge-pi && python tools/tong_ket.py --nguong 1500

# 3. Xuất báo cáo Availability thực nghiệm (kèm khoảng tin cậy 95% Wilson cho Service Availability):
cd edge-pi && python tools/calculate_availability.py --phien all --md
```
