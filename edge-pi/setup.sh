#!/usr/bin/env bash
# Chạy 1 lần trên Pi, trong thư mục code (~/nhaxe_it hoặc ~/NhaXeIT/edge-pi):   bash setup.sh
# Lấy mô hình + dữ liệu cư dân từ ~/nhaxe (thư mục test cũ, không sửa gì bên đó) và cài thư viện.
set -e
CU=${1:-$HOME/nhaxe}   # thư mục test cũ có models/, cu_dan.json; khác thì: bash setup.sh ~/nhaxe/demo2
[ -f "$CU/cu_dan.json" ] || { echo "!! Không thấy $CU/cu_dan.json – chạy: ls ~/nhaxe ~/nhaxe/*/cu_dan.json rồi truyền đúng thư mục"; exit 1; }
cd "$(dirname "$0")"

echo "== 1. Mô hình: tạo liên kết tới $CU/models (không chép, đỡ tốn thẻ nhớ)"
# Repo nhóm (edge-pi/) đã có sẵn thư mục models/ chứa README → liên kết TỪNG mô hình vào trong đó
if [ -e models ] && [ ! -d models ]; then echo "!! models không phải thư mục"; exit 1; fi
mkdir -p models
for d in bien_so_yolo26n_ncnn_model ky_tu_yolov10n_ncnn_model; do
  [ -e "models/$d" ] || ln -s "$CU/models/$d" "models/$d"
done
ls -l models/

echo "== 2. Dữ liệu cư dân (chỉ chép nếu chưa có)"
[ -f cu_dan.json ] || cp -v "$CU/cu_dan.json" .
[ -d vector_mau ] || cp -rv "$CU/vector_mau" .
[ -d mat ] || { [ -d "$CU/mat" ] && cp -r "$CU/mat" . && echo "đã chép mat/"; } || true

echo "== 3. Thư viện phần cứng vào nhaxe_env"
source ~/nhaxe_env/bin/activate
pip install mfrc522 requests
python -c "import mfrc522, requests, gpiozero, spidev; print('thư viện OK')"
python -c "import lgpio; print('lgpio OK')" || echo "!! thiếu lgpio: sudo apt install python3-lgpio"

echo "== 4. SPI (RC522) và quyền GPIO"
ls /dev/spidev0.0
groups | grep -qw gpio && groups | grep -qw spi && echo "user có quyền gpio/spi" \
  || echo "!! thêm quyền: sudo usermod -aG gpio,spi $USER rồi đăng nhập lại"

echo "== Xong. Chạy thử giả lập:  DISPLAY=:0 python tram_gui.py --gia-lap"
