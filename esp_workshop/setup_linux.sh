#!/usr/bin/env bash
# Instalacja ESP-IDF v4.3 + ESP32-CSI-Tool na Ubuntu / Debian / WSL2 (punkty 4-5 instrukcji).
# Skrypt można uruchamiać wielokrotnie.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IDF_TAG="${IDF_TAG:-v4.3.7}"
IDF_DIR="${IDF_DIR:-$HOME/esp-idf-v4.3}"
CSI_TOOL="$ROOT/ESP32-CSI-Tool"
CSI_TOOL_COMMIT="${CSI_TOOL_COMMIT:-cce5b1a055fae5b01b30d1d39c5cfa1e0c656696}"  # wersja sprawdzona z esp.sh

info() { echo -e "\033[36m==>\033[0m \033[1m$*\033[0m"; }
warn() { echo -e "\033[33m! $*\033[0m"; }
die()  { echo -e "\033[31m✘ $*\033[0m" >&2; exit 1; }

[[ "$(uname)" == "Linux" ]] || die "Ten skrypt jest dla Linuxa/WSL. Na macOS: ./setup_macos.sh"
command -v apt >/dev/null || die "Skrypt obsługuje dystrybucje z apt (Ubuntu/Debian). Na innych zainstaluj zależności ręcznie."

# WSL: kompilacja na /mnt/c jest bardzo wolna i sypie błędami uprawnień
if grep -qi microsoft /proc/version 2>/dev/null && [[ "$ROOT" == /mnt/* ]]; then
  die "Projekt leży na dysku Windows ($ROOT). Skopiuj go do katalogu domowego WSL:
   cp -r \"$ROOT\" ~/ && cd ~/$(basename "$ROOT") && ./setup_linux.sh"
fi

# 1. Zależności systemowe + Python 3.9 (4.1)
info "Zależności systemowe (apt)"
sudo apt update
sudo apt install -y git wget flex bison gperf cmake ninja-build ccache \
  libffi-dev libssl-dev dfu-util libusb-1.0-0 software-properties-common \
  python3-venv python3-pip lsof
if ! command -v python3.9 >/dev/null; then
  info "Instaluję Python 3.9 (deadsnakes)"
  if grep -qi ubuntu /etc/os-release; then
    sudo add-apt-repository -y ppa:deadsnakes/ppa
    sudo apt update
  fi
  sudo apt install -y python3.9 python3.9-venv python3.9-dev || die "Nie udało się zainstalować python3.9"
  sudo apt install -y python3.9-distutils 2>/dev/null || true
fi
# opcjonalnie: głos do odliczania w ./esp.sh record
sudo apt install -y speech-dispatcher espeak-ng pulseaudio-utils 2>/dev/null || warn "Bez syntezatora mowy — będzie tylko dźwięk terminala"

# 2. ESP-IDF (4.2)
if [[ ! -f "$IDF_DIR/export.sh" ]]; then
  info "Klonuję ESP-IDF $IDF_TAG do $IDF_DIR (kilka minut)"
  git clone -b "$IDF_TAG" --depth 1 --recursive --shallow-submodules \
    https://github.com/espressif/esp-idf.git "$IDF_DIR"
fi
# 4.4: CMake >= 4
sed -i '1s/.*/cmake_minimum_required(VERSION 3.5)/' "$IDF_DIR/components/mbedtls/mbedtls/CMakeLists.txt"

info "Toolchain + środowisko Pythona"
python3.9 "$IDF_DIR/tools/idf_tools.py" install
python3.9 "$IDF_DIR/tools/idf_tools.py" install-python-env

# 3. ESP32-CSI-Tool (5)
if [[ ! -d "$CSI_TOOL/.git" && ! -d "$CSI_TOOL/active_ap" ]]; then
  git clone https://github.com/StevenMHernandez/ESP32-CSI-Tool.git "$CSI_TOOL"
  git -C "$CSI_TOOL" checkout -q "$CSI_TOOL_COMMIT"
fi

# 4. alias get_idf (4.3)
VENV="$HOME/.espressif/python_env/idf4.3_py3.9_env"
grep -q "alias get_idf=" ~/.bashrc 2>/dev/null || \
  echo "alias get_idf='source $VENV/bin/activate && source $IDF_DIR/export.sh'" >> ~/.bashrc

# 5. Dostęp do portu (7.1)
if ! id -nG | grep -qw dialout; then
  info "Dodaję $USER do grupy dialout (wymaga ponownego zalogowania)"
  sudo usermod -aG dialout "$USER"
  warn "Wyloguj się i zaloguj ponownie (w WSL: wsl --shutdown w PowerShellu), żeby mieć dostęp do /dev/ttyUSB0"
fi

# 6. Środowisko do analizy (zawsze świeże — .venv z innego komputera nie działa)
if [[ ! -x "$ROOT/.venv/bin/python" ]] || ! "$ROOT/.venv/bin/python" -c "import numpy" 2>/dev/null; then
  info "Tworzę .venv do analizy"
  rm -rf "$ROOT/.venv"
  python3 -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install -q numpy pandas matplotlib pyserial esptool scikit-learn joblib
fi

chmod +x "$ROOT/esp.sh" "$ROOT"/setup_*.sh
info "Gotowe. Sprawdzenie:"
"$ROOT/esp.sh" doctor || true
echo
echo "WSL: płytkę udostępnij z PowerShella (admin): usbipd list; usbipd bind --busid X; usbipd attach --wsl --busid X"
echo "Dalej: ./esp.sh"
