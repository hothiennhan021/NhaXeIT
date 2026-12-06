#!/usr/bin/env bash
# Cài đặt dịch vụ systemd + kích hoạt phần cứng Watchdog bcm2835_wdt sẵn có trong SoC Broadcom BCM2711
# (0 VNĐ phần cứng – bám sát Lecture 5: Bootloader -> Linux Kernel -> systemd Init -> Embedded GUI)
#
# Cách chạy trên Raspberry Pi:
#   sudo bash deploy/cai_systemd_watchdog.sh [ten_user]

set -euo pipefail

NGUOI_DUNG="${1:-${SUDO_USER:-pi}}"
THU_MUC_EDGE="$(cd "$(dirname "$0")/.." && pwd)"
TEP_MAU="$THU_MUC_EDGE/deploy/nhaxe-tram.service"
TEP_DICH="/etc/systemd/system/nhaxe-tram.service"

if [ "$(id -u)" -ne 0 ]; then
  echo "Vui lòng chạy bằng quyền root: sudo bash deploy/cai_systemd_watchdog.sh"
  exit 1
fi

echo "[1/3] Tạo unit systemd tại $TEP_DICH (user=$NGUOI_DUNG, dir=$THU_MUC_EDGE)..."
UID_SO="$(id -u "$NGUOI_DUNG")"
cat > /etc/default/nhaxe-tram <<EOF
DISPLAY=:0
XDG_RUNTIME_DIR=/run/user/$UID_SO
EOF

sed -e "s|__NHAXE_USER__|$NGUOI_DUNG|g" \
    -e "s|__NHAXE_DIR__|$THU_MUC_EDGE|g" \
    "$TEP_MAU" > "$TEP_DICH"

CAN_REBOOT=0
echo "[2/3] Bật khối phần cứng Watchdog bcm2835_wdt của SoC BCM2711 (RuntimeWatchdogSec=15s)..."
for CFG in /boot/firmware/config.txt /boot/config.txt; do
  if [ -f "$CFG" ]; then
    if ! grep -q "^dtparam=watchdog=on" "$CFG"; then
      echo "dtparam=watchdog=on" >> "$CFG"
      echo "  -> Đã thêm dtparam=watchdog=on vào $CFG"
      CAN_REBOOT=1
    fi
    break
  fi
done

mkdir -p /etc/systemd/system.conf.d
cat > /etc/systemd/system.conf.d/nhaxe-watchdog.conf <<'EOF'
[Manager]
RuntimeWatchdogSec=15s
RebootWatchdogSec=2min
EOF

echo "[3/3] Nạp lại systemd và kích hoạt dịch vụ nhaxe-tram.service..."
systemctl daemon-reexec || true
systemctl daemon-reload
systemctl enable nhaxe-tram.service

echo "Hoàn tất! Khởi chạy ngay bằng: sudo systemctl start nhaxe-tram.service"
echo "Xem nhật ký trực tiếp bằng   : journalctl -u nhaxe-tram.service -f"
if [ "$CAN_REBOOT" -eq 1 ]; then
  echo "LƯU Ý: Vừa bật mới dtparam=watchdog=on trong boot config -> hãy chạy 'sudo reboot' 1 lần để nhân Linux gắn /dev/watchdog."
fi
