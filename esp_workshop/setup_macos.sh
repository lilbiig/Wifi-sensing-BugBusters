#!/usr/bin/env bash
# Instalacja środowiska ESP-IDF v4.3 + ESP32-CSI-Tool na macOS (Intel i Apple Silicon).
# Odpowiednik punktów 4-5 instrukcji. Skrypt można uruchamiać wielokrotnie.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IDF_TAG="${IDF_TAG:-v4.3.7}"            # ostatnia poprawkowa wersja 4.3 (fixy dla macOS/M1)
IDF_DIR="${IDF_DIR:-$HOME/esp-idf-v4.3}"
CSI_TOOL="$ROOT/ESP32-CSI-Tool"
CSI_TOOL_COMMIT="${CSI_TOOL_COMMIT:-cce5b1a055fae5b01b30d1d39c5cfa1e0c656696}"  # wersja sprawdzona z esp.sh

info() { echo -e "\033[36m==>\033[0m \033[1m$*\033[0m"; }
die()  { echo -e "\033[31m✘ $*\033[0m" >&2; exit 1; }

[[ "$(uname)" == "Darwin" ]] || die "Ten skrypt jest dla macOS. Na Linux/WSL użyj instrukcji z kartki."

# 1. Rosetta (toolchain ESP-IDF 4.3 istnieje tylko dla x86_64)
if [[ "$(uname -m)" == "arm64" ]] && ! arch -x86_64 /usr/bin/true 2>/dev/null; then
  info "Instaluję Rosetta 2"
  softwareupdate --install-rosetta --agree-to-license
fi

# 2. Homebrew + zależności
command -v brew >/dev/null || die "Zainstaluj Homebrew: https://brew.sh"
info "Zależności systemowe (brew)"
for pkg in python@3.9 cmake ninja dfu-util ccache libusb git wget; do
  brew list --versions "$pkg" >/dev/null 2>&1 || brew install "$pkg"
done
PY39="$(command -v python3.9 || echo "$(brew --prefix python@3.9)/bin/python3.9")"
[[ -x "$PY39" ]] || die "Nie znaleziono python3.9"
info "Python: $("$PY39" --version)"

# 3. ESP-IDF
if [[ ! -f "$IDF_DIR/export.sh" ]]; then
  info "Klonuję ESP-IDF $IDF_TAG do $IDF_DIR (kilka minut)"
  git clone -b "$IDF_TAG" --depth 1 --recursive --shallow-submodules \
    https://github.com/espressif/esp-idf.git "$IDF_DIR"
else
  info "ESP-IDF już jest w $IDF_DIR"
fi

# Poprawka z punktu 4.4 (CMake >= 4 usunął zgodność z < 3.5) — nieszkodliwa przy starszym CMake
sed -i '' '1s/.*/cmake_minimum_required(VERSION 3.5)/' "$IDF_DIR/components/mbedtls/mbedtls/CMakeLists.txt"

# 4. Toolchain + środowisko Pythona (z pominięciem install.sh — może wybrać zły Python)
info "Instaluję toolchain (idf_tools.py install)"
"$PY39" "$IDF_DIR/tools/idf_tools.py" install
info "Tworzę środowisko Pythona (idf_tools.py install-python-env)"
"$PY39" "$IDF_DIR/tools/idf_tools.py" install-python-env

# 5. ESP32-CSI-Tool
if [[ ! -d "$CSI_TOOL/.git" ]]; then
  info "Klonuję ESP32-CSI-Tool"
  git clone https://github.com/StevenMHernandez/ESP32-CSI-Tool.git "$CSI_TOOL"
  git -C "$CSI_TOOL" checkout -q "$CSI_TOOL_COMMIT"
fi

# 6. Alias get_idf (jak w punkcie 4.3, ale dla zsh i bash)
VENV="$HOME/.espressif/python_env/idf4.3_py3.9_env"
ALIAS="alias get_idf='source $VENV/bin/activate && source $IDF_DIR/export.sh'"
for rc in "$HOME/.zshrc" "$HOME/.bashrc"; do
  [[ -f "$rc" || "$rc" == "$HOME/.zshrc" ]] || continue
  grep -q "alias get_idf=" "$rc" 2>/dev/null || echo "$ALIAS" >> "$rc"
done

# 7. Środowisko do analizy danych (numpy/pandas/matplotlib)
if ! "$ROOT/.venv/bin/python" -c "import numpy" >/dev/null 2>&1; then
  rm -rf "$ROOT/.venv"
  info "Tworzę .venv do analizy"
  PYA="$(command -v python3.12 || command -v python3)"
  "$PYA" -m venv "$ROOT/.venv"
  "$ROOT/.venv/bin/pip" install -q numpy pandas matplotlib pyserial esptool scikit-learn joblib
fi

chmod +x "$ROOT/esp.sh"
info "Gotowe. Sprawdzenie:"
"$ROOT/esp.sh" doctor || true
echo
echo "Dalej: edytuj csi.conf (SSID, kanał), potem ./esp.sh"
