"""Źródła pakietów dla trybu czasu rzeczywistego.

* ReplaySource – odtwarza nagrania CSV (format `esp.sh record` stary i nowy, a także `esp.sh capture`)
  jako jeden ciągły strumień: nagrania układane chronologicznie i (domyślnie) sklejane bez przerw.
* UdpSource – odbiera strumień UDP z `./esp.sh stream` (esp_workshop), czyli dane na żywo.

Oba zwracają krotki (t, Packet, etykieta_nagrania).
"""
import csv
import glob
import os
import time
from collections import namedtuple

import numpy as np

Packet = namedtuple("Packet", "t rx role mac rssi nf sec raw")


def parse_fields(f, t, rx):
    """f = pola linii CSI_DATA (od 'CSI_DATA' do tablicy). Zwraca Packet albo None."""
    if len(f) < 26 or f[0] != "CSI_DATA":
        return None
    arr = f[-1].strip()
    if not (arr.startswith("[") and arr.endswith("]")):
        return None
    v = arr[1:-1].split()
    if len(v) < 128:
        return None
    try:
        return Packet(t, rx, f[1].upper(), f[2].upper(), int(f[3]), int(f[14]), int(f[17]),
                      np.array(v[:128], dtype=np.int16))
    except ValueError:
        return None


# ------------------------------------------------------------------ odtwarzanie
def _csv_files(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += sorted(glob.glob(os.path.join(p, "**", "*.csv"), recursive=True))
        elif p.endswith(".csv"):
            out.append(p)
    return [f for f in out if os.path.basename(f) not in ("labels.csv",)]


def _load_file(path):
    pkts, label = [], None
    with open(path, newline="") as fh:
        r = csv.reader(fh)
        header = next(r, None)
        if not header or "pc_time" not in header or "type" not in header:
            return None, []
        i_t, i_type = header.index("pc_time"), header.index("type")
        i_rx = header.index("rx") if "rx" in header else None
        # etykieta: nazwa folderu (nazwy plików/kolumna label bywają nieaktualne), dla capture – nazwa pliku
        label = os.path.basename(os.path.dirname(path)) if "label" in header else os.path.splitext(os.path.basename(path))[0]
        rx_default = os.path.splitext(os.path.basename(path))[0]
        for row in r:
            if len(row) <= i_type + 25:
                continue
            try:
                t = float(row[i_t])
            except ValueError:
                continue
            p = parse_fields(row[i_type:], t, row[i_rx] if i_rx is not None else rx_default)
            if p is not None:
                pkts.append(p)
    return label, pkts


def load_recordings(paths, order="time"):
    """Grupuje pliki nakładające się w czasie (np. rx1 + rx2 tego samego nagrania) w jedno nagranie."""
    items = []
    for i, f in enumerate(_csv_files(paths)):
        label, pk = _load_file(f)
        if pk:
            pk.sort(key=lambda p: p.t)
            items.append({"files": [f], "label": label, "t0": pk[0].t, "t1": pk[-1].t, "pkts": pk, "idx": i})
    items.sort(key=lambda x: x["t0"] if order == "time" else x["idx"])
    recs = []
    for it in items:
        last = recs[-1] if recs else None
        if last and last["label"] == it["label"] and it["t0"] < last["t1"] + 1.0 and it["t1"] > last["t0"] - 1.0:
            last["files"] += it["files"]
            last["pkts"] = sorted(last["pkts"] + it["pkts"], key=lambda p: p.t)
            last["t0"], last["t1"] = min(last["t0"], it["t0"]), max(last["t1"], it["t1"])
        else:
            recs.append(it)
    for r in recs:
        sess = os.path.basename(os.path.dirname(os.path.dirname(r["files"][0])))
        r["name"] = f"{sess}/{r['label']}" + (f"#{os.path.splitext(os.path.basename(r['files'][0]))[0][-2:]}"
                                               if len(r["files"]) == 1 and "_" in os.path.basename(r["files"][0]) else "")
    return recs


class ReplaySource:
    def __init__(self, paths, speed=1.0, order="time", keep_gaps=False, gap_s=0.05):
        self.recs = load_recordings(paths, order)
        if not self.recs:
            raise SystemExit(f"Brak nagrań CSI w: {paths}")
        self.speed, self.keep_gaps, self.gap_s = speed, keep_gaps, gap_s
        self.timeline = []          # (t_start, t_end, name) po przesunięciu
        off, prev_end = 0.0, None
        for r in self.recs:
            if not self.keep_gaps and prev_end is not None:
                off = prev_end + gap_s - r["t0"]
            r["offset"] = off if not self.keep_gaps else 0.0
            prev_end = r["t1"] + r["offset"]
            self.timeline.append((r["t0"] + r["offset"], prev_end, r["name"]))

    def describe(self):
        tot = sum(r["t1"] - r["t0"] for r in self.recs)
        return f"{len(self.recs)} nagrań, {tot:.0f} s danych" + ("" if self.keep_gaps else " (sklejone bez przerw)")

    def __iter__(self):
        wall0 = t0 = None
        for r in self.recs:
            for p in r["pkts"]:
                t = p.t + r["offset"]
                if self.speed > 0:
                    if wall0 is None:
                        wall0, t0 = time.time(), t
                    lag = (t - t0) / self.speed - (time.time() - wall0)
                    if lag > 0:
                        time.sleep(lag)
                yield t, p._replace(t=t), r["name"]


# ------------------------------------------------------------------ strumień UDP z esp_workshop
class UdpSource:
    """Odbiór strumienia z `./esp.sh stream` (esp_workshop/STREAM_PROTOCOL.md).

    Jeden datagram = jedna linia CSV z 32 kolumnami (jak w plikach nagrań, bez nagłówka).
    Domyślnie RX1 -> 127.0.0.1:5001, RX2 -> 127.0.0.1:5002. Czas pakietu = kolumna pc_time.
    """

    def __init__(self, ports=None, host="127.0.0.1"):
        import socket
        self.ports = ports or {"RX1": 5001, "RX2": 5002}
        self.host = host
        self.socks = {}
        for rx, port in self.ports.items():
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
            try:
                sk.bind((host, port))
            except OSError as e:
                raise SystemExit(f"Nie mogę nasłuchiwać na {host}:{port} ({e}). Czy inny program używa tego portu?")
            sk.setblocking(False)
            self.socks[sk] = rx
        self.count = {rx: 0 for rx in self.ports}       # poprawne pakiety per odbiornik
        self.bad = 0                                      # odrzucone linie
        self.last = {}                                    # rx -> czas ostatniego pakietu (zegar lokalny)
        self.last_fields = None                           # pola ostatniego poprawnego pakietu (do nagrywania CSV)

    def describe(self):
        return ", ".join(f"{rx}=udp://{self.host}:{p}" for rx, p in self.ports.items())

    def __iter__(self):
        import select
        try:
            while True:
                ready, _, _ = select.select(list(self.socks), [], [], 0.1)
                if not ready:
                    yield time.time(), None, "live"       # tyknięcie zegara bez pakietu
                    continue
                for sk in ready:
                    while True:
                        try:
                            data = sk.recv(65535)
                        except BlockingIOError:
                            break
                        f = data.decode("ascii", errors="replace").rstrip().split(",")
                        p = None
                        if len(f) == 32 and f[6] == "CSI_DATA":
                            try:
                                p = parse_fields(f[6:], float(f[0]), f[4] or self.socks[sk])
                            except ValueError:
                                p = None
                        if p is None:
                            self.bad += 1
                            continue
                        self.count[self.socks[sk]] = self.count.get(self.socks[sk], 0) + 1
                        self.last[self.socks[sk]] = time.time()
                        self.last_fields = f
                        yield p.t, p, "live"
        finally:
            for sk in self.socks:
                sk.close()


def parse_ports(spec, base=5001, rx_ids=("RX1", "RX2")):
    """'RX1=5001,RX2=5002' albo kolejne porty od base (tak jak --stream-port w esp_workshop)."""
    out = {rx: base + i for i, rx in enumerate(rx_ids)}
    for item in filter(None, (spec or "").split(",")):
        rx, port = item.split("=", 1)
        out[rx.strip()] = int(port)
    return out
