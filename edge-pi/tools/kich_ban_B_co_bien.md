# Kịch bản B – CÓ biển số (~35 phút, 100 lượt)

**Mục tiêu:** đo **Availability theo lượt** trên 100 lượt quẹt theo cơ cấu của tài liệu nhóm (70 chuẩn / 20 biển
mờ / 10 mất server), kiểm chứng luồng chính **biển số** và dự phòng **khuôn mặt** (L1), cộng 2 lỗi gây ngừng để có
lượt "không phục vụ được".

Chuẩn bị, cách chạy trạm, lệnh chặn mạng, an toàn: xem `tools/tiem_loi.md`. **Không xoá** `ft_log.db`,
`do_tre.csv` (cộng dồn sau giai đoạn A):

```bash
cd ~/nhaxe_it && bash deploy/chay_tram.sh --server         # trong Terminal trên desktop Pi (VNC)
```

**Biển:** biển thật 86AD07924 (A) và 29AB75341 (B); hoặc biển vẽ tay A4 / ảnh biển trên điện thoại.
Thử trước 3–5 lượt: log phải đọc đúng biển và `[... ALPR_PRIMARY]` thì mới bắt đầu đếm.

**Cách quẹt:** A và B thay phiên. Lượt chuẩn: cầm biển ngang ngực trước camera biển (~1 m), mặt nhìn camera mặt.
Mỗi người quẹt vào rồi quẹt ra = 2 lượt.

## Lịch

| Phút | Đánh mốc (`python tools/ft.py ghi-chu "..."`) | Việc | Lượt | Kỳ vọng | `auth_method` |
|---|---|---|---|---|---|
| 0 | "B – phút 0 – chuẩn" | Bình thường | **20 chuẩn** | CHO VÀO / CHO RA (nền xanh) | `ALPR_PRIMARY` |
| 6 | "B – phút 6 – L1" | **L1** che biển bằng tay, nhìn camera mặt | **20 che biển** | "CHO VÀO/RA (DỰ PHÒNG)" nếu server khớp mặt (xem lưu ý 1) | `FACE_BACKUP` |
| 12 | "B – phút 12 – chuẩn" | Bình thường | **15 chuẩn** | | `ALPR_PRIMARY` |
| 16 | "B – phút 16 – L2" | **L2** chặn 443 → quẹt → bỏ chặn | **10 mất server** (cầm biển) | "OFFLINE", "CHO … (DỰ PHÒNG)"; bỏ chặn → gửi bù đủ 10 | `OFFLINE_CACHE` |
| 20 | "B – phút 20 – chuẩn" | Bình thường | **15 chuẩn** | | `ALPR_PRIMARY` |
| 25 | "B – phút 25 – L5" | **L5** rút cả 2 webcam 30 s | **2** (trong lúc rút) | "TỪ CHỐI – Camera lỗi – liên hệ bảo vệ" | `KHONG` (không phục vụ được) |
| 27 | "B – phút 27 – chuẩn" | Bình thường | **10 chuẩn** | | `ALPR_PRIMARY` |
| 30 | "B – phút 30 – L7" | **L7** `pkill -9 -f tram_gui.py` | **1** ngay sau khi kill → trạm không phản hồi → ghi: `python tools/ft.py luot-hong "quẹt lúc trạm khởi động lại"` | Trạm tự mở lại sau ~15 s | `KHONG` |
| 31–35 | "B – kết thúc" | Bình thường → **Esc** | **7 chuẩn** | | `ALPR_PRIMARY` |

Tổng: 20 + 20 + 15 + 10 + 15 + 2 + 10 + 1 + 7 = **100 lượt**
→ ~**67 chuẩn + 20 che biển + 10 mất server + 3 lượt lúc trạm ngừng**.

Lượt quẹt lúc tiến trình đang khởi động lại (L7) trạm không tự ghi được (đang chết) → dùng lệnh `ft.py luot-hong`
như trong bảng để thêm lượt đó vào `do_tre.csv`; script tính Availability sẽ tự đếm nó là "không phục vụ được".

## Kết quả của giai đoạn B

```bash
python tools/calculate_availability.py --phien 2 --md      # riêng giai đoạn B (xem số phiên bằng --ds)
python tools/calculate_availability.py --phien all --md    # gộp A + B
python tools/tong_ket.py --nguong 1500
```

Cần có: **Service Availability** (mục 4) + bảng theo `auth_method` (tỉ lệ, độ trễ TB/max của từng luồng).
So sánh độ trễ: `ALPR_PRIMARY` vs `FACE_BACKUP` (chậm hơn vì phải lấy vector mặt) vs `OFFLINE_CACHE`
(nhanh nhất vì không gọi mạng).

## Lưu ý riêng giai đoạn B

1. Lượt che biển (L1) đi qua server với ngưỡng mặt **35 %** (cosine 0,35, khớp trạm) → chủ xe nhìn camera mặt thì
   được cho qua (`FACE_BACKUP`). Trạm luôn gửi kèm vector mặt khi biển sai định dạng/bị che/lệch biển đăng ký,
   nếu đoán nhầm thì tự lấy mặt gửi lại 1 lần. Nếu tỉ lệ từ chối đúng người vẫn cao thì ghi vào báo cáo (ánh sáng, góc mặt).
2. Nếu biển giấy/màn hình đọc sai nhiều (log không ra `ALPR_PRIMARY`), dừng lại chỉnh khoảng cách/ánh sáng trước
   khi đếm – lượt đọc sai vẫn được server chuyển sang mặt nên không làm sai Availability, nhưng làm lệch cơ cấu 70/20/10.
