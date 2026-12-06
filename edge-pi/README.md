# edge-pi – Trạm kiểm soát Nhà xe IT (Raspberry Pi 4)

Quẹt thẻ RFID → đọc biển số (luồng chính) / khuôn mặt (dự phòng) → thông báo trên màn hình → servo mở barrier.
**Không dùng LCD**: màn hình của trạm là giao diện `tram_gui.py` trên desktop của Pi, xem qua VNC (như Đồ án 1).

## Cấu trúc

| File | Việc |
|---|---|
| `tram_gui.py` | **Màn hình trạm** (chạy khi demo): camera trực tiếp, ô thông báo, đèn barrier, thanh phân rã `% exe time`, nút quẹt thẻ ảo, xe trong bãi, nhật ký |
| `tram.py` | Logic trạm (Pi tự quyết hoặc `--server`), tích hợp bộ đọc trước suy đoán biển số (`BoDocTruocBienSo`), bộ đệm `RAMDISK /dev/shm` và nạp bộ nhớ đệm `edge_cache_server.json` |
| `main_edge.py` | Luồng gửi sự kiện lên server Vercel (so khớp **Levenshtein** đồng nhất với server, hỗ trợ chạy song song 2+2 luồng AI trên 4 nhân Cortex-A72) |
| `config.py` | Chân GPIO, góc servo, camera, timeout server, giữ ấm DB và các tham số tối ưu V2 (`CAMERA_MO_LAI_DOI_GIAY`, `SONG_SONG_AI`, `DOC_TRUOC_BIEN_SO`, `DUNG_RAMDISK`, `DONG_BO_CACHE_GIAY`) |
| `luu_tru.py` | Đọc/ghi JSON nguyên tử (file tạm + `fsync` + đổi tên), cất file hỏng sang `.hong-*` và quản lý vòng đệm ảnh tạm trên `RAMDISK` (`/dev/shm/nhaxe_it`) |
| `phan_cung.py` | RC522, servo, bảng thông báo. Linh kiện nào chưa cắm thì tự giả lập |
| `demo.py`, `nhan_dien_bien_so.py`, `khuon_mat.py` | Logic AI nhận diện biển số (tự đọc `imgsz` từ `metadata.yaml`) và khuôn mặt 512 chiều (chạy song song đa luồng an toàn) |
| `demo_gui.py` | Giao diện thử AI (không cần phần cứng) |
| `tools/thu_rfid.py`, `thu_servo.py` | Thử từng linh kiện khi nối dây; `thu_rfid.py` cũng in UID để nhập lên web |
| `tools/khoa_the.py` | Khoá/mở thẻ cục bộ (S-06); trên Web Admin dùng nút `🔒 Khóa / 🔓 Mở` tự đồng bộ xuống Pi |
| `tools/kiem_tra.sh` | Kiểm tra nhanh trước buổi test: thư viện, models, thẻ, SPI, nguồn, 2 webcam, mạng |
| `tools/tong_ket.py` | Tổng kết sau buổi test: thời gian S-11, bảng phân rã `% exe time` từng khâu (Lecture 5), tỷ lệ trúng đọc trước, lý do từ chối |
| `tools/danh_gia_v2.py` | Testbench tự động kiểm chứng hợp đồng V-Model, Định luật Amdahl, công thức Caching và đối sánh chịu lỗi `M1 (V1) vs M2 (V2)` |
| `tools/benchmark_gpu_soc.py` | Xuất gói NCNN gọn (`imgsz=320/416`) và đo đối chứng tốc độ/thông năng giữa GPU Tesla T4 (Colab), CPU và Pi 4 NEON |
| `chup_mat.py` | Chụp ảnh mặt để đăng ký |
| `requirements_pi.txt` | Thư viện cài thêm trên Pi (`mfrc522`, `requests`) |
| `DOC_TRUOC.md` | Ghi chú bộ file AI ban đầu (Hồ Thiện Nhân) |
| `deploy/nhaxe-tram.desktop` | Tự mở màn hình trạm khi Pi vào desktop |
| `deploy/nhaxe-tram.service`, `deploy/cai_systemd_watchdog.sh` | Dịch vụ `systemd` chuẩn Linux (`Nice=-5`, tự phục hồi tiến trình) kèm kích hoạt phần cứng Watchdog `bcm2835_wdt` |
| `setup.sh` | Cài đặt lần đầu |

Dữ liệu (không đưa lên git – repo PUBLIC): `models/*/` (liên kết tới ~/nhaxe/models, `setup.sh` tạo), `thiet_bi.env` (khoá thiết bị), `edge_cache_server.json` (bộ nhớ đệm cư dân/vector đồng bộ tự động từ Neon), `cu_dan.json`, `vector_mau/`,
`mat/`, `bai_xe.json`, `the_rfid.json` (UID → mã cư dân), `nhat_ky.csv`, `do_tre.csv` (S-11).

## Nối dây (chi tiết: sơ đồ nối dây của nhóm)
| Linh kiện | Chân vật lý |
|---|---|
| Quạt (có sẵn) | 4 (5V), 6 (GND) |
| RC522 | 3.3V→**17**, MOSI→19, GND→20, MISO→21, RST→22, SCK→23, SDA→24, IRQ để trống |
| Servo | tín hiệu→12 (GPIO18), GND nguồn servo→14, dây đỏ→+5V **nguồn riêng** |

## Cài lần đầu
```bash
cd ~/nhaxe_it && bash setup.sh
```

## Chạy
```bash
source ~/nhaxe_env/bin/activate && cd ~/nhaxe_it
DISPLAY=:0 python tram_gui.py --gia-lap         # chưa có phần cứng: bấm nút quẹt thẻ ảo
DISPLAY=:0 python tram_gui.py                   # có RC522 + servo
DISPLAY=:0 python tram_gui.py --toan-man-hinh   # khi demo, Esc để thoát
echo 'DEVICE_API_KEY=<key backend>' > thiet_bi.env && chmod 600 thiet_bi.env   # 1 lần, không lên git
DISPLAY=:0 python tram_gui.py --server          # SERVER quyết định
python tram.py --gia-lap                        # không cửa sổ: gõ mã thẻ + Enter, q = thoát
```

### Camera
Mặc định **2 webcam** (`config.py`): `CAM_BIEN = 0` đọc biển số, `CAM_MAT = 2` lấy khuôn mặt
(mỗi C270 chiếm 2 số /dev/video, dùng số chẵn). Giao diện hiện 2 khung **BIEN SO | KHUON MAT**.
Camera mặt chưa cắm / không mở được → trạm tự dùng chung 1 webcam và ghi rõ trong log.
Ép 1 webcam: `--cam-mat none`. Đổi số: `--cam 0 --cam-mat 4` (xem bằng `v4l2-ctl --list-devices`).

Tự mở khi bật Pi (chọn 1 trong 2 cách):
- Dịch vụ `systemd` + phần cứng Watchdog `bcm2835_wdt` (khuyên dùng cho bản V2): `sudo bash deploy/cai_systemd_watchdog.sh`
- Autostart trên màn hình desktop: `mkdir -p ~/.config/autostart && cp deploy/nhaxe-tram.desktop ~/.config/autostart/`

## Nối dây: từng linh kiện một, TẮT Pi trước khi cắm
1. RC522 (3.3V!) → `python tools/thu_rfid.py`, rồi `--gan 002`, `--gan 001` để gán thẻ
2. Servo (nguồn 5V riêng, GND chung) → `python tools/thu_servo.py`, `--chinh` để tìm góc
3. Cả trạm → `DISPLAY=:0 python tram_gui.py`

## Thông báo trên màn hình
| Dòng 1 | Dòng 2 | Nghĩa |
|---|---|---|
| CHO VÀO / CHO RA (nền xanh) | tên cư dân | Mở barrier, tự đóng sau `BARRIER_MO_GIAY` |
| TỪ CHỐI (nền đỏ) | Thẻ không hợp lệ | thẻ chưa đăng ký (S-03) |
| TỪ CHỐI | Thẻ đang có xe trong bãi | quẹt vào 2 lần (S-04) |
| TỪ CHỐI | Thẻ chưa có lượt vào | quẹt ra khi chưa vào |
| TỪ CHỐI | Biển xe ra khác xe đăng ký | xe ra mang biển VN hợp lệ khác hẳn xe đăng ký (`< 55%`) |
| TỪ CHỐI | Khuôn mặt không khớp chủ thẻ | lúc vào lệch biển nhưng mặt không khớp chủ thẻ |
| TỪ CHỐI | Nhìn vào camera rồi quẹt lại | lúc vào không thấy mặt |
| TỪ CHỐI | Biển số và khuôn mặt không khớp | lúc ra biển và mặt đều không đạt (S-05) |
| TỪ CHỐI | Thẻ bị khoá | S-06 |
| LỖI HỆ THỐNG | Quẹt lại thẻ | lỗi bất ngờ, barrier giữ đóng |

## Chịu lỗi (Fault tolerance – Lecture 4)
Chạy khi demo / đo đạc: `bash deploy/chay_tram.sh --server` (trong desktop Pi qua VNC). Kịch bản tiêm lỗi: `tools/tiem_loi.md`.

| Lỗi | Che giấu (masking) | Tự phục hồi (self-healing) | Nhật ký |
|---|---|---|---|
| Biển số mờ / AI biển lỗi | Server (hoặc cục bộ) dùng khuôn mặt | – | `auth_method=FACE_BACKUP` |
| Mất mạng / server sập | Quyết định cục bộ dùng `edge_cache_server.json` làm nguồn chân lý (đồng bộ tự động bằng `ETag` từ Neon; chỉ rơi về `cu_dan.json` nếu trạm chưa từng nối mạng), xếp `offline_queue.db` | Ping `/api/health` 5 s, đồng bộ cache + đẩy Telemetry lên Web Admin mỗi 60 s (tự chuyển `IDLE` sau 30 phút vắng xe để tiết kiệm giờ Neon); có mạng → gửi bù (nhường ưu tiên khi có xe mới quẹt thẻ) | `MASKED_FAULT/FIXED mang` |
| Neon ngủ sau 5 phút vắng xe | – | `/api/ping-db` mỗi 60 s khi còn hoạt động (`GIU_AM_DB_*` trong `config.py`) | – |
| 1 camera hỏng / rút | Dùng khung của camera còn lại | Không có khung > 2 s → đóng, mở lại nóng mỗi 2 s (chờ phơi sáng ngắn `0,4 s`, giảm `MTTR` camera từ `7,5 s` xuống `4,9 s`) | `MASKED_FAULT/FIXED camera_bien\|camera_mat` |
| Cả 2 camera hỏng | Từ chối an toàn, barrier đóng | Như trên | `FAILURE/FIXED camera` |
| RC522 hỏng / rút dây | Bảo vệ dùng nút quẹt thẻ ảo | Đọc VersionReg 2 s/lần, `MFRC522_Init` lại | `FAILURE/FIXED rfid` |
| Tiến trình chết / nhân treo | Barrier giữ trạng thái đóng | `systemd` (`nhaxe-tram.service`) hoặc `chay_tram.sh` khởi động lại sau 2 s; phần cứng Watchdog `bcm2835_wdt` tự reset nếu treo nhân | `FAILURE/FIXED tien_trinh` |

| File | Việc |
|---|---|
| `nhat_ky_loi.py` | Ghi `MASKED_FAULT` / `FAILURE` / `FIXED` + phiên đo vào SQLite `ft_log.db` |
| `chiu_loi.py` | Camera tự phục hồi, giám sát thiết bị, kết nối server + hàng đợi offline |
| `deploy/chay_tram.sh` | Tự khởi động lại trạm khi chết |
| `tools/calculate_availability.py` | ΣTTR, MTTR, MTTF, MTBF, Availability theo thời gian + theo lượt, từng thành phần |
| `tools/ft.py` | Xem / ghi nhật ký lỗi bằng tay |
| `tools/tiem_loi.md` | Hướng dẫn chung thực nghiệm tiêm lỗi |
| `tools/kich_ban_A_khong_bien.md` | Kịch bản A – không có biển: L2–L8, MTTR, Availability theo thời gian |
| `tools/kich_ban_B_co_bien.md` | Kịch bản B – có biển: L1 + 100 lượt, Availability theo lượt |

## Lịch sử
- 05/12/2026 – nâng cấp lên `Release V2` (0 VNĐ phần cứng thêm): đồng nhất công thức **Levenshtein** giữa `backend/app.py`, `main_edge.py` và `nhan_dien_bien_so.py`; tự động đồng bộ bộ nhớ đệm cư dân/thẻ khóa/vector 512 chiều từ Neon về `edge_cache_server.json` qua `ETag` (`HTTP 304`); đọc trước suy đoán biển số (`BoDocTruocBienSo`) khi xe tiến vào vùng nhìn; chạy song song 2+2 luồng AI trên 4 nhân Cortex-A72; tự động nhận `imgsz` (`320/416/640`) từ `metadata.yaml` của gói NCNN ký tự; lưu vòng đệm ảnh tạm trên `RAMDISK` (`/dev/shm` `tmpfs`) chống mòn thẻ nhớ microSD; nhường ưu tiên đường truyền `uu_tien_cong` khi xả hàng đợi Offline; giảm chờ mở lại nóng camera từ `3,0 s` xuống `0,4 s`; hiển thị `% exe time` trên `tram_gui.py` và `tong_ket.py`; đẩy Telemetry `MTTF/MTTR/Availability` cùng cảnh báo hậu kiểm lên Web Admin; đóng gói `systemd` + Watchdog `bcm2835_wdt` và bổ sung Testbench tự động `tools/danh_gia_v2.py` + `tools/benchmark_gpu_soc.py`.
- 04/12/2026 – tối ưu tốc độ + sửa lỗi chịu lỗi: ping chung pool HTTPS với luồng gửi sự kiện + gửi lại ngay khi socket
  cũ bị đóng; giữ ấm Neon (`/api/ping-db`, lượt đầu sau lúc vắng xe nhanh hơn ~0,75 s); timeout kết nối 2 s / đọc 3 s;
  chỉ bỏ qua vector mặt khi biển đúng định dạng và khớp biển đăng ký (đoán sai → lấy mặt gửi lại); ghi JSON nguyên tử;
  sổ sách (hàng đợi, CSV, ảnh) làm sau khi mở barrier; hàng đợi offline không bị kẹt vì 1 lượt lỗi; barrier không bị
  hẹn giờ đóng cũ đè; chống quẹt lặp; camera tự mở lại không rò thiết bị; giao diện không đứng khi lỗi; SIGTERM đóng trạm đúng cách.
- 02/12/2026 – chịu lỗi: server là luồng chính, trạm tự quyết làm dự phòng khi mất mạng; camera/RFID/tiến trình
  tự phục hồi; nhật ký lỗi + tính Availability. Sửa lỗi: camera rút làm luồng xử lý GUI chết im lặng (SystemExit).
- 26/11/2026 – gộp `edge_gateway` của nhóm: giữ luồng gửi server thành `main_edge.py` (bỏ Combros, dùng driver
  `phan_cung.py`, khoá thiết bị qua biến môi trường `DEVICE_API_KEY`, gửi lại 3 lần cùng `event_id`);
  bỏ `drivers/` cũ (RST RC522 nhầm GPIO15, servo lấy 5V của Pi), bỏ `ai_models/` (trùng),
  `scan_card_tool.py` → `tools/thu_rfid.py` (UID 4 byte = 8 ký tự hex in hoa, định dạng chung với web).
- 26/11/2026 – `tram_gui.py --server`: giao diện cho luồng server (main_edge.py), gửi UID thô, tự đoán chiều theo `trong_bai_server.json`.
- 26/11/2026 – hỗ trợ 2 webcam (biển số + khuôn mặt) cho `tram.py`, `tram_gui.py`, `main_edge.py`; tự lùi về 1 webcam.
- 26/11/2026 – bỏ LCD: thông báo chuyển lên `tram_gui.py`, xem qua VNC. Chân 2, 3, 5, 9 để trống.
