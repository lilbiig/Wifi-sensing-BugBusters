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
#   ./esp.sh record   [-p PORT] [-- opcje]  sesja nagrań z etykietami (siedzi/stoi/skacze…)
#   ./esp.sh analyze  data/<sesja> [-- opcje]  wykresy + dataset.npz do ML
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
    [[ "$role" == "sta" ]] && echo "CONFIG_PACKET_RATE=$PACKET_RATE"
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

do_build() {
  local dir; dir="$(role_dir "$1")"
  load_conf; load_idf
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
  for p in /dev/cu.usbserial* /dev/cu.SLAB_USBtoUART* /dev/cu.wchusbserial* /dev/cu.usbmodem* /dev/ttyUSB* /dev/ttyACM*; do
    [[ -e "$p" ]] && echo "$p"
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

do_record() {
  load_conf; load_idf; choose_port; port_busy_check
  WIFI_CHANNEL="$WIFI_CHANNEL" PACKET_RATE="$PACKET_RATE" WIFI_SSID="$WIFI_SSID" \
    python "$ROOT/tools/csi_record.py" -p "$PORT" -b "$CONSOLE_BAUD" --data "$ROOT/data" "${EXTRA[@]+"${EXTRA[@]}"}"
}

do_analyze() {
  local sess="${ROLE:-}"
  if [[ -z "$sess" ]]; then
    sess="$(ls -td "$ROOT"/data/*/ 2>/dev/null | head -1)"
    [[ -n "$sess" ]] || die "Brak sesji w data/ — najpierw ./esp.sh record"
    info "Ostatnia sesja: $sess"
  fi
  local py="$ROOT/.venv/bin/python"
  if ! "$py" -c "import numpy, matplotlib" >/dev/null 2>&1; then
    info "Tworzę .venv do analizy (numpy, pandas, matplotlib)"
    rm -rf "$ROOT/.venv"
    python3.12 -m venv "$ROOT/.venv" 2>/dev/null || python3 -m venv "$ROOT/.venv"
    "$ROOT/.venv/bin/pip" install -q numpy pandas matplotlib pyserial
  fi
  "$py" "$ROOT/tools/csi_dataset.py" "$sess" "${EXTRA[@]+"${EXTRA[@]}"}"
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
  echo "  1) Wgraj ODBIORNIK  (active_ap)  — podłączony do komputera, zbiera CSI"
  echo "  2) Wgraj NADAJNIK   (active_sta) — może być na powerbanku"
  echo "  3) Wgraj PASYWNY    (passive)"
  echo "  4) Monitor portu szeregowego"
  echo "  5) Zapisz CSI do pliku CSV"
  echo "  r) NAGRYWANIE SESJI z etykietami (siedzi/stoi/skacze/biega…)"
  echo "  a) Analiza ostatniej sesji (wykresy + dataset.npz)"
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
    r|R) do_record ;;
    a|A) do_analyze ;;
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
    *) ROLE="$1"; shift ;;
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
  pack)       do_pack ;;
  analyze)    do_analyze ;;
  menuconfig) need_role; do_menuconfig "$ROLE" ;;
  clean)      need_role; do_clean "$ROLE" ;;
  erase)      do_erase ;;
  ports)      do_ports ;;
  scan)       do_scan ;;
  doctor)     do_doctor ;;
  -h|--help|help) usage ;;
  *) usage; die "Nieznana komenda: $CMD" ;;
esac
