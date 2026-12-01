"""Wspólne elementy: układ pomieszczenia (layout.json), łącza TX>RX, odczyt wielu portów,
parsowanie linii CSI_DATA, identyfikacja płytek po MAC.

Pojęcia:
  węzeł (node)  – płytka ESP32 z pozycją (x, y) w metrach i rolą: ap / passive (odbiorniki), sta (nadajnik)
  łącze (link)  – para nadajnik>odbiornik, np. "TX1>RX1". CSI mierzy się NA ŁĄCZU: człowiek
                  w pobliżu linii TX–RX zaburza sygnał najmocniej. Lokalizacja = które łącza
                  i jak mocno są zaburzone.
"""
import glob
import json
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time

RX_ROLES = ("ap", "passive")
TX_ROLES = ("sta",)
ARR_RE = re.compile(r"\[([^\]]*)\]")
CSI_HEADER = ("type,role,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,"
              "aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,secondary_channel,"
              "local_timestamp,ant,sig_len,rx_state,real_time_set,real_timestamp,len,CSI_DATA")


# ------------------------------------------------------------------ layout
def load_layout(path):
    with open(path) as f:
        lay = json.load(f)
    return prepare_layout(lay, path)


def prepare_layout(lay, path=None):
    """Walidacja + strefy dla układu wczytanego z pliku albo z kopii w session.json."""
    lay = dict(lay)
    lay["nodes"] = [dict(n) for n in lay["nodes"]]
    lay["_path"] = path
    ids = [n["id"] for n in lay["nodes"]]
    if len(ids) != len(set(ids)):
        raise SystemExit(f"{path}: powtórzone id węzłów")
    for n in lay["nodes"]:
        if n["role"] not in RX_ROLES + TX_ROLES:
            raise SystemExit(f"{path}: nieznana rola {n['role']} (ap/passive/sta)")
        if n.get("mac"):
            n["mac"] = n["mac"].upper()
    lay.setdefault("live", {})
    lay["zones_list"] = zones_of(lay)
    return lay


def save_layout(lay):
    out = {k: v for k, v in lay.items() if not k.startswith("_") or k == "_opis"}
    out.pop("zones_list", None)
    with open(lay["_path"], "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")


def zones_of(lay):
    """Lista stref [{id, x0, y0, x1, y1}]. 'grid' -> A1, B1, ... (kolumny literami, wiersze cyframi)."""
    z = lay.get("zones", {})
    if isinstance(z, list):
        return z
    g = z.get("grid", {"cols": 3, "rows": 2})
    W, H = lay["room"]["width_m"], lay["room"]["height_m"]
    cw, rh = W / g["cols"], H / g["rows"]
    return [{"id": f"{chr(65 + c)}{r + 1}", "x0": c * cw, "y0": r * rh, "x1": (c + 1) * cw, "y1": (r + 1) * rh}
            for r in range(g["rows"]) for c in range(g["cols"])]


def receivers(lay):
    return [n for n in lay["nodes"] if n["role"] in RX_ROLES]


def transmitters(lay):
    return [n for n in lay["nodes"] if n["role"] in TX_ROLES]


def node(lay, nid):
    return next(n for n in lay["nodes"] if n["id"] == nid)


def links(lay):
    """Łącza z układu: każdy nadajnik do każdego odbiornika."""
    return [f"{t['id']}>{r['id']}" for r in receivers(lay) for t in transmitters(lay)]


def mac_map(lay):
    return {n["mac"]: n["id"] for n in lay["nodes"] if n.get("mac")}


def link_id(lay_macs, mac, rx):
    """Nazwa łącza dla pakietu od `mac` odebranego przez `rx`. Nieznany MAC -> 'MAC>RX'."""
    return f"{lay_macs.get(mac, mac)}>{rx}"


# ------------------------------------------------------------------ parsowanie
def parse_amp(line, n_vals=128):
    """Amplitudy 64 podnośnych z linii CSI_DATA (pary urojona, rzeczywista)."""
    # sklejone/uszkodzone linie z portu szeregowego (np. dwa CSI_DATA w jednej) -> pomiń
    if line.count("CSI_DATA") != 1:
        return None
    m = ARR_RE.search(line)
    if not m:
        return None
    v = m.group(1).split()
    if len(v) < n_vals:
        return None
    try:
        v = [int(x) for x in v[:n_vals]]
    except ValueError:
        return None
    return [math.hypot(v[i], v[i + 1]) for i in range(0, n_vals, 2)]


def line_mac(line):
    p = line.split(",", 4)
    return p[2].upper() if len(p) > 3 else None


def line_rssi(line):
    try:
        return int(line.split(",", 4)[3])
    except (IndexError, ValueError):
        return None


# ------------------------------------------------------------------ porty
def list_ports():
    pats = ["/dev/cu.usbserial*", "/dev/cu.SLAB_USBtoUART*", "/dev/cu.wchusbserial*",
            "/dev/cu.usbmodem*", "/dev/ttyUSB*", "/dev/ttyACM*"]
    ports = sorted(p for pat in pats for p in glob.glob(pat))
    # macOS z zainstalowanym sterownikiem Silicon Labs pokazuje tę samą płytkę dwa razy
    # (cu.SLAB_USBtoUART* i cu.usbserial-*) — zostaw jeden zestaw
    if any("usbserial" in p for p in ports):
        ports = [p for p in ports if "SLAB_USBtoUART" not in p]
    return ports


def read_mac(port, timeout=20):
    """MAC płytki przez esptool (resetuje płytkę na ~1 s). Zwraca 'AA:BB:..' albo None."""
    try:
        out = subprocess.run([sys.executable, "-m", "esptool", "--chip", "esp32", "-p", port, "read_mac"],
                             capture_output=True, text=True, timeout=timeout).stdout
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    m = re.search(r"MAC:\s*([0-9a-fA-F:]{17})", out)
    return m.group(1).upper() if m else None


def resolve_receivers(lay, cli=None, interactive=True, identify=True):
    """Ustala port każdego odbiornika. Kolejność: --rx RX1=PORT, MAC (esptool), pytanie."""
    cli = dict(cli or {})
    rxs = [n["id"] for n in receivers(lay)]
    out = {r: cli[r] for r in rxs if r in cli}
    free = [p for p in list_ports() if p not in out.values()]
    todo = [r for r in rxs if r not in out]
    if not todo:
        return out
    if len(todo) == 1 and len(free) == 1:
        out[todo[0]] = free[0]
        return out
    if identify and any(node(lay, r).get("mac") for r in todo) and free:
        print("Rozpoznaję odbiorniki po MAC (płytki zrestartują się)…")
        by_mac = {node(lay, r)["mac"]: r for r in todo if node(lay, r).get("mac")}
        for p in list(free):
            m = read_mac(p)
            if m in by_mac:
                out[by_mac[m]] = p
                free.remove(p)
                print(f"  {p} -> {by_mac[m]} ({m})")
        todo = [r for r in rxs if r not in out]
        # read_mac restartuje płytki: AP musi wstać, a nadajnik ponownie się z nim połączyć
        print("Czekam 8 s, aż odbiorniki wystartują i nadajnik(i) połączą się z AP…")
        time.sleep(8)
    for r in todo:
        if not free:
            raise SystemExit(f"Brak portu dla odbiornika {r}. Podłącz płytkę albo podaj --rx {r}=PORT.")
        if len(free) == 1 or not interactive:
            out[r] = free.pop(0)
            continue
        print(f"Który port to odbiornik {r}?  (podpowiedź: ./esp.sh register zapisuje MAC i potem rozpoznaje sam)")
        for i, p in enumerate(free, 1):
            print(f"  {i}) {p}")
        k = input("Numer [1]: ").strip() or "1"
        out[r] = free.pop(int(k) - 1)
    return out


class MultiReader:
    """Wątek na każdy port. Kolejka: (czas_pc, rx_id, linia CSI_DATA)."""

    def __init__(self, port_map, baud):
        import serial
        self.q = queue.Queue()
        self.errors = {}
        self.running = True
        self.sers = {}
        for rx, port in port_map.items():
            s = serial.Serial()
            s.port, s.baudrate, s.timeout = port, baud, 0.5
            s.dtr = s.rts = False  # bez resetu płytki
            s.open()
            self.sers[rx] = s
        self.threads = [threading.Thread(target=self._run, args=(rx, s), daemon=True) for rx, s in self.sers.items()]
        for t in self.threads:
            t.start()

    def _run(self, rx, ser):
        while self.running:
            try:
                raw = ser.readline()
            except Exception as e:
                self.errors[rx] = e
                return
            if raw.startswith(b"CSI_DATA"):
                self.q.put((time.time(), rx, raw.decode("ascii", errors="replace").strip()))

    def get_all(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def stop(self):
        self.running = False
        for s in self.sers.values():
            try:
                s.close()
            except Exception:
                pass


LEGACY_RATE_MBPS = {11: 6, 15: 9, 10: 12, 14: 18, 9: 24, 13: 36, 8: 48, 12: 54}


def phy_name(sig_mode, rate, mcs):
    """Opis prędkości ramki z pól CSI_DATA (sig_mode, rate, mcs)."""
    if sig_mode == 0:
        return f"{LEGACY_RATE_MBPS.get(rate, '?')} Mb/s (11g)" if rate in LEGACY_RATE_MBPS else f"11b/kod {rate}"
    return f"MCS{mcs} (11n)"


def survey(reader, seconds=3.0):
    """Zlicza pakiety per (rx, mac) przez `seconds`. Zwraca {(rx, mac): pkt/s}.
    Najczęstsza prędkość nadawania per (rx, mac) trafia do survey.phy."""
    reader.get_all()
    time.sleep(seconds)
    c, phy = {}, {}
    for _, rx, line in reader.get_all():
        k = (rx, line_mac(line))
        c[k] = c.get(k, 0) + 1
        p = line.split(",")
        try:
            name = phy_name(int(p[5]), int(p[4]), int(p[6]))
            phy.setdefault(k, {}).setdefault(name, 0)
            phy[k][name] += 1
        except (IndexError, ValueError):
            pass
    survey.phy = {k: max(v, key=v.get) for k, v in phy.items()}
    return {k: v / seconds for k, v in c.items()}


def default_layout_path():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, os.environ.get("LAYOUT", "layout.json"))
