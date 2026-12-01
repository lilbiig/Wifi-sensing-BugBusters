"""Źródła pakietów dla trybu czasu rzeczywistego.

* ReplaySource – odtwarza nagrania CSV (format `esp.sh record` stary i nowy, a także `esp.sh capture`)
  jako jeden ciągły strumień: nagrania układane chronologicznie i (domyślnie) sklejane bez przerw.
* SerialSource – czyta linie CSI_DATA z odbiorników na USB (MultiReader z esp_workshop/tools).

Oba zwracają krotki (t, Packet, etykieta_nagrania).
"""
import csv
import glob
import os
import sys
import time
from collections import namedtuple

import numpy as np

Packet = namedtuple("Packet", "t rx role mac rssi nf sec raw")
TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "esp_workshop", "tools")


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


# ------------------------------------------------------------------ porty szeregowe
class SerialSource:
    def __init__(self, port_map=None, baud=921600):
        sys.path.insert(0, os.path.abspath(TOOLS))
        from csi_common import MultiReader, list_ports
        if not port_map:
            ports = list_ports()
            if not ports:
                raise SystemExit("Nie widzę żadnego portu ESP32 (/dev/ttyUSB*, /dev/cu.usbserial*). Podaj --rx RX1=PORT.")
            port_map = {f"RX{i + 1}": p for i, p in enumerate(ports)}
        self.port_map = port_map
        self.reader = MultiReader(port_map, baud)

    def describe(self):
        return ", ".join(f"{k}={v}" for k, v in self.port_map.items())

    def __iter__(self):
        try:
            while True:
                if self.reader.errors:
                    raise SystemExit(f"Błąd portu: {self.reader.errors}")
                items = self.reader.get_all()
                if not items:
                    time.sleep(0.02)
                    yield time.time(), None, "live"      # tyknięcie zegara bez pakietu
                    continue
                for t, rx, line in items:
                    p = parse_fields(line.split(","), t, rx)
                    if p is not None:
                        yield t, p, "live"
        finally:
            self.reader.stop()
