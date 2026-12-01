"""Wczytywanie nagrań ESP32-CSI-Tool z esp_workshop/data i podział na łącza radiowe.

Fakty o danych (wykryte z plików, sprawdzane ponownie przy wczytywaniu):
  * rx1 = sniffer w trybie PASSIVE (20 MHz, secondary_channel=0), rx2 = AP (HT40-, secondary_channel=2).
  * Nadajnik (STA) = MAC, który dominuje w pakietach rx2. rx1 słyszy go rzadziej, za to słyszy
    też drugiego nadawcę (najczęstszy MAC w rx1 poza STA) – najpewniej beacony naszego AP.
  * Etykietą aktywności jest NAZWA FOLDERU (nazwy plików pochodzą ze starego planu nagrań).
  * W pliku zapisane jest zawsze 128 liczb = 64 podnośne LLTF (para: urojona, rzeczywista),
    także gdy kolumna `len` mówi 384 (narzędzie obcina HT-LTF).
  * Pierwsze 4 liczby (podnośne o indeksie 0 i 1) to śmieci firmware'u (pierwsza = sig_len).
"""
import csv
import glob
import os
from dataclasses import dataclass, field

import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "..", "esp_workshop", "data")

ROOMS = {"20261201_1305": "A", "20261201_1314": "A", "20261201_1318": "B", "20261201_1341": "B"}

ACTIVITIES = {
    "pusty": "pusty pokój",
    "stoi": "1 osoba stoi",
    "siedzi": "1 osoba siedzi",
    "chodzi": "1 osoba chodzi",
    "tetno": "1 osoba, podwyższone tętno i oddech",
    "dwie": "2 osoby idą",
    "trzy": "3 osoby: siedzi + stoi + chodzi",
    "wchodzi": "1 stoi, 2 kolejne wchodzą (drzwi otw./zamk. pomiędzy)",
}
ACT_ORDER = list(ACTIVITIES)
N_PEOPLE = {"pusty": 0, "stoi": 1, "siedzi": 1, "chodzi": 1, "tetno": 1, "dwie": 2, "trzy": 3, "wchodzi": 3}
N_MOVING = {"pusty": 0, "stoi": 0, "siedzi": 0, "chodzi": 1, "tetno": 0, "dwie": 2, "trzy": 1, "wchodzi": 2}
# grupa zgrubna do oceny reguł: 0 = pusto, 1 = obecność bez przemieszczania, 2 = przemieszczanie
COARSE = {"pusty": 0, "stoi": 1, "siedzi": 1, "tetno": 1, "chodzi": 2, "dwie": 2, "trzy": 2, "wchodzi": 2}
COARSE_NAMES = ["pusto", "obecność statyczna", "ruch"]

CHANNEL = 13
F_CARRIER = 2.472e9               # kanał 13
LAMBDA = 299_792_458 / F_CARRIER  # ~0.1213 m
SC_SPACING = 312.5e3              # odstęp podnośnych OFDM [Hz]
NOMINAL_RATE = 50.0               # PACKET_RATE z csi.conf

INT_COLS = ["rssi", "rate", "sig_mode", "mcs", "bandwidth", "noise_floor", "channel",
            "secondary_channel", "local_timestamp", "sig_len", "len"]


@dataclass
class Stream:
    """Pakiety jednego nadawcy odebrane przez jeden odbiornik w jednym nagraniu."""
    session: str
    room: str
    activity: str
    rx: str
    mac: str
    link: str
    t: np.ndarray            # [N] s od początku nagrania (wspólny zegar PC dla rx1 i rx2)
    csi: np.ndarray          # [N, S] zespolone CSI na ważnych podnośnych, posortowane po częstotliwości
    sc: np.ndarray           # [S] numer podnośnej (względem środka kanału 20 MHz)
    meta: dict = field(default_factory=dict)  # kolumny liczbowe [N] (rssi, noise_floor, ...)

    @property
    def n(self):
        return len(self.t)

    @property
    def amp(self):
        return np.abs(self.csi)

    @property
    def duration(self):
        return float(self.t[-1] - self.t[0]) if self.n > 1 else 0.0

    @property
    def key(self):
        return f"{self.session}/{self.activity}/{self.link}"


@dataclass
class Recording:
    session: str
    room: str
    activity: str
    files: list
    duration: float
    streams: dict            # link -> Stream
    foreign: dict            # (rx, mac) -> liczba pakietów obcych nadawców
    raw_counts: dict         # (rx, mac, sig_mode) -> liczba pakietów

    @property
    def name(self):
        return f"{self.room}:{self.session[-4:]}/{self.activity}"


def _sc_index(secondary, n_sc=64):
    """Numer podnośnej dla indeksu k w bloku LLTF (dokumentacja ESP-IDF, wifi_csi_info_t).

    secondary=0 (brak): kolejność 0..31, -32..-1.
    secondary=2 (poniżej) / 1 (powyżej): ciągły blok 64 podnośnych kanału 20 MHz, środek na k=32.
    Zwracamy numer względem środka tego kanału 20 MHz (-32..31), żeby oba odbiorniki były porównywalne.
    """
    k = np.arange(n_sc)
    if secondary == 0:
        return np.where(k < 32, k, k - 64)
    return k - 32


def _read_file(path):
    rows = []
    with open(path, newline="") as f:
        r = csv.reader(f)
        header = next(r)
        idx = {h: i for i, h in enumerate(header)}
        for row in r:
            if len(row) < len(header):
                continue
            s = row[-1].strip()
            if not (s.startswith("[") and s.endswith("]")):
                continue
            vals = s[1:-1].split()
            if len(vals) < 128:
                continue
            try:
                v = np.array(vals[:128], dtype=np.int16)
                rec = {c: int(row[idx[c]]) for c in INT_COLS}
                rec["pc_time"] = float(row[idx["pc_time"]])
            except ValueError:
                continue
            rec["mac"] = row[idx["mac"]]
            rec["role"] = row[idx["role"]]
            rec["rx"] = row[idx["rx"]]
            rec["raw"] = v
            rows.append(rec)
    return rows


def _valid_mask(raw_list, junk=2, frac=0.15):
    """Podnośne z istotną średnią amplitudą; pierwsze `junk` indeksy zawsze odrzucone."""
    raw = np.stack(raw_list).astype(np.float32)
    amp = np.hypot(raw[:, 0::2], raw[:, 1::2]).mean(axis=0)
    m = amp > frac * np.median(amp[amp > 0])
    m[:junk] = False
    return m


def load_all(data_dir=DATA_DIR, verbose=True):
    """Zwraca (recordings, info). Wszystkie łącza mają wspólną maskę podnośnych per odbiornik."""
    sessions = sorted(d for d in os.listdir(data_dir) if os.path.isdir(os.path.join(data_dir, d)))
    raw_files = {}
    for sess in sessions:
        for act_dir in sorted(glob.glob(os.path.join(data_dir, sess, "*"))):
            if not os.path.isdir(act_dir):
                continue
            act = os.path.basename(act_dir)
            files = sorted(glob.glob(os.path.join(act_dir, "*.csv")))
            if files:
                raw_files[(sess, act)] = {f: _read_file(f) for f in files}

    # analiza offline obsługuje układ z pierwszych sesji (rx1 = sniffer, rx2 = AP);
    # sesje w nowym formacie (np. RX1 = AP, RX2 = sniffer) obsługuje realtime.py
    bad = sorted({s for (s, _), fl in raw_files.items()
                  if any(r["rx"] not in ("rx1", "rx2") for rows in fl.values() for r in rows[:50])})
    if bad:
        if verbose:
            print(f"Pomijam sesje w innym układzie odbiorników: {', '.join(bad)} (użyj realtime.py replay)")
        raw_files = {k: v for k, v in raw_files.items() if k[0] not in bad}

    # --- identyfikacja nadawców
    from collections import Counter
    rx2_macs, rx1_macs = Counter(), Counter()
    for files in raw_files.values():
        for rows in files.values():
            for r in rows:
                (rx2_macs if r["rx"] == "rx2" else rx1_macs)[r["mac"]] += 1
    sta = rx2_macs.most_common(1)[0][0]
    ap = next(m for m, _ in rx1_macs.most_common() if m != sta)
    links = {("rx2", sta): "STA→rx2", ("rx1", sta): "STA→rx1", ("rx1", ap): "TX2→rx1"}

    # --- maska podnośnych per odbiornik
    masks, sc_maps, secondary = {}, {}, {}
    for rx in ("rx1", "rx2"):
        lst = [r["raw"] for files in raw_files.values() for rows in files.values() for r in rows
               if r["rx"] == rx and r["mac"] in (sta, ap)]
        sec = Counter(r["secondary_channel"] for files in raw_files.values() for rows in files.values()
                      for r in rows if r["rx"] == rx).most_common(1)[0][0]
        secondary[rx] = sec
        masks[rx] = _valid_mask(lst)
        sc_maps[rx] = _sc_index(sec)

    recordings = []
    for (sess, act), files in raw_files.items():
        all_rows = [r for rows in files.values() for r in rows]
        t0 = min(r["pc_time"] for r in all_rows)
        t1 = max(r["pc_time"] for r in all_rows)
        streams, foreign, raw_counts = {}, Counter(), Counter()
        for r in all_rows:
            raw_counts[(r["rx"], r["mac"], r["sig_mode"])] += 1
            if (r["rx"], r["mac"]) not in links:
                foreign[(r["rx"], r["mac"])] += 1
        for (rx, mac), link in links.items():
            rows = sorted((r for r in all_rows if r["rx"] == rx and r["mac"] == mac), key=lambda r: r["pc_time"])
            if len(rows) < 3:
                continue
            raw = np.stack([r["raw"] for r in rows]).astype(np.float32)
            c = (raw[:, 1::2] + 1j * raw[:, 0::2])[:, masks[rx]]   # real + j*imag
            sc = sc_maps[rx][masks[rx]]
            order = np.argsort(sc)
            meta = {k: np.array([r[k] for r in rows]) for k in INT_COLS}
            streams[link] = Stream(sess, ROOMS.get(sess, "?"), act, rx, mac, link,
                                   np.array([r["pc_time"] for r in rows]) - t0,
                                   c[:, order], sc[order], meta)
        recordings.append(Recording(sess, ROOMS.get(sess, "?"), act, list(files), t1 - t0, streams,
                                    dict(foreign), dict(raw_counts)))
    recordings.sort(key=lambda r: (r.room, r.session, ACT_ORDER.index(r.activity) if r.activity in ACT_ORDER else 99))
    info = {"sta_mac": sta, "tx2_mac": ap, "links": {v: {"rx": k[0], "mac": k[1]} for k, v in links.items()},
            "valid_subcarriers": {rx: int(m.sum()) for rx, m in masks.items()},
            "secondary_channel": secondary,
            "subcarriers": {rx: sorted(sc_maps[rx][masks[rx]].tolist()) for rx in masks}}
    if verbose:
        print(f"Wczytano {len(recordings)} nagrań z {len({r.session for r in recordings})} sesji. STA={sta}, TX2={ap}, "
              f"podnośne: rx1={info['valid_subcarriers']['rx1']}, rx2={info['valid_subcarriers']['rx2']}")
    return recordings, info
