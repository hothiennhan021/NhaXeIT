# Kịch bản A – KHÔNG có biển số (~45 phút)

**Mục tiêu:** kiểm chứng các cơ chế che giấu lỗi và tự phục hồi không phụ thuộc biển số (L2–L8), đo **MTTR
từng loại lỗi** và **Availability theo thời gian**.

Chuẩn bị, cách chạy trạm, lệnh chặn mạng, an toàn: xem `tools/tiem_loi.md`. Đây là **buổi đầu tiên** →
xoá dữ liệu cũ trước khi chạy trạm:

```bash
cd ~/nhaxe_it && rm -f ft_log.db offline_queue.db do_tre.csv trong_bai_server.json \
 && bash deploy/chay_tram.sh --server            # trong Terminal trên desktop Pi (VNC)
```

**Cách quẹt trong kịch bản A:** A quẹt thẻ 002, **không cầm biển**, nhìn thẳng camera mặt cách ~0,5–1 m.

## Lịch

| Phút | Đánh mốc (`python tools/ft.py ghi-chu "..."`) | Việc | Lượt | Kỳ vọng trên màn hình | Kỳ vọng nhật ký |
|---|---|---|---|---|---|
| 0 | "A – phút 0 – bình thường" | Chạy bình thường | 4 | Trạng thái **SERVER: ONLINE**; kết quả do server quyết (xem lưu ý 1) | – |
| 4 | "A – phút 4 – L2" | **L2** chặn 443, giữ 2 phút, rồi bỏ chặn | 4 + 1 thẻ X | ≤ 10 s chuyển **OFFLINE**; chủ thẻ: "CHO VÀO/RA (DỰ PHÒNG)"; thẻ X: "TỪ CHỐI (OFFLINE)"; bỏ chặn → ONLINE, hết "lượt chờ gửi" | `MASKED_FAULT mang` → `FIXED mang` → `INFO Đã gửi bù 5/5` (có thể kèm "lệch kết quả") |
| 10 | "A – phút 10 – L3" | **L3** rút webcam cổng 1.2, 1 phút, cắm lại | 2 | Khung BIEN SO "MAT TIN HIEU"; vẫn xử lý được (dùng camera mặt); cắm lại khung về bình thường | `MASKED_FAULT camera_bien` → `FIXED camera_bien` |
| 15 | "A – phút 15 – L5" | **L5** rút cả 2 webcam 30 s, cắm lại | 1 (trong lúc rút) | "TỪ CHỐI – Camera lỗi – liên hệ bảo vệ", barrier **đóng**; cắm lại 2 khung trở lại | `FAILURE camera` → `FIXED camera` |
| 21 | "A – phút 21 – L4" | **L4** rút webcam cổng 1.1, 1 phút, cắm lại | 2 | Khung KHUON MAT "MAT TIN HIEU"; vẫn xử lý (khung biển dùng cho mặt) | `MASKED_FAULT camera_mat` → `FIXED camera_mat` |
| 27 | "A – phút 27 – L7" | **L7** `pkill -9 -f tram_gui.py` | 1 (trong lúc khởi động lại) | Cửa sổ tắt → ~2 s sau mở lại, nạp mô hình ~10–15 s → MỜI QUẸT THẺ | `FAILURE tien_trinh` → `FIXED tien_trinh` |
| 33 | "A – phút 33 – L6" | **L6** rút dây SDA (chân 24) 30 s, cắm lại | – (thử quẹt thẻ thật: không phản hồi) | Ô trạng thái đỏ "Đầu đọc thẻ hỏng – dùng nút quẹt thẻ ảo"; nút ảo vẫn dùng được; cắm lại tự hết đỏ | `FAILURE rfid` → `FIXED rfid` |
| 39 | "A – phút 39 – L8" | **L8** rút adapter servo, quẹt 1 lượt, cắm lại | 1 | Màn hình vẫn có kết quả, servo không quay, Pi **không** reset | (ghi tay: Pi có reset không, `vcgencmd get_throttled`) |
| 40–45 | "A – kết thúc" | Bình thường → **Esc** | 4 | – | `Kết thúc phiên #1` |

Mỗi lần tiêm: đợi `FIXED` + 2 lượt bình thường thành công rồi mới sang dòng tiếp.

## Kết quả của giai đoạn A

```bash
python tools/calculate_availability.py --phien 1 --md
```

Cần có trong file kết quả:
- 3 lần **FAILURE** (camera, tien_trinh, rfid) → **MTTR từng loại** ở bảng "Từng thành phần".
- 4 lần **MASKED_FAULT** (mang, camera_bien, camera_mat + có thể ai_bien_so) → TTR = 0, có "thời gian chạy suy giảm".
- Availability theo thời gian + mục "Điều kiện đo".

## Lưu ý riêng giai đoạn A

1. Không có biển → server so **khuôn mặt** với ngưỡng **35 %** (cosine 0,35 – cặp đúng người thực đo 0,53–0,77)
   → chủ xe nhìn vào camera mặt thì được cho qua (`FACE_BACKUP`). Lượt bị từ chối vì không thấy mặt vẫn tính
   "phục vụ được" (server đã quyết định). **Không** dùng kết quả cho/không cho của giai đoạn A để đánh giá độ chính xác.
2. Khi mất mạng (L2), luồng cục bộ ở bản V2 ưu tiên dùng `edge_cache_server.json` đã đồng bộ từ Neon (cùng ngưỡng mặt `35%`), hoặc rơi về `vector_mau/` trên Pi nếu chưa từng nối mạng. Nếu quản trị viên thay đổi trạng thái thẻ trên Web trong lúc đang chặn cổng 443, khi bỏ chặn và gửi bù sẽ xuất hiện `INFO dong_bo … lệch kết quả` đồng thời hiện cảnh báo hậu kiểm trên Dashboard Web Admin.
3. Số lượt ít (~20) → **không** tính Availability theo lượt ở giai đoạn này (để giai đoạn B).
