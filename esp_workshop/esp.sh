#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# esp.sh — budowanie i wgrywanie ESP32-CSI-Tool na płytki ESP32 (macOS / Linux / WSL)
#
#   ./esp.sh                         interaktywne menu
#   ./esp.sh flash ap  [-p PORT]     odbiornik (active_ap)  -> build + flash
#   ./esp.sh flash sta [-p PORT]     nadajnik  (active_sta) -> build + flash
#   ./esp.sh flash passive [-p PORT] tryb pasywny (nasłuch na kanale)
#   ./esp.sh build ap|sta|passive    tylko kompilacja
#   ./esp.sh monitor  [-p PORT]      podgląd portu szeregowego (Ctrl+] wychodzi)
#   ./esp.sh capture  [-p PORT] [-o plik.csv] [-t sekundy]   zapis CSI do CSV
#
#   LOKALIZACJA (układ płytek w layout.json):
#   ./esp.sh layout                  pokaż układ + rysunek layout.png
#   ./esp.sh layout use 1tx_2rx      wybierz szablon z layouts/ (2tx_1rx | 1tx_2rx)
#   ./esp.sh register [-p PORT]      zapisz MAC podłączonej płytki do węzła (robi to też flash)
#   ./esp.sh assign TX1 AA:BB:..     ręczne przypisanie MAC do węzła
#   ./esp.sh record   [-- opcje]     nagrania z etykietami stref (wszystkie odbiorniki naraz)
#   ./esp.sh stream   [-- opcje]     ciągły strumień CSV przez UDP (RX1->:5001, RX2->:5002) + zapis do data/stream_<data>/
#   ./esp.sh analyze  [data/<sesja>] wykresy diagnostyczne + dataset.npz
#   ./esp.sh filters  [-- opcje]     Filter Lab: porównanie filtrów CSI (okienko; --report = w terminalu)
#   ./esp.sh train    [data/<sesja>] trening modelu stref -> model.joblib
#   ./esp.sh live     [-- opcje]     mapa na żywo (--model data/<sesja>/model.joblib)
#   ./esp.sh replay   <csv|sesja|katalog> [-- --model M --speed 2 --no-gui]  odtwarzanie nagrań jak live
#   ./esp.sh sim      [-- opcje]     symulator płytek (testy bez sprzętu)
#   ./esp.sh menuconfig ap|sta|passive  ręczna konfiguracja (zaawansowane)
#   ./esp.sh erase    [-p PORT]      czyszczenie całej pamięci flash
#   ./esp.sh ports                   lista wykrytych płytek
#   ./esp.sh scan                    obciążenie kanałów WiFi 2.4 GHz w okolicy
#   ./esp.sh doctor                  sprawdzenie środowiska
#   ./esp.sh pack [bez-danych]       archiwum projektu do przekazania (bez build/.venv)
#
# Opcje: -p PORT, -m (po wgraniu od razu otwórz monitor), -y (bez pytań)
# Ustawienia sieci/kanału/packet rate: csi.conf
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONF="$ROOT/csi.conf"
CSI_TOOL="${CSI_TOOL:-$ROOT/ESP32-CSI-Tool}"
IDF_DIR="${IDF_DIR:-$HOME/esp-idf-v4.3}"
IDF_VENV="${IDF_VENV:-$HOME/.espressif/python_env/idf4.3_py3.9_env}"
OS="$(uname)"   # Darwin | Linux
if [[ "$OS" == "Darwin" ]]; then SETUP="./setup_macos.sh"; else SETUP="./setup_linux.sh"; fi

# --- kolory / logi ----------------------------------------------------------
if [[ -t 1 ]]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; C=$'\e[36m'; N=$'\e[0m'
else B=; G=; Y=; R=; C=; N=; fi
info() { echo "${C}==>${N} ${B}$*${N}"; }
ok()   { echo "${G}✔${N} $*"; }
warn() { echo "${Y}!${N} $*" >&2; }
die()  { echo "${R}✘ $*${N}" >&2; exit 1; }

# --- konfiguracja -----------------------------------------------------------
load_conf() {
  [[ -f "$CONF" ]] || die "Brak $CONF"
  # shellcheck disable=SC1090
  source "$CONF"
  : "${WIFI_SSID:?brak WIFI_SSID w csi.conf}" "${WIFI_PASSWORD:?brak WIFI_PASSWORD}"
  WIFI_CHANNEL="${WIFI_CHANNEL:-6}"; PACKET_RATE="${PACKET_RATE:-50}"
  CONSOLE_BAUD="${CONSOLE_BAUD:-921600}"; FLASH_BAUD="${FLASH_BAUD:-460800}"
  LAYOUT="${LAYOUT:-layout.json}"; [[ "$LAYOUT" == /* ]] || LAYOUT="$ROOT/$LAYOUT"
  (( ${#WIFI_PASSWORD} >= 8 )) || die "WIFI_PASSWORD musi mieć min. 8 znaków"
  (( WIFI_CHANNEL >= 1 && WIFI_CHANNEL <= 13 )) || die "WIFI_CHANNEL musi być 1-13"
  (( PACKET_RATE >= 1 && PACKET_RATE <= 1000 )) || die "PACKET_RATE musi być 1-1000"
}

# --- środowisko ESP-IDF -----------------------------------------------------
IDF_LOADED=0
load_idf() {
  (( IDF_LOADED )) && return 0
  [[ -d "$IDF_DIR" ]]  || die "Brak ESP-IDF w $IDF_DIR — uruchom $SETUP"
  [[ -d "$IDF_VENV" ]] || die "Brak środowiska Pythona $IDF_VENV — uruchom $SETUP"
  [[ -d "$CSI_TOOL" ]] || die "Brak $CSI_TOOL — uruchom $SETUP"
  set +u
  # shellcheck disable=SC1091
  source "$IDF_VENV/bin/activate"
  export IDF_PYTHON_ENV_PATH="$IDF_VENV"
  # shellcheck disable=SC1091
  source "$IDF_DIR/export.sh" >/dev/null 2>&1 || { set -u; die "export.sh nie powiódł się — uruchom: ./esp.sh doctor"; }
  set -u
  command -v idf.py >/dev/null || die "idf.py niedostępne po export.sh"
  IDF_LOADED=1
}

# --- role / projekty --------------------------------------------------------
role_dir() {
  case "$1" in
    ap|odbiornik|rx|active_ap)   echo "$CSI_TOOL/active_ap" ;;
    sta|nadajnik|tx|active_sta)  echo "$CSI_TOOL/active_sta" ;;
    passive|pasywny)             echo "$CSI_TOOL/passive" ;;
    *) die "Nieznana rola '$1' (dozwolone: ap, sta, passive)" ;;
  esac
}
role_name() {
  case "$(basename "$(role_dir "$1")")" in
    active_ap)  echo "ap" ;; active_sta) echo "sta" ;; passive) echo "passive" ;;
  esac
}
role_label() {
  case "$(role_name "$1")" in
    ap)      echo "ODBIORNIK (active_ap) — tworzy sieć, zbiera CSI, wysyła po USB" ;;
    sta)     echo "NADAJNIK (active_sta) — łączy się z odbiornikiem i nadaje pakiety" ;;
    passive) echo "PASYWNY (passive) — nasłuchuje ruchu na kanale i zbiera CSI" ;;
  esac
}

# Generuje sdkconfig.defaults na podstawie csi.conf. Jeśli csi.conf się zmienił
# od ostatniej kompilacji, kasuje sdkconfig, żeby nowe wartości weszły w życie.
write_defaults() {
  local role; role="$(role_name "$1")"; local dir; dir="$(role_dir "$1")"
  local collect="y"; [[ "$role" == "sta" ]] && collect="n"
  local f="$dir/sdkconfig.defaults"
  {
    echo "# WYGENEROWANE przez esp.sh z csi.conf — nie edytuj ręcznie"
    echo "CONFIG_WIFI_CHANNEL=$WIFI_CHANNEL"
    if [[ "$role" != "passive" ]]; then
      echo "CONFIG_ESP_WIFI_SSID=\"$WIFI_SSID\""
      echo "CONFIG_ESP_WIFI_PASSWORD=\"$WIFI_PASSWORD\""
    fi
    if [[ "$role" == "sta" ]]; then
      echo "CONFIG_PACKET_RATE=$PACKET_RATE"
      if [[ "${TX_LEGACY_RATE:-1}" == "1" ]]; then
        echo "CONFIG_TX_LEGACY_RATE=y"
        echo "CONFIG_TX_LEGACY_MBPS=${TX_LEGACY_MBPS:-6}"
        # stała prędkość nie działa przy włączonym TX AMPDU (fix_rate zwraca ESP_ERR_NOT_SUPPORTED)
        echo "# CONFIG_ESP32_WIFI_AMPDU_TX_ENABLED is not set"
      else echo "# CONFIG_TX_LEGACY_RATE is not set"; fi
    fi
    if [[ "$role" == "passive" ]]; then
      echo "CONFIG_CSI_FILTER_MAC=\"$(passive_filter_mac)\""
    fi
    if [[ "$collect" == "y" ]]; then
      echo "CONFIG_SHOULD_COLLECT_CSI=y"
      echo "CONFIG_SHOULD_COLLECT_ONLY_LLTF=y"
      echo "CONFIG_SEND_CSI_TO_SERIAL=y"
      echo "CONFIG_SEND_CSI_TO_SD=n"
    else
      echo "# CONFIG_SHOULD_COLLECT_CSI is not set"
    fi
    cat <<EOF
# Component config > Wi-Fi > WiFi CSI (bez tego nie ma danych)
CONFIG_ESP32_WIFI_CSI_ENABLED=y
# Konsola UART z wysokim baudem
CONFIG_ESP_CONSOLE_UART_CUSTOM=y
CONFIG_ESP_CONSOLE_UART_NUM=0
CONFIG_ESP_CONSOLE_UART_CUSTOM_NUM_0=y
CONFIG_ESP_CONSOLE_UART_BAUDRATE=$CONSOLE_BAUD
CONFIG_ESPTOOLPY_MONITOR_BAUD_OTHER=y
CONFIG_ESPTOOLPY_MONITOR_BAUD_OTHER_VAL=$CONSOLE_BAUD
CONFIG_FREERTOS_HZ=1000
# Płytka ESP32-DevKitC
CONFIG_ESPTOOLPY_FLASHMODE_DIO=y
CONFIG_ESPTOOLPY_FLASHFREQ_40M=y
CONFIG_ESPTOOLPY_FLASHSIZE_2MB=y
EOF
  } > "$f.tmp"

  local stamp="$dir/.csi_conf_stamp"
  if [[ -f "$dir/sdkconfig" ]] && ! cmp -s "$f.tmp" "$stamp"; then
    info "csi.conf zmieniony — regeneruję sdkconfig dla $role"
    rm -f "$dir/sdkconfig"
  fi
  mv "$f.tmp" "$f"
}

# MAC, który passive ma przepuszczać: PASSIVE_FILTER_MAC z csi.conf, albo "auto" =
# jedyny nadajnik z layout.json (przy kilku nadajnikach / braku MAC: bez filtra)
passive_filter_mac() {
  local v="${PASSIVE_FILTER_MAC:-auto}"
  if [[ "$v" == "auto" ]]; then
    [[ -f "$LAYOUT" ]] || { echo ""; return; }
    python3 -c "import json,sys; t=[n.get('mac') for n in json.load(open(sys.argv[1]))['nodes'] if n['role']=='sta']; print(t[0] if len(t)==1 and t[0] else '')" "$LAYOUT" 2>/dev/null || echo ""
  elif [[ "$v" == "off" ]]; then echo ""
  else echo "$v"; fi
}

# Łatki esp_workshop na ESP32-CSI-Tool (patches/*.patch) — nakładane raz, idempotentnie
apply_patches() {
  local p
  for p in "$ROOT"/patches/*.patch; do
    [[ -f "$p" ]] || continue
    if git -C "$CSI_TOOL" apply --reverse --check "$p" >/dev/null 2>&1; then
      continue  # już nałożona
    elif git -C "$CSI_TOOL" apply --check "$p" >/dev/null 2>&1; then
      git -C "$CSI_TOOL" apply "$p" && info "Nałożono łatkę $(basename "$p")"
    else
      warn "Łatka $(basename "$p") nie pasuje do ESP32-CSI-Tool (inna wersja repo?) — pomijam"
    fi
  done
}

do_build() {
  local dir; dir="$(role_dir "$1")"
  load_conf; load_idf
  apply_patches
  write_defaults "$1"
  local cache="$dir/build/CMakeCache.txt"
  if [[ -f "$cache" ]] && ! grep -qx "CMAKE_HOME_DIRECTORY:INTERNAL=$dir" "$cache"; then
    info "Katalog build pochodzi z innego komputera/ścieżki — usuwam go"
    rm -rf "$dir/build"
  fi
  info "Kompilacja: $(role_label "$1")"
  echo "    SSID=$WIFI_SSID  kanał=$WIFI_CHANNEL  packet_rate=$PACKET_RATE  baud=$CONSOLE_BAUD"
  ( cd "$dir" && idf.py build ) || die "Kompilacja nie powiodła się (spróbuj: ./esp.sh clean $(role_name "$1"))"
  cp "$dir/sdkconfig.defaults" "$dir/.csi_conf_stamp"
  export_bins "$1"
  ok "Zbudowano $(role_name "$1")"
}

# Kopiuje gotowe .bin do firmware/<rola>/ (np. dla kolegi z Flash Download Tool)
export_bins() {
  local dir role out
  dir="$(role_dir "$1")"; role="$(role_name "$1")"; out="$ROOT/firmware/$role"
  local app; app="$(ls "$dir"/build/*.bin 2>/dev/null | head -1)"
  [[ -n "$app" ]] || return 0
  mkdir -p "$out"
  cp "$dir/build/bootloader/bootloader.bin" "$out/"
  cp "$dir/build/partition_table/partition-table.bin" "$out/"
  cp "$app" "$out/"
  cat > "$out/FLASH.txt" <<EOF
0x1000   bootloader.bin
0x8000   partition-table.bin
0x10000  $(basename "$app")

python -m esptool --chip esp32 -p PORT -b $FLASH_BAUD write_flash --flash_mode dio --flash_freq 40m --flash_size 2MB 0x1000 bootloader.bin 0x8000 partition-table.bin 0x10000 $(basename "$app")

SSID=$WIFI_SSID kanał=$WIFI_CHANNEL packet_rate=$PACKET_RATE baud=$CONSOLE_BAUD
EOF
}

# --- porty ------------------------------------------------------------------
list_ports() {
  local p
  local have_usbserial=0
  compgen -G "/dev/cu.usbserial*" >/dev/null && have_usbserial=1
  for p in /dev/cu.usbserial* /dev/cu.SLAB_USBtoUART* /dev/cu.wchusbserial* /dev/cu.usbmodem* /dev/ttyUSB* /dev/ttyACM*; do
    [[ -e "$p" ]] || continue
    # ta sama płytka widoczna dwa razy (sterownik Silicon Labs + wbudowany macOS) — pomiń duplikat
    (( have_usbserial )) && [[ "$p" == *SLAB_USBtoUART* ]] && continue
    echo "$p"
  done
  return 0
}

port_info() {
  # Pokazuje numer seryjny USB, żeby odróżnić płytki
  local p="$1" s="${1##*usbserial-}"
  if [[ "$s" != "$p" ]]; then echo "(serial USB: $s)"
  elif command -v udevadm >/dev/null && [[ "$p" == /dev/tty* ]]; then
    s="$(udevadm info -q property -n "$p" 2>/dev/null | sed -n 's/^ID_SERIAL_SHORT=//p')"
    [[ -n "$s" ]] && echo "(serial USB: $s)" || echo ""
  else echo ""; fi
}

PORT=""
choose_port() {
  [[ -n "$PORT" ]] && { [[ -e "$PORT" ]] || die "Port $PORT nie istnieje"; return; }
  local ports=()
  while IFS= read -r l; do [[ -n "$l" ]] && ports+=("$l"); done < <(list_ports)
  if (( ${#ports[@]} == 0 )); then
    die "Nie wykryto płytki ESP32.
   • użyj kabla z liniami danych (nie tylko ładowanie)
   • macOS: ls /dev/cu.*  (szukamy cu.usbserial-* lub cu.SLAB_USBtoUART); brak → sterownik CP210x VCP
   • Linux: ls /dev/ttyUSB*  (dmesg | tail pokaże, czy płytka się zgłosiła)
   • WSL:   usbipd attach --wsl --busid <BUSID> w PowerShellu (admin)"
  fi
  if (( ${#ports[@]} == 1 )) && (( YES )); then PORT="${ports[0]}"; return; fi
  echo "${B}Wybierz port płytki:${N}" >&2
  local i=1
  for p in "${ports[@]}"; do echo "  $i) $p $(port_info "$p")" >&2; ((i++)); done
  local n
  while true; do
    read -rp "Numer [1]: " n </dev/tty; n="${n:-1}"
    [[ "$n" =~ ^[0-9]+$ ]] && (( n >= 1 && n <= ${#ports[@]} )) && break
    echo "Nieprawidłowy wybór" >&2
  done
  PORT="${ports[$((n-1))]}"
}

port_busy_check() {
  if [[ "$OS" == "Linux" && ! -w "$PORT" ]]; then
    die "Brak uprawnień do $PORT. Wykonaj: sudo usermod -aG dialout \$USER  i wyloguj się/zaloguj ponownie."
  fi
  command -v lsof >/dev/null || return 0
  local pids; pids="$(lsof -t "$PORT" 2>/dev/null || true)"
  [[ -z "$pids" ]] || die "Port $PORT jest zajęty (PID: $pids). Zamknij monitor / inny terminal / przeglądarkę z serial-terminal."
}

# --- akcje ------------------------------------------------------------------
do_flash() {
  local role="$1" dir; dir="$(role_dir "$role")"
  do_build "$role"
  choose_port; port_busy_check
  info "Wgrywanie $(role_name "$role") na $PORT (baud $FLASH_BAUD)"
  echo "    Jeśli 'Failed to connect': przytrzymaj przycisk BOOT na płytce w trakcie 'Connecting...'"
  ( cd "$dir" && idf.py -p "$PORT" -b "$FLASH_BAUD" flash ) \
    || die "Wgrywanie nie powiodło się. Przytrzymaj BOOT, zmień kabel lub ustaw FLASH_BAUD=115200 w csi.conf"
  ok "Wgrano $(role_label "$role") na $PORT"
  if [[ -f "$LAYOUT" ]] && (( ! YES )); then
    ensure_venv
    "$VPY" "$ROOT/tools/layout_tool.py" --layout "$LAYOUT" register --port "$PORT" --role "$(role_name "$role")" \
      || warn "Nie zapisano MAC (możesz później: ./esp.sh register -p $PORT)"
  fi
  if (( MONITOR )); then do_monitor "$role"; fi
}

do_monitor() {
  local role="${1:-ap}"
  load_conf; load_idf; choose_port; port_busy_check
  local dir; dir="$(role_dir "$role")"
  info "Monitor $PORT @ $CONSOLE_BAUD (wyjście: Ctrl+])"
  if [[ -f "$dir/build/project_description.json" ]]; then
    ( cd "$dir" && idf.py -p "$PORT" monitor )
  else
    python -m serial.tools.miniterm --raw "$PORT" "$CONSOLE_BAUD"
  fi
}

do_capture() {
  load_conf; load_idf; choose_port; port_busy_check
  mkdir -p "$ROOT/data"
  local out="${OUTFILE:-$ROOT/data/csi_$(date +%Y%m%d_%H%M%S).csv}"
  python "$ROOT/tools/csi_capture.py" -p "$PORT" -b "$CONSOLE_BAUD" -o "$out" ${DURATION:+-t "$DURATION"}
}

# --- Python do danych (.venv): nagrywanie, analiza, trening, mapa ----------
VPY="$ROOT/.venv/bin/python"
ensure_venv() {
  if ! "$VPY" -c "import numpy, matplotlib, sklearn, serial, esptool" >/dev/null 2>&1; then
    info "Przygotowuję .venv (numpy, matplotlib, scikit-learn, pyserial, esptool)"
    [[ -x "$VPY" ]] || { rm -rf "$ROOT/.venv"; python3.12 -m venv "$ROOT/.venv" 2>/dev/null || python3 -m venv "$ROOT/.venv"; }
    "$ROOT/.venv/bin/pip" install -q numpy pandas matplotlib pyserial esptool scikit-learn joblib
  fi
}

rx_args() {  # -p PORT przy jednym odbiorniku -> --rx <ID>=PORT
  RXARGS=()
  if [[ -n "$PORT" ]]; then
    local first; first="$("$VPY" -c "import sys,json; d=json.load(open(sys.argv[1])); print(next(n['id'] for n in d['nodes'] if n['role'] in ('ap','passive')))" "$LAYOUT")"
    RXARGS=(--rx "$first=$PORT")
  fi
}

last_session() {
  local s; s="$(ls -td "$ROOT"/data/*/ 2>/dev/null | head -1)"
  [[ -n "$s" ]] || die "Brak sesji w data/ — najpierw ./esp.sh record"
  info "Sesja: $s" >&2; echo "${s%/}"
}

do_record() {
  load_conf; ensure_venv; rx_args
  [[ -f "$LAYOUT" ]] || die "Brak $LAYOUT — ./esp.sh layout use 2tx_1rx"
  WIFI_CHANNEL="$WIFI_CHANNEL" PACKET_RATE="$PACKET_RATE" WIFI_SSID="$WIFI_SSID" \
    "$VPY" "$ROOT/tools/csi_record.py" --layout "$LAYOUT" -b "$CONSOLE_BAUD" --data "$ROOT/data" \
    "${RXARGS[@]+"${RXARGS[@]}"}" "${EXTRA[@]+"${EXTRA[@]}"}"
}

do_analyze() {
  ensure_venv
  local sess="${ROLE:-}"; [[ -n "$sess" ]] || sess="$(last_session)"
  "$VPY" "$ROOT/tools/csi_dataset.py" "$sess" "${EXTRA[@]+"${EXTRA[@]}"}"
}

do_filters() {
  ensure_venv
  "$VPY" "$ROOT/filter_lab/filter_lab.py" --data "$ROOT/data" "${EXTRA[@]+"${EXTRA[@]}"}"
}

do_train() {
  ensure_venv
  local sess="${ROLE:-}"; [[ -n "$sess" ]] || sess="$(last_session)"
  "$VPY" "$ROOT/tools/train_zones.py" "$sess" "${EXTRA[@]+"${EXTRA[@]}"}"
}

do_live() {
  load_conf; ensure_venv; rx_args
  local extra=("${EXTRA[@]+"${EXTRA[@]}"}")
  # bez --model/--calib: weź model z ostatniej sesji, jeśli jest
  if [[ " ${extra[*]-} " != *" --model "* && " ${extra[*]-} " != *" --calib "* ]]; then
    local m; m="$(ls -t "$ROOT"/data/*/model.joblib 2>/dev/null | head -1 || true)"
    if [[ -n "$m" ]] && confirm "Użyć modelu $m?"; then extra+=(--model "$m"); fi
  fi
  "$VPY" "$ROOT/tools/live_map.py" --layout "$LAYOUT" -b "$CONSOLE_BAUD" --state-out "$ROOT/live_state.json" \
    "${RXARGS[@]+"${RXARGS[@]}"}" "${extra[@]+"${extra[@]}"}"
}

do_replay() {
  ensure_venv
  [[ -n "${ROLE:-}" ]] || die "Podaj nagranie / sesję / katalog: ./esp.sh replay data/lezaki5 [-- --model M]"
  local paths=("$ROLE") extra=() a
  for a in "${EXTRA[@]+"${EXTRA[@]}"}"; do
    if [[ ${#extra[@]} -eq 0 && "$a" != -* && -e "$a" ]]; then paths+=("$a"); else extra+=("$a"); fi
  done
  if [[ " ${extra[*]-} " != *" --model "* ]]; then
    local m; m="$(ls -t "$ROOT"/data/*.joblib "$ROOT"/data/*/model.joblib 2>/dev/null | head -1 || true)"
    [[ -n "$m" ]] || die "Brak modelu — najpierw ./esp.sh train"
    info "Model: ${m#$ROOT/}" >&2; extra+=(--model "$m")
  fi
  "$VPY" "$ROOT/tools/replay.py" "${paths[@]}" "${extra[@]}"
}

do_layout() {
  load_conf; ensure_venv
  if [[ "${ROLE:-}" == "use" ]]; then
    local t="${EXTRA[0]:-}"; [[ -n "$t" ]] || die "Podaj szablon: ./esp.sh layout use 2tx_1rx|1tx_2rx"
    [[ -f "$t" ]] || t="$ROOT/layouts/${t%.json}.json"
    "$VPY" "$ROOT/tools/layout_tool.py" --layout "$LAYOUT" use "$t"
  fi
  "$VPY" "$ROOT/tools/layout_tool.py" --layout "$LAYOUT" show
}

do_register() {
  load_conf; ensure_venv; choose_port; port_busy_check
  "$VPY" "$ROOT/tools/layout_tool.py" --layout "$LAYOUT" register --port "$PORT" ${ROLE:+--node "$ROLE"}
}

do_assign() {
  load_conf; ensure_venv
  [[ -n "${ROLE:-}" && -n "${EXTRA[0]:-}" ]] || die "Użycie: ./esp.sh assign TX1 AA:BB:CC:DD:EE:FF"
  "$VPY" "$ROOT/tools/layout_tool.py" --layout "$LAYOUT" assign "$ROLE" "${EXTRA[0]}"
}

do_sim() {
  load_conf; ensure_venv
  local a=("${EXTRA[@]+"${EXTRA[@]}"}"); [[ ${#a[@]} -gt 0 ]] || a=(serve --loop)
  "$VPY" "$ROOT/tools/csi_simulator.py" --layout "$LAYOUT" "${a[@]}"
}

do_pack() {
  local dest="$HOME/Downloads"; [[ -d "$dest" ]] || dest="$HOME"
  local out="$dest/esp_workshop_$(date +%Y%m%d_%H%M).tar.gz"
  local name; name="$(basename "$ROOT")"
  local excl=(--exclude="$name/.venv" --exclude="$name/ESP32-CSI-Tool/*/build"
              --exclude="$name/ESP32-CSI-Tool/*/sdkconfig*" --exclude="$name/ESP32-CSI-Tool/*/.csi_conf_stamp"
              --exclude="*/__pycache__" --exclude=".DS_Store")
  [[ "${ROLE:-}" == "bez-danych" ]] && excl+=(--exclude="$name/data")
  info "Pakuję projekt (bez .venv i build/) → $out"
  COPYFILE_DISABLE=1 tar -czf "$out" -C "$ROOT/.." "${excl[@]}" "$name"
  ok "Gotowe: $(du -h "$out" | cut -f1)  $out"
  echo "    U odbiorcy: tar -xzf $(basename "$out") && cd $name && ./setup_linux.sh (lub ./setup_macos.sh)"
  echo "    (Członkowie zespołu z dostępem do repo: git clone + cd esp_workshop + ./setup_*.sh)"
}

do_erase() {
  load_conf; load_idf; choose_port; port_busy_check
  confirm "Wyczyścić CAŁĄ pamięć flash na $PORT?" || exit 0
  python -m esptool --chip esp32 -p "$PORT" -b "$FLASH_BAUD" erase_flash
}

do_menuconfig() {
  local dir; dir="$(role_dir "$1")"
  load_conf; load_idf; write_defaults "$1"
  warn "Zmiany z menuconfig zostaną nadpisane, gdy zmienisz csi.conf."
  ( cd "$dir" && idf.py menuconfig )
}

do_clean() {
  local dir; dir="$(role_dir "$1")"
  load_idf
  ( cd "$dir" && idf.py fullclean ) || true
  rm -f "$dir/sdkconfig" "$dir/sdkconfig.old" "$dir/.csi_conf_stamp"
  ok "Wyczyszczono $(role_name "$1")"
}

do_ports() {
  local ports; ports="$(list_ports)"
  if [[ -z "$ports" ]]; then warn "Brak płytek. Wszystkie porty szeregowe:"; ls /dev/cu.* /dev/ttyUSB* /dev/ttyACM* /dev/ttyS[0-3] 2>/dev/null || true; return; fi
  while IFS= read -r p; do echo "  $p $(port_info "$p")"; done <<< "$ports"
}

do_scan() {
  info "Sieci 2.4 GHz w okolicy (może potrwać ~10 s)…"
  local chans
  if [[ "$OS" == "Darwin" ]]; then
    chans="$(system_profiler SPAirPortDataType 2>/dev/null \
             | awk '/Other Local Wi-Fi Networks:/{f=1} f && /Channel: /{print $2}' \
             | awk -F'[ (]' '$1+0>=1 && $1+0<=14 {print $1+0}')"
  elif command -v nmcli >/dev/null; then
    chans="$(nmcli -t -f CHAN dev wifi list --rescan yes 2>/dev/null | awk '$1>=1 && $1<=14')"
  else
    chans=""
  fi
  if [[ -z "$chans" ]]; then
    warn "Nie udało się pobrać listy sieci."
    echo "  macOS: Terminal może nie mieć uprawnień do lokalizacji; alternatywa: Option + klik w ikonę WiFi."
    echo "  Linux: potrzebne nmcli (NetworkManager). WSL: na Windows użyj: netsh wlan show networks mode=bssid"
    return
  fi
  echo "Kanał  Liczba sieci"
  for c in $(seq 1 13); do
    local n; n="$(grep -cx "$c" <<< "$chans" || true)"
    printf "  %2d   %2d %s\n" "$c" "$n" "$(printf '%*s' "$n" '' | tr ' ' '#')"
  done
  echo "Wybierz kanał z najmniejszą liczbą sieci (najlepiej 1, 6 lub 11) i wpisz go do csi.conf."
}

do_doctor() {
  local bad=0
  check() { if eval "$2" >/dev/null 2>&1; then ok "$1"; else warn "$1 — BRAK"; bad=1; fi; }
  if [[ "$OS" == "Darwin" && "$(uname -m)" == "arm64" ]]; then
    check "Rosetta 2 (toolchain x86_64)" "arch -x86_64 /usr/bin/true"
  fi
  if [[ "$OS" == "Linux" ]]; then
    check "użytkownik w grupie dialout (dostęp do portu)" "id -nG | grep -qw dialout"
  fi
  check "python3.9" "command -v python3.9"
  check "cmake" "command -v cmake"
  check "ninja" "command -v ninja"
  check "ESP-IDF ($IDF_DIR)" "test -f '$IDF_DIR/export.sh'"
  check "Python env ($IDF_VENV)" "test -x '$IDF_VENV/bin/python'"
  check "ESP32-CSI-Tool ($CSI_TOOL)" "test -d '$CSI_TOOL/active_ap'"
  check "csi.conf" "test -f '$CONF'"
  if (( ! bad )); then
    load_idf && ok "idf.py: $(idf.py --version 2>/dev/null)" && ok "xtensa gcc: $(xtensa-esp32-elf-gcc -dumpversion 2>/dev/null)"
  fi
  echo; info "Płytki:"; do_ports
  (( ! bad ))
}

confirm() {
  (( YES )) && return 0
  local a; read -rp "$1 [t/N] " a </dev/tty; [[ "$a" =~ ^[tTyY]$ ]]
}

# --- menu interaktywne ------------------------------------------------------
menu() {
  load_conf
  echo
  echo "${B}ESP32 CSI — wgrywanie płytek${N}   (SSID=$WIFI_SSID, kanał=$WIFI_CHANNEL, rate=$PACKET_RATE/s)"
  echo "  ${B}Płytki${N}"
  echo "  1) Wgraj ODBIORNIK  (active_ap)  — USB do komputera, zbiera CSI"
  echo "  2) Wgraj NADAJNIK   (active_sta) — może być na powerbanku"
  echo "  3) Wgraj PASYWNY    (passive)    — drugi odbiornik w układzie 1tx_2rx"
  echo "  4) Monitor portu szeregowego"
  echo "  5) Zapisz surowe CSI do pliku CSV"
  echo "  ${B}Lokalizacja${N}  (układ: ${LAYOUT#$ROOT/})"
  echo "  l) Pokaż układ płytek (layout.png)"
  echo "  r) Nagrywanie stref (dane treningowe)"
  echo "  s) Strumień na żywo przez UDP (dla programu wykrywającego)"
  echo "  a) Analiza ostatniej sesji"
  echo "  f) Porównanie filtrów (Filter Lab)"
  echo "  t) Trening modelu stref"
  echo "  m) MAPA NA ŻYWO"
  echo "  ${B}Inne${N}"
  echo "  6) Lista płytek"
  echo "  7) Skan kanałów WiFi"
  echo "  8) Wyczyść flash płytki"
  echo "  9) Sprawdź środowisko (doctor)"
  echo "  0) Wyjście"
  local c; read -rp "Wybór: " c </dev/tty
  case "$c" in
    1) confirm "Otworzyć monitor po wgraniu?" && MONITOR=1; do_flash ap ;;
    2) do_flash sta ;;
    3) confirm "Otworzyć monitor po wgraniu?" && MONITOR=1; do_flash passive ;;
    4) do_monitor ap ;;
    5) do_capture ;;
    l|L) do_layout ;;
    r|R) do_record ;;
    s|S) EXTRA=(--stream "${EXTRA[@]+"${EXTRA[@]}"}"); do_record ;;
    a|A) do_analyze ;;
    f|F) do_filters ;;
    t|T) do_train ;;
    m|M) do_live ;;
    6) do_ports ;;
    7) do_scan ;;
    8) do_erase ;;
    9) do_doctor ;;
    0|q) exit 0 ;;
    *) die "Nieznana opcja" ;;
  esac
}

usage() { awk 'NR>2 && /^# ---/{exit} NR>2' "$0" | sed 's/^# \{0,1\}//'; }

# --- parsowanie argumentów --------------------------------------------------
MONITOR=0; YES=0; OUTFILE=""; DURATION=""; EXTRA=()
CMD="${1:-menu}"; [[ $# -gt 0 ]] && shift
ROLE=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -p|--port) PORT="$2"; shift 2 ;;
    -m|--monitor) MONITOR=1; shift ;;
    -y|--yes) YES=1; shift ;;
    -o|--out) OUTFILE="$2"; shift 2 ;;
    -t|--time) DURATION="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; EXTRA=("$@"); break ;;
    -*) die "Nieznana opcja $1 (opcje dla record/analyze podaj po --)" ;;
    *) if [[ -z "$ROLE" ]]; then ROLE="$1"; else EXTRA+=("$1"); fi; shift ;;
  esac
done

need_role() { [[ -n "$ROLE" ]] || die "Podaj rolę: ap | sta | passive  (np. ./esp.sh $CMD ap)"; }

case "$CMD" in
  menu)       menu ;;
  flash)      need_role; do_flash "$ROLE" ;;
  build)      need_role; do_build "$ROLE" ;;
  monitor)    do_monitor "${ROLE:-ap}" ;;
  capture)    do_capture ;;
  record)     do_record ;;
  stream)     EXTRA=(--stream "${EXTRA[@]+"${EXTRA[@]}"}"); do_record ;;
  train)      do_train ;;
  live)       do_live ;;
  replay)     do_replay ;;
  layout)     do_layout ;;
  register)   do_register ;;
  assign)     do_assign ;;
  sim)        do_sim ;;
  pack)       do_pack ;;
  analyze)    do_analyze ;;
  filters)    do_filters ;;
  menuconfig) need_role; do_menuconfig "$ROLE" ;;
  clean)      need_role; do_clean "$ROLE" ;;
  erase)      do_erase ;;
  ports)      do_ports ;;
  scan)       do_scan ;;
  doctor)     do_doctor ;;
  -h|--help|help) usage ;;
  *) usage; die "Nieznana komenda: $CMD" ;;
esac
