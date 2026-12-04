#!/usr/bin/env bash
# TỰ PHỤC HỒI TIẾN TRÌNH (self-healing): tram_gui.py chết bất thường (crash, kill -9, lỗi khởi động)
# → ghi FAILURE "tien_trinh" vào ft_log.db → đợi 2 s → chạy lại. Khi trạm sẵn sàng, tram.py tự ghi FIXED.
# Thoát bình thường (Esc / đóng cửa sổ, mã 0) thì dừng hẳn, không khởi động lại.
#
#   bash deploy/chay_tram.sh --server --toan-man-hinh        # cách chạy khi demo / đo Availability
#   (các tham số được chuyển nguyên cho tram_gui.py)
cd "$(dirname "$0")/.." || exit 1
PY=~/nhaxe_env/bin/python
export DISPLAY="${DISPLAY:-:0}"
LAN=0
NHANH=0                                   # số lần chết liên tiếp ngay sau khi khởi động
while true; do
  BD=$(date +%s)
  "$PY" -u tram_gui.py "$@"
  MA=$?
  if [ "$MA" -eq 0 ]; then
    echo "[chay_tram] trạm tắt bình thường."
    break
  fi
  LAN=$((LAN+1))
  case $MA in
    137) LYDO="bị kill -9 (SIGKILL)";;
    139) LYDO="lỗi bộ nhớ (SIGSEGV)";;
    143) LYDO="bị dừng (SIGTERM)";;
    *)   LYDO="thoát mã $MA";;
  esac
  # Chết ngay khi vừa khởi động (lỗi cấu hình, thiếu camera...) → giãn thời gian chờ để không
  # chạy lại liên tục làm nóng máy: 2, 4, 8, ... tối đa 60 s
  if [ $(( $(date +%s) - BD )) -lt 20 ]; then NHANH=$((NHANH+1)); else NHANH=0; fi
  CHO=$(( 2 << (NHANH > 5 ? 5 : NHANH) )); [ $CHO -gt 60 ] && CHO=60; [ $NHANH -eq 0 ] && CHO=2
  echo "[chay_tram] tram_gui.py chết ($LYDO) – khởi động lại lần $LAN sau $CHO s"
  "$PY" tools/ft.py loi tien_trinh "tram_gui.py $LYDO – tự khởi động lại"
  sleep $CHO
done
