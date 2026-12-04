# edge-pi – Trạm kiểm soát Nhà xe IT (Raspberry Pi 4)

Quẹt thẻ RFID → đọc biển số (luồng chính) / khuôn mặt (dự phòng) → thông báo trên màn hình → servo mở barrier.
**Không dùng LCD**: màn hình của trạm là giao diện `tram_gui.py` trên desktop của Pi, xem qua VNC (như Đồ án 1).

## Cấu trúc

| File | Việc |
|---|---|
| `tram_gui.py` | **Màn hình trạm** (chạy khi demo): camera trực tiếp, ô thông báo, đèn barrier, nút quẹt thẻ ảo, xe trong bãi, nhật ký |
| `tram.py` | Logic trạm (Pi tự quyết định). Chạy riêng thì không có cửa sổ, thông báo in ra terminal |
| `main_edge.py` | Luồng của nhóm: gửi sự kiện lên server Vercel, server quyết định. Bản có giao diện: `tram_gui.py --server`; chạy file này trực tiếp = bản không cửa sổ |
| `config.py` | Chân GPIO, góc servo, camera, thời gian, timeout server, giữ ấm DB. Chỉ sửa ở đây |
| `luu_tru.py` | Đọc/ghi JSON trạng thái: ghi nguyên tử (file tạm + đổi tên), file hỏng thì cất sang `.hong-*` |
| `phan_cung.py` | RC522, servo, bảng thông báo. Linh kiện nào chưa cắm thì tự giả lập |
| `demo.py`, `nhan_dien_bien_so.py`, `khuon_mat.py` | Logic AI (bản demo2 đã test) |
| `demo_gui.py` | Giao diện thử AI (không cần phần cứng) |
| `tools/thu_rfid.py`, `thu_servo.py` | Thử từng linh kiện khi nối dây; `thu_rfid.py` cũng in UID để nhập lên web |
| `tools/khoa_the.py` | Khoá/mở thẻ (S-06) |
| `tools/kiem_tra.sh` | Kiểm tra nhanh trước buổi test: thư viện, models, thẻ, SPI, nguồn, 2 webcam, mạng |
| `tools/tong_ket.py` | Tổng kết sau buổi test: thời gian S-11, kết quả từng chiều, lý do từ chối |
| `chup_mat.py` | Chụp ảnh mặt để đăng ký |
| `requirements_pi.txt` | Thư viện cài thêm trên Pi (`mfrc522`, `requests`) |
| `DOC_TRUOC.md` | Ghi chú bộ file AI ban đầu (Hồ Thiện Nhân) |
| `deploy/nhaxe-tram.desktop` | Tự mở màn hình trạm khi Pi vào desktop |
| `setup.sh` | Cài đặt lần đầu |

Dữ liệu (không đưa lên git – repo PUBLIC): `models/*/` (liên kết tới ~/nhaxe/models, `setup.sh` tạo), `thiet_bi.env` (khoá thiết bị), `cu_dan.json`, `vector_mau/`,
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

Tự mở khi bật Pi: `mkdir -p ~/.config/autostart && cp deploy/nhaxe-tram.desktop ~/.config/autostart/`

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
| TỪ CHỐI | Nhìn vào camera rồi quẹt lại | lúc vào không thấy mặt |
| TỪ CHỐI | Biển số và khuôn mặt không khớp | lúc ra biển và mặt đều không đạt (S-05) |
| TỪ CHỐI | Thẻ bị khoá | S-06 |
| LỖI HỆ THỐNG | Quẹt lại thẻ | lỗi bất ngờ, barrier giữ đóng |

## Chịu lỗi (Fault tolerance – Lecture 4)
Chạy khi demo / đo đạc: `bash deploy/chay_tram.sh --server` (trong desktop Pi qua VNC). Kịch bản tiêm lỗi: `tools/tiem_loi.md`.

| Lỗi | Che giấu (masking) | Tự phục hồi (self-healing) | Nhật ký |
|---|---|---|---|
| Biển số mờ / AI biển lỗi | Server (hoặc cục bộ) dùng khuôn mặt | – | `auth_method=FACE_BACKUP` |
| Mất mạng / server sập | Quyết định cục bộ bằng `cu_dan.json`, xếp `offline_queue.db` | Ping `/api/health` 5 s (chung pool kết nối với luồng gửi sự kiện → socket HTTPS luôn ấm), có mạng → gửi bù (cùng `event_id`); lượt server trả lỗi cố định bị đưa ra khỏi hàng đợi | `MASKED_FAULT/FIXED mang` |
| Neon ngủ sau 5 phút vắng xe | – | `/api/ping-db` mỗi 60 s khi còn hoạt động (`GIU_AM_DB_*` trong `config.py`) | – |
| 1 camera hỏng / rút | Dùng khung của camera còn lại | Không có khung > 2 s → đóng, mở lại mỗi 2 s | `MASKED_FAULT/FIXED camera_bien\|camera_mat` |
| Cả 2 camera hỏng | Từ chối an toàn, barrier đóng | Như trên | `FAILURE/FIXED camera` |
| RC522 hỏng / rút dây | Bảo vệ dùng nút quẹt thẻ ảo | Đọc VersionReg 2 s/lần, `MFRC522_Init` lại | `FAILURE/FIXED rfid` |
| Tiến trình chết | Barrier giữ trạng thái | `chay_tram.sh` chạy lại sau 2 s (giãn tới 60 s nếu chết liên tục) | `FAILURE/FIXED tien_trinh` |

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
