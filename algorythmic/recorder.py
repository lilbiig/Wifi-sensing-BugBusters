"""Nagrywanie danych z odbiorników do CSV razem z flagami silnika (scan.py / realtime.py live: --nagraj).

Format: kolumny nagrań esp_workshop (pc_time,label,person,rep,rx,link, type…CSI_DATA – 32 kolumny jak w strumieniu
UDP), a przed kolumną `type` – decyzja silnika obowiązująca w chwili pakietu:

    decyzja_t      czas decyzji (epoch), z której pochodzą flagi (silnik decyduje co 1 s)
    tryb           tryb podstawy / etap kalibracji (np. "kalibracja pustej sali", "kalibracja z osobą", "pusty pokój")
    nikogo_nie_ma … wzmozony_ruch   flagi 0/1 (puste w czasie rozpoznawania łączy i kalibracji)
    zdarzenia      zdarzenia z tej decyzji (np. weszla_jedna_osoba) i odbicia karty w panelu (karta, karta:<id>),
                   wpisane tylko przy pierwszym pakiecie po decyzji
    anomalie       klucze aktywnych anomalii (rozdzielone ';')
    energia_6s, ruch_4s, zmiana_kanalu   główne cechy decyzji (energia / pusta sala, udział aktywnych ramek, zmiana profilu / szum)

Plik czyta bez zmian rt_sources.ReplaySource (kolumny pc_time, rx, type), więc nagranie można odtworzyć:
    .venv/bin/python realtime.py report output/nagranie_<data>.csv
Flagi odpowiadają decyzji sprzed pakietu (opóźnienie decyzji ~1–2 s względem zdarzenia w sali).
"""
import csv
import os

ESP_HEAD = ["pc_time", "label", "person", "rep", "rx", "link"]
CSI_HEAD = ["type", "role", "mac", "rssi", "rate", "sig_mode", "mcs", "bandwidth", "smoothing", "not_sounding",
            "aggregation", "stbc", "fec_coding", "sgi", "noise_floor", "ampdu_cnt", "channel", "secondary_channel",
            "local_timestamp", "ant", "sig_len", "rx_state", "real_time_set", "real_timestamp", "len", "CSI_DATA"]
FLAGS = ["nikogo_nie_ma", "ktos_jest", "ktos_idzie", "wiecej_niz_jedna_osoba", "idzie_wiecej_niz_jedna", "wzmozony_ruch"]
FEATS = [("energia_6s", "energy_ratio_6s"), ("ruch_4s", "active_fraction"), ("zmiana_kanalu", "dev_ratio")]
DEC_HEAD = ["decyzja_t", "tryb"] + FLAGS + ["zdarzenia", "anomalie"] + [k for k, _ in FEATS]


class CsvRecorder:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.fh = open(path, "w", newline="")
        self.w = csv.writer(self.fh)
        self.w.writerow(ESP_HEAD + DEC_HEAD + CSI_HEAD)
        self.dec = [""] * len(DEC_HEAD)
        self.events = ""
        self.rows = 0

    def decision(self, out):
        """Wynik Engine.step – obowiązuje dla kolejnych pakietów aż do następnej decyzji."""
        mode = (out.get("mode") or "").split(",")[0]
        F, f = out.get("flags") or {}, out.get("features") or {}
        decided = "ktos_jest" in F and not mode.startswith(("kalibracja", "identyfikacja"))
        self.events = ";".join(e["event"] for e in out.get("events", []))
        self.dec = ([f"{out['t']:.3f}", mode] + [int(bool(F.get(k))) if decided else "" for k in FLAGS]
                    + [None, ";".join(out.get("anomaly_keys", []))]
                    + ["" if f.get(src) is None else f[src] for _, src in FEATS])

    def mark(self, event):
        """Zdarzenie spoza silnika (np. odbicie karty w panelu) – trafia do kolumny `zdarzenia` najbliższego pakietu."""
        self.events = ";".join(x for x in (self.events, event) if x)

    def packet(self, fields):
        """fields: 32 pola linii strumienia (jak wiersz pliku nagrania esp_workshop)."""
        if not fields or len(fields) != 32:
            return
        dec = list(self.dec)
        dec[DEC_HEAD.index("zdarzenia")] = self.events
        self.events = ""
        self.w.writerow(fields[:6] + dec + fields[6:])
        self.rows += 1
        if self.rows % 500 == 0:
            self.fh.flush()

    def close(self):
        if not self.fh.closed:
            self.fh.close()
