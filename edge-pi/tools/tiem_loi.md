# Thực nghiệm tiêm lỗi (Fault Injection) – hướng dẫn chung

Thực nghiệm chia **2 giai đoạn, 2 kịch bản riêng**, làm ở 2 buổi khác nhau, cuối cùng tính gộp:

| Giai đoạn | Kịch bản | Cần biển? | Đo được gì | Thời lượng |
|---|---|---|---|---|
| **A** | `tools/kich_ban_A_khong_bien.md` | Không | Cơ chế chịu lỗi L2–L8: **MTTR từng loại lỗi**, Availability theo thời gian | ~45 phút |
| **B** | `tools/kich_ban_B_co_bien.md` | Có | Luồng chính biển số + dự phòng khuôn mặt (L1), **100 lượt** 70/20/10: Availability theo lượt | ~35 phút |

Phần dưới đây dùng chung cho cả 2 kịch bản.

## 1. Quy tắc thực nghiệm (ghi vào báo cáo – lựa chọn thiết kế của nhóm)

1. **Mỗi lần chỉ tiêm 1 lỗi.** Chỉ tiêm lỗi tiếp khi nhật ký đã có `FIXED` **và** có ≥ 2 lượt quẹt bình thường
   thành công sau đó (trạm ổn định thật sau tự phục hồi).
2. Các lần tiêm cách nhau **~5–6 phút** → có khoảng chạy tốt (TTF) rõ ràng giữa các lần lỗi.
3. Trước mỗi lần tiêm đánh mốc: `python tools/ft.py ghi-chu "A – phút 15 – L5"`.
4. Khi tiêm lỗi, Availability theo thời gian **phụ thuộc lịch tiêm** (MTTF ≈ khoảng cách các lần tiêm) → báo cáo
   ghi kèm điều kiện đo (script in sẵn mục "Điều kiện đo"). **MTTR** mới là năng lực tự phục hồi thật.

## 2. Chuẩn bị trước MỖI buổi

```bash
cd ~/nhaxe_it && source ~/nhaxe_env/bin/activate
bash tools/kiem_tra.sh                  # phải "Tất cả ĐẠT" (2 camera, SPI, nguồn, mạng)
python tools/thu_rfid.py --xem          # 2 thẻ đã gán
which nft iptables                      # có ít nhất 1 lệnh để chặn mạng (L2)
```

`thiet_bi.env` có `DEVICE_API_KEY`; `the_rfid.json` + `cu_dan.json` khớp dữ liệu trên web (dùng khi mất mạng).

## 3. Chạy trạm (mỗi buổi = 1 phiên)

Chạy **trong Terminal trên desktop Pi (qua VNC)**, không chạy trong SSH (SSH rớt kéo trạm chết theo):

```bash
cd ~/nhaxe_it && bash deploy/chay_tram.sh --server
```

- **Chỉ buổi đầu tiên** (giai đoạn A) xoá dữ liệu cũ trước khi chạy:
  `rm -f ft_log.db offline_queue.db do_tre.csv trong_bai_server.json`
- Buổi sau (giai đoạn B) **không xoá** – để cộng dồn.
- SSH 1: `watch -n 2 python tools/ft.py xem --n 15` (xem nhật ký) · SSH 2: gõ lệnh tiêm lỗi.
- Kết thúc buổi: bấm **Esc** (đóng phiên). Tắt kiểu khác thì trước buổi sau chạy
  `python tools/ft.py dong-phien "đóng bù"`.
- Khoảng thời gian **giữa** 2 buổi (trạm tắt có chủ đích) không tính vào Availability.

## 4. Các lỗi tiêm

| ID | Lỗi | Cách tiêm | Loại |
|---|---|---|---|
| L1 | Biển mờ / AI biển trượt | Lấy tay che biển, nhìn camera mặt | Che giấu được |
| L2 | Mất server | Chặn cổng 443 (lệnh bên dưới), sau đó bỏ chặn | Che giấu được |
| L3 | Rút camera biển | Rút USB webcam cổng **1.2**, cắm lại | Che giấu được |
| L4 | Rút camera mặt | Rút USB webcam cổng **1.1**, cắm lại | Che giấu được |
| L5 | Rút cả 2 camera | Rút 2 webcam ~30 s, cắm lại | **Gây ngừng** |
| L6 | RC522 mất tín hiệu | Rút dây **SDA (chân 24)** ~30 s, cắm lại | **Gây ngừng** |
| L7 | Tiến trình chết | `pkill -9 -f tram_gui.py` | **Gây ngừng** |
| L8 | Mất nguồn servo | Rút adapter servo, quẹt 1 lượt, cắm lại | Quan sát (ghi tay) |

### Lệnh chặn / bỏ chặn server (L2) – KHÔNG tắt wifi (sẽ mất SSH + VNC)

```bash
# nftables
sudo nft add table inet ft && sudo nft add chain inet ft out '{ type filter hook output priority 0; }' \
  && sudo nft add rule inet ft out tcp dport 443 drop          # CHẶN
sudo nft delete table inet ft                                  # BỎ CHẶN
# hoặc iptables
sudo iptables -I OUTPUT -p tcp --dport 443 -j DROP             # CHẶN
sudo iptables -D OUTPUT -p tcp --dport 443 -j DROP             # BỎ CHẶN
```

### An toàn

- **L6:** chỉ rút/cắm **dây SDA (chân 24)** khi Pi đang chạy. **Không** đụng dây 3.3V (chân 17) khi có điện.
- **L7 – giả định:** servo mất xung điều khiển sẽ đứng yên ở vị trí hiện tại; barrier chỉ mở 5 s/lượt nên khả năng
  crash đúng lúc đang mở thấp – ghi rõ giả định này trong báo cáo.
- Chụp màn hình VNC các trạng thái: OFFLINE, camera hỏng, CHO VÀO (DỰ PHÒNG), RFID hỏng.

## 5. Tính kết quả

```bash
python tools/calculate_availability.py --ds                 # danh sách phiên (A = #1, B = #2 ...)
python tools/calculate_availability.py --phien 1 --md       # riêng giai đoạn A
python tools/calculate_availability.py --phien 2 --md       # riêng giai đoạn B
python tools/calculate_availability.py --phien all --md     # gộp cả 2 giai đoạn
python tools/tong_ket.py --nguong 1500                      # độ trễ S-11
```

Lấy về laptop (PowerShell):

```powershell
scp "piregface@CrZuy7007.local:~/nhaxe_it/{ft_log.db,do_tre.csv,bao_cao_availability_phien*.md}" .
```

## 6. Ghi trong báo cáo (be explicit)

- Thời lượng từng phiên, số lỗi/giờ, khoảng cách các lần tiêm (mục "Điều kiện đo" của script).
- Nhấn mạnh **MTTR từng loại lỗi** (camera, tiến trình, RFID) – lấy từ giai đoạn A.
- Availability theo thời gian và theo lượt **đặt cạnh nhau** – theo lượt lấy từ giai đoạn B.
- Mô hình nối tiếp: 1 thành phần FAILURE = cả trạm ngừng; MASKED_FAULT có TTR = 0.
- Thời điểm lỗi camera lấy theo khung hình cuối cùng (trễ phát hiện ≤ 2 s); mất mạng phát hiện ≤ ~9 s
  (ping 5 s + timeout 4 s) hoặc ngay khi 1 lượt gọi server thất bại (≤ 5 s: kết nối 2 s + đọc 3 s).
- Lượt mất mạng: server và cục bộ cùng ngưỡng mặt 0,35 (server `FACE_THRESHOLD = 35`), nhưng dữ liệu khác nhau
  (vector mẫu trên web ↔ `vector_mau/` trên Pi) → các lượt `INFO dong_bo … lệch kết quả` là dữ liệu cho bước 7
  (hậu kiểm) của bài giảng. Lượt server trả lỗi cố định khi gửi bù được ghi `INFO dong_bo … bỏ khỏi hàng đợi`.
