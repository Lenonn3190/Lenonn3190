#!/usr/bin/env bash
# Instala o Contador de Pessoas numa Orange Pi 3B (RK3566) com Ubuntu 22.04 ou Debian 12.
#
#   cd contador-pessoas
#   bash orangepi/instalar.sh            # instala e liga o serviço (inicia no boot)
#   bash orangepi/instalar.sh --kiosk    # + abre o painel em tela cheia (modo TV) ao ligar
#
# Rode como o usuário normal (ex.: orangepi); o script pede sudo quando precisa.
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
USUARIO="${SUDO_USER:-$USER}"
KIOSK=0
[[ "${1:-}" == "--kiosk" ]] && KIOSK=1
RKNN_VERSAO="2.5.0"   # mesma versão do rknn-toolkit2 usado para gerar models/*.rknn

cd "$DIR"
echo "==> Pasta do projeto: $DIR (usuário: $USUARIO)"

if [[ "$(uname -m)" != "aarch64" ]]; then
  echo "AVISO: este script é para a Orange Pi (aarch64). Continuando mesmo assim..."
fi

echo "==> Pacotes do sistema"
sudo apt-get update -qq
sudo apt-get install -y -qq python3 python3-venv python3-pip v4l-utils curl

echo "==> Ambiente Python (.venv)"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "==> NPU (rknn-toolkit-lite2 + librknnrt.so)"
NPU_OK=1
if ! .venv/bin/pip install -q "rknn-toolkit-lite2==${RKNN_VERSAO}"; then
  echo "AVISO: não foi possível instalar o rknn-toolkit-lite2 (versão do Python não suportada?)."
  NPU_OK=0
fi
if [[ ! -f /usr/lib/librknnrt.so ]]; then
  for ref in "v${RKNN_VERSAO}" master; do
    url="https://github.com/airockchip/rknn-toolkit2/raw/${ref}/rknpu2/runtime/Linux/librknn_api/aarch64/librknnrt.so"
    if sudo curl -fsSL -o /usr/lib/librknnrt.so "$url"; then
      echo "    librknnrt.so baixada ($ref)"; break
    fi
  done
  [[ -f /usr/lib/librknnrt.so ]] || { echo "AVISO: não foi possível baixar a librknnrt.so."; NPU_OK=0; }
  sudo ldconfig || true
fi
if [[ $NPU_OK == 1 ]] && ! .venv/bin/python - <<'EOF'
from rknnlite.api import RKNNLite
r = RKNNLite(verbose=False)
assert r.load_rknn("models/yolov8n-rk3566.rknn") == 0
assert r.init_runtime() == 0
print("    NPU funcionando")
EOF
then
  echo "AVISO: a NPU não respondeu (driver rknpu ausente ou versão antiga do sistema)."
  NPU_OK=0
fi

echo "==> Configuração"
mkdir -p data
if [[ ! -f config/config.yaml ]]; then
  cp config/config.orangepi.yaml config/config.yaml
  if [[ $NPU_OK == 0 ]]; then
    # Sem NPU: YOLO na CPU com entrada menor (320 px).
    sed -i -e 's/^    detector: rknn/    detector: yolo/' \
           -e 's#model_path: models/yolov8n-rk3566.rknn#model_path: models/yolov8n-320.onnx#' \
           -e 's/^  input_size: 640/  input_size: 320/' config/config.yaml
    echo "    Usando o modo só-CPU (models/yolov8n-320.onnx)."
  fi
  echo "    config/config.yaml criado (edite o nome do evento pelo painel)."
else
  echo "    config/config.yaml já existe: mantido."
fi

echo "==> Permissão para a webcam"
sudo usermod -aG video "$USUARIO" || true
v4l2-ctl --list-devices 2>/dev/null || echo "    (nenhuma câmera listada — conecte a webcam USB)"

echo "==> Serviço systemd (contador-pessoas)"
sudo tee /etc/systemd/system/contador-pessoas.service >/dev/null <<EOF
[Unit]
Description=Contador de Pessoas (cercas virtuais)
After=network-online.target
Wants=network-online.target

[Service]
User=$USUARIO
Group=video
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python -m app
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now contador-pessoas

if [[ $KIOSK == 1 ]]; then
  echo "==> Modo quiosque (painel em tela cheia ao entrar na área de trabalho)"
  NAV="$(command -v chromium-browser || command -v chromium || true)"
  if [[ -z "$NAV" ]]; then
    sudo apt-get install -y -qq chromium-browser || sudo apt-get install -y -qq chromium || true
    NAV="$(command -v chromium-browser || command -v chromium || true)"
  fi
  if [[ -n "$NAV" ]]; then
    CASA="$(getent passwd "$USUARIO" | cut -d: -f6)"
    mkdir -p "$CASA/.config/autostart"
    cat > "$CASA/.config/autostart/contador-tv.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Contador de Pessoas (TV)
Exec=sh -c 'sleep 8; $NAV --kiosk --noerrdialogs --disable-infobars --password-store=basic http://localhost:8000/#tv'
X-GNOME-Autostart-enabled=true
EOF
    echo "    Ao entrar na área de trabalho o painel abre em modo TV."
  else
    echo "AVISO: Chromium não encontrado; abra http://localhost:8000/#tv manualmente."
  fi
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "Pronto! Painel: http://${IP:-localhost}:8000  (TV: http://${IP:-localhost}:8000/#tv)"
echo "Logs: journalctl -u contador-pessoas -f   |   Reiniciar: sudo systemctl restart contador-pessoas"
[[ $NPU_OK == 1 ]] && echo "Detector: YOLOv8 na NPU." || echo "Detector: YOLOv8 na CPU (320 px)."
echo "Se a webcam não abrir, saia e entre de novo (grupo 'video') ou reinicie a placa."
