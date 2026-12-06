#!/usr/bin/env bash
# Kiểm tra nhanh trước mỗi buổi test/demo:   bash tools/kiem_tra.sh
# In ĐẠT / LỖI cho từng mục, không thay đổi gì trên máy.
cd "$(dirname "$0")/.." || exit 1
PY=~/nhaxe_env/bin/python
dat() { printf "  \e[32mĐẠT\e[0m  %s\n" "$1"; }
loi() { printf "  \e[31mLỖI\e[0m  %s\n" "$1"; LOI=$((LOI+1)); }
LOI=0

echo "== Môi trường"
[ -x "$PY" ] && dat "nhaxe_env" || loi "không thấy ~/nhaxe_env"
$PY -c "import mfrc522, requests, gpiozero, spidev, cv2, tkinter" 2>/dev/null && dat "thư viện Python" || loi "thiếu thư viện: bash setup.sh"
[ -d models/bien_so_yolo26n_ncnn_model ] && [ -d models/ky_tu_yolov10n_ncnn_model ] && dat "models/" || loi "thiếu models/ (bash setup.sh)"
if [ -f cu_dan.json ]; then
  OUT_CD=$($PY -c "import json,sys;f=open('cu_dan.json',encoding='utf-8');d=json.load(f);f.close();ok=isinstance(d,dict) and all(isinstance(k,str) and isinstance(v,dict) and isinstance(v.get('ten'),str) for k,v in d.items());print(', '.join(f'{k} {v[\"ten\"]}'+(' [KHOÁ]' if v.get('khoa') else '') for k,v in d.items())) if ok else sys.exit(1)" 2>/dev/null) \
    && dat "cu_dan.json: $OUT_CD" || loi "cu_dan.json bị hỏng hoặc sai cấu trúc JSON"
else
  loi "thiếu cu_dan.json"
fi
if [ -f the_rfid.json ]; then
  OUT_RF=$($PY -c "import json,sys;f=open('the_rfid.json',encoding='utf-8');d=json.load(f);f.close();ok=isinstance(d,dict) and all(isinstance(u,str) and isinstance(m,str) for u,m in d.items());print(', '.join(f'{u}→{m}' for u,m in d.items())) if ok else sys.exit(1)" 2>/dev/null) \
    && dat "the_rfid.json: $OUT_RF" || loi "the_rfid.json bị hỏng hoặc sai cấu trúc JSON"
else
  printf "  \e[33mCHƯA\e[0m chưa gán thẻ – bình thường nếu chưa làm bước H4 (python tools/thu_rfid.py --gan 002)\n"
fi

echo "== Phần cứng"
[ -e /dev/spidev0.0 ] && dat "SPI bật (/dev/spidev0.0)" || loi "SPI chưa bật: sudo raspi-config nonint do_spi 0 && sudo reboot"
RAW_T=$(vcgencmd get_throttled 2>/dev/null)
RC_T=$?
T=$(printf '%s' "$RAW_T" | cut -d= -f2 | tr -d '[:space:]')
if [ $RC_T -ne 0 ] || ! [[ "$T" =~ ^0x[0-9a-fA-F]+$ ]]; then
  loi "không đọc được trạng thái nguồn qua vcgencmd (kết quả='${RAW_T:-trống}')"
elif [ "$T" = "0x0" ]; then
  dat "nguồn ổn (throttled=0x0)"
elif [ $(( T & 0xF )) -ne 0 ]; then
  loi "throttled=$T → ĐANG sụt áp / hạ xung trực tiếp (kiểm tra nguồn 5V ≥ 3A)"
else
  dat "nguồn hiện tại ổn (throttled=$T – chỉ ghi nhận sụt áp thoáng qua lúc khởi động)"
fi
echo "       nhiệt độ: $(vcgencmd measure_temp 2>/dev/null | cut -d= -f2)"
CAMS=$($PY - <<'PY'
import cv2, config as cf
for ten, c in (("biển", cf.CAM_BIEN), ("mặt", cf.CAM_MAT)):
    if c is None:
        print(f"{ten}|-"); continue
    cap = cv2.VideoCapture(c, cv2.CAP_V4L2); ok = cap.isOpened() and cap.read()[0]; cap.release()
    print(f"{ten}|{c if isinstance(c, str) else f'/dev/video{c}'}|{'ok' if ok else 'loi'}")
PY
)
for d in $CAMS; do
  IFS="|" read ten so kq <<< "$d"
  if [ "$so" = "-" ]; then echo "       camera $ten: dùng chung"; continue; fi
  [ "$kq" = ok ] && dat "camera $ten ($so)" || loi "camera $ten ($so) không mở được – đang có chương trình khác giữ camera? v4l2-ctl --list-devices"
done

echo "== Mạng (chỉ cần cho main_edge.py / --server)"
MA_HTTP=$(curl -s -o /dev/null -m 5 -w "%{http_code}" https://nha-xe-it.vercel.app/api/health 2>/dev/null || echo "000")
[ "$MA_HTTP" = "200" ] && dat "ra được Internet / Vercel (/api/health HTTP 200)" || loi "không tới được nha-xe-it.vercel.app/api/health (HTTP $MA_HTTP)"

echo; [ $LOI -eq 0 ] && { echo "→ Tất cả ĐẠT"; exit 0; } || { echo "→ $LOI mục LỖI, sửa trước khi test"; exit 1; }
