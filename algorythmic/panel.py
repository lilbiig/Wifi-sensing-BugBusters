"""Panel alarmowy w przeglądarce: scenariusze bezpieczeństwa na bazie flag silnika CSI.

Uruchamiany przez `scan.py --panel` albo `realtime.py live|replay --panel`. Strona (web/panel.html) pokazuje obraz
z kamery laptopa w blokach (po jednym na scenariusz), stan każdego bloku, flagi i dziennik alarmów.

Scenariusze (bloki):
    wejscie_karta     ALARM: w ciągu `okno_s` od odbicia karty pojawiło się więcej niż jedna osoba w ruchu
                      (opcjonalnie także: wejście do pustej sali bez karty)
    zadymienie        ALARM: dym włączony i ktoś jest w sali (CSI działa bez widoczności)
    strefa_zamknieta  ALARM: strefa zamknięta (przełącznik albo godziny) i ktoś jest w sali
    wzmozony_ruch     ALARM: flaga wzmożonego ruchu
    anomalie          ALARM: nowa anomalia (skok kanału, brak danych, zmiana otoczenia, …)

API (JSON): GET /api/stan · POST /api/karta · POST /api/dym?stan=1|0 · POST /api/strefa?stan=1|0|auto
            POST /api/potwierdz?blok=<blok|wszystkie> · POST /api/bez_karty?stan=1|0
Mapa stref (kamera K6): GET /api/zdarzenia · GET /zdarzenia/<nazwa>/<strefy.json|kamera.webm>
            POST /api/nagrywanie/start?calib=10 · POST /api/nagrywanie/stop?nazwa=..  (treść = wideo webm)
"""
import json
import os
import time
import re
import threading
import urllib.parse
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import rt_engine as E

ROOT = os.path.dirname(os.path.abspath(__file__))
WARMUP = ("identyfikacja łączy", "kalibracja")
FLAG_NAMES = {"nikogo_nie_ma": "nikogo nie ma", "ktos_jest": "ktoś jest", "wiecej_niz_jedna_osoba": "więcej niż 1 osoba",
              "ktos_idzie": "ktoś idzie", "idzie_wiecej_niz_jedna": "idzie więcej niż 1", "wzmozony_ruch": "wzmożony ruch"}
EVENT_NAMES = {"weszla_jedna_osoba": "weszła jedna osoba", "weszlo_wiecej_niz_jedna": "weszło więcej niż jedna osoba",
               "wszyscy_wyszli": "wszyscy wyszli", "ruch_po_bezruchu": "ruch po bezruchu"}
BLOCKS = {
    "wejscie_karta": ("Wejście na kartę", "Więcej niż jedna osoba po jednym odbiciu karty"),
    "zadymienie": ("Pomieszczenie zadymione", "Osoby w sali podczas zadymienia"),
    "strefa_zamknieta": ("Strefa zamknięta", "Obecność w strefie zamkniętej godzinowo"),
    "wzmozony_ruch": ("Wzmożony ruch", "Bieg, szarpanina, gwałtowny ruch"),
    "anomalie": ("Anomalie", "Niezidentyfikowane zmiany sygnału i awarie"),
    "kontrolna": ("Kamera kontrolna", "Podgląd bez detekcji"),
    "mapa_stref": ("Mapa stref (esp_workshop)", "Kamera + heatmapa sali z sektorami (nagrane zdarzenia)"),
}
ROOMS = {"wejscie_karta": "Hol wejściowy", "zadymienie": "Magazyn", "strefa_zamknieta": "Serwerownia",
         "wzmozony_ruch": "Open space", "anomalie": "Laboratorium", "kontrolna": "Korytarz",
         "mapa_stref": "Sala konferencyjna"}
LEVEL = {"wzmozony_ruch": "OSTRZEŻENIE", "anomalie": "OSTRZEŻENIE"}     # pozostałe: ALARM
ACTIVE = ("ALARM", "OSTRZEŻENIE")


def in_hours(ts, ranges):
    """Czy chwila ts mieści się w którymś zakresie 'HH:MM-HH:MM' (zakres może przechodzić przez północ)."""
    d = datetime.fromtimestamp(ts)
    m = d.hour * 60 + d.minute
    for r in ranges:
        a, b = r.split("-")
        a, b = int(a[:2]) * 60 + int(a[3:5]), int(b[:2]) * 60 + int(b[3:5])
        if (a <= m < b) if a <= b else (m >= a or m < b):
            return True
    return False


class Panel:
    def __init__(self, port=8000, host="127.0.0.1", card_window=15.0, hold_s=20.0, closed_hours=None, open_browser=True):
        self.lock = threading.Lock()
        self.card_window, self.hold_s = card_window, hold_s
        self.closed_hours = closed_hours or []
        self.smoke, self.zone_manual, self.no_card_alarm = False, None, False   # zone_manual: None = wg godzin
        self.pending_cards, self.cards = deque(), deque(maxlen=20)              # [t, użyta]
        self.blocks = {k: {"status": "czuwanie", "detail": "", "alarm_since": None, "until": None, "latched": False,
                           "wyciszony": False} for k in BLOCKS}
        self.log = deque(maxlen=60)
        self.prev = {}
        self.active_anoms = set()
        self.rates, self.prev_counts = {}, {}
        self.view = {"mode": "czekam na dane"}
        self.rec = None                     # nagrywane zdarzenie: {nazwa, t_start, t_wall, calib_s, rows}
        self.last_pkt = None
        self.building = {}                  # nazwa -> "przeliczam" / "błąd: ..."
        threading.Thread(target=self._prepare_demo, daemon=True).start()
        self.address = f"http://{host}:{port}"
        self.server = ThreadingHTTPServer((host, int(port)), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if open_browser:
            threading.Timer(0.5, lambda: webbrowser.open(self.address)).start()

    # -------------------------------------------------------------- mapa stref: zdarzenia
    def _prepare_demo(self):
        import zones
        name = f"demo_{zones.DEMO_SESSION}"
        if os.path.exists(os.path.join(zones.EVENTS, name, "strefy.json")):
            return
        self.building[name] = "przygotowuję model i demo (ok. 1 min)"
        try:
            zones.build_demo()
            self.building.pop(name, None)
        except BaseException as e:            # brak danych / modelu – panel działa dalej
            self.building[name] = f"błąd: {e}"

    def packet(self, p):
        """Pakiet z silnika -> zapis do nagrywanego zdarzenia (format linii zgodny z esp_workshop)."""
        self.last_pkt = p.t
        r = self.rec
        if r is not None:
            r["rows"].append((p.t, p.rx, f"CSI_DATA,{p.role},{p.mac},{p.rssi},[{' '.join(map(str, p.raw.tolist()))} ]"))

    def _start_recording(self, calib_s):
        name = datetime.now().strftime("zdarzenie_%Y%m%d_%H%M%S")
        # początek = czas strumienia (przy odtwarzaniu pliku to czas z nagrania, na żywo ≈ zegar komputera)
        t0 = self.last_pkt if self.last_pkt is not None else time.time()
        self.rec = {"nazwa": name, "t_start": t0, "t_wall": time.time(), "calib_s": calib_s, "rows": []}
        self._log(None, "kontrolna", f"nagrywanie zdarzenia {name} (pierwsze {calib_s:.0f} s: pusta sala)", "info")
        return name

    def _stop_recording(self, name, video):
        import zones
        r, self.rec = self.rec, None
        if not r or r["nazwa"] != name:
            return False
        d = os.path.join(zones.EVENTS, name)
        os.makedirs(d, exist_ok=True)
        if video:
            with open(os.path.join(d, "kamera.webm"), "wb") as fh:
                fh.write(video)
        with open(os.path.join(d, "csi.csv"), "w") as fh:
            fh.write("pc_time,rx,line\n")
            for t, rx, line in r["rows"]:
                fh.write(f'{t:.6f},{rx},"{line}"\n')
        meta = {"nazwa": name, "t_start": r["t_start"], "calib_s": r["calib_s"], "pakiety": len(r["rows"]),
                "czas_s": round(time.time() - r["t_wall"], 1), "opis": "nagranie z panelu"}
        with open(os.path.join(d, "meta.json"), "w") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=1)
        self.building[name] = "przeliczam mapę stref"
        self._log(None, "kontrolna", f"zapisano zdarzenie {name}: {len(r['rows'])} pakietów CSI, wideo {len(video) // 1024} kB", "info")

        def work():
            try:
                zones.build_event(d)
                self.building.pop(name, None)
            except BaseException as e:
                self.building[name] = f"błąd: {e}"
                meta["blad"] = str(e)
                with open(os.path.join(d, "meta.json"), "w") as fh:
                    json.dump(meta, fh, ensure_ascii=False, indent=1)
        threading.Thread(target=work, daemon=True).start()
        return True

    def events(self):
        import zones
        ev = zones.list_events() if os.path.isdir(zones.EVENTS) else []
        names = {e["nazwa"] for e in ev}
        ev += [{"nazwa": n, "gotowe": False, "wideo": False, "opis": ""} for n in self.building if n not in names]
        for e in ev:
            e["stan"] = self.building.get(e["nazwa"], "gotowe" if e["gotowe"] else e.get("blad") or "brak mapy")
        return ev

    def describe(self):
        return f"panel alarmowy: {self.address}"

    # -------------------------------------------------------------- HTTP
    def _handler(self):
        panel = self
        page = os.path.join(ROOT, "web", "panel.html")

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, obj, code=200):
                self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8")

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                if u.path in ("/", "/index.html"):
                    with open(page, "rb") as fh:
                        return self._send(200, fh.read(), "text/html; charset=utf-8")
                if u.path == "/api/stan":
                    return self._json(panel.snapshot())
                if u.path == "/api/zdarzenia":
                    return self._json(panel.events())
                if u.path.startswith("/zdarzenia/"):
                    import zones
                    parts = u.path.split("/")
                    if len(parts) == 4 and parts[3] in ("strefy.json", "kamera.webm") and re.fullmatch(r"[\w.-]+", parts[2]):
                        f = os.path.join(zones.EVENTS, parts[2], parts[3])
                        if os.path.exists(f):
                            with open(f, "rb") as fh:
                                return self._send(200, fh.read(), "application/json" if f.endswith(".json") else "video/webm")
                return self._json({"blad": "nie ma takiej strony"}, 404)

            def do_POST(self):
                u = urllib.parse.urlparse(self.path)
                q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
                on = q.get("stan", "1") not in ("0", "false", "off")
                if u.path == "/api/nagrywanie/start":
                    return self._json({"ok": True, "nazwa": panel._start_recording(float(q.get("calib", 10)))})
                if u.path == "/api/nagrywanie/stop":
                    n = int(self.headers.get("Content-Length") or 0)
                    video = self.rfile.read(n) if n else b""
                    return self._json({"ok": panel._stop_recording(q.get("nazwa", ""), video)})
                with panel.lock:
                    if u.path == "/api/karta":
                        panel.pending_cards.append(q.get("id", ""))
                    elif u.path == "/api/dym":
                        panel.smoke = on
                        panel._log(None, "zadymienie", f"dym {'WŁĄCZONY' if on else 'wyłączony'} (operator)", "info")
                    elif u.path == "/api/strefa":
                        panel.zone_manual = None if q.get("stan") == "auto" else on
                        panel._log(None, "strefa_zamknieta", "strefa " + ("wg godzin" if panel.zone_manual is None else
                                   "ZAMKNIĘTA" if on else "otwarta") + " (operator)", "info")
                    elif u.path == "/api/bez_karty":
                        panel.no_card_alarm = on
                    elif u.path == "/api/potwierdz":
                        for k in (BLOCKS if q.get("blok", "wszystkie") == "wszystkie" else [q.get("blok")]):
                            if k in panel.blocks:
                                panel._clear(k, by_user=True)
                    else:
                        return self._json({"blad": "nieznana akcja"}, 404)
                return self._json({"ok": True})

        return H

    # -------------------------------------------------------------- logika alarmów
    def _log(self, t, block, text, level="alarm"):
        t = t or self.view.get("t")
        self.log.appendleft({"t": t, "czas": datetime.fromtimestamp(t).strftime("%H:%M:%S") if t else "--:--:--",
                             "blok": block, "tytul": BLOCKS.get(block, ("Sala",))[0], "tekst": text, "poziom": level})

    def _alarm(self, t, block, text, latch=False):
        b = self.blocks[block]
        if b["wyciszony"] and not latch:          # potwierdzony alarm warunkowy milczy, aż warunek ustąpi
            return
        level = LEVEL.get(block, "ALARM")
        if b["status"] not in ACTIVE:
            b["alarm_since"] = t
            self._log(t, block, text, "alarm" if level == "ALARM" else "ostrzezenie")
            self.new.append((block, text, level))
        b.update(status=level, detail=text, until=t + (self.hold_s if latch else 5.0), latched=b["latched"] or latch)

    def _clear(self, block, by_user=False):
        b = self.blocks[block]
        if b["status"] in ACTIVE:
            what = "alarm" if b["status"] == "ALARM" else "ostrzeżenie"
            self._log(None, block, f"{what} potwierdzone przez operatora" if by_user else f"koniec: {what}", "info")
            if by_user and not b["latched"]:
                b["wyciszony"] = True
        b.update(status="czuwanie", alarm_since=None, until=None, latched=False)

    def _edge(self, name, value):
        was = self.prev.get(name, False)
        self.prev[name] = value
        return value and not was

    def zone_closed(self, t):
        return self.zone_manual if self.zone_manual is not None else (bool(self.closed_hours) and in_hours(t, self.closed_hours))

    def update(self, out, eng):
        """Decyzja silnika -> stan bloków. Zwraca listę nowych zgłoszeń (blok, tekst, ALARM|OSTRZEŻENIE)."""
        with self.lock:
            self.new = []
            t, F, f = out["t"], out.get("flags", {}), out.get("features") or {}
            for l in eng.links.values():
                self.rates[l.name] = l.n_total - self.prev_counts.get(l.name, l.n_total)
                self.prev_counts[l.name] = l.n_total
            mode = out.get("mode") or ""
            calib = None
            m = re.search(r"zostało ([\d.]+) s", mode)
            if m and eng.calib_s:
                calib = {"zostalo": float(m.group(1)), "razem": eng.calib_s}
            self.view = {"t": t, "czas": datetime.fromtimestamp(t).strftime("%H:%M:%S"), "mode": mode.split(",")[0],
                         "kalibracja": calib, "flagi": {k: bool(F.get(k)) for k in FLAG_NAMES},
                         "cechy": {"ruch": f.get("active_fraction"), "energia": f.get("energy_ratio_6s"),
                                   "zmiana_kanalu": f.get("dev_ratio")},
                         "progi": {"ruch": E.T_MOVING_ACTIVE, "obecnosc_ruch": E.T_PRESENCE_ACTIVE,
                                   "wiele_osob": E.T_MULTI_ENERGY, "wzmozony": E.T_WZM_ENERGY, "zmiana_kanalu": E.T_PRESENCE_DEV},
                         "lacza": dict(self.rates), "anomalie": list(out.get("anomalies", []))}
            while self.pending_cards:
                ident = self.pending_cards.popleft()
                self.cards.append([t, False])
                self._log(t, "wejscie_karta", f"odbito kartę{' ' + ident if ident else ''}", "info")
            if mode.startswith(WARMUP):
                return self.new

            present, multi, wzm = bool(F.get("ktos_jest")), bool(F.get("wiecej_niz_jedna_osoba")), bool(F.get("wzmozony_ruch"))
            events = out.get("events", [])
            names = [e["event"] for e in events]
            for e in events:
                self._log(t, "sala", EVENT_NAMES.get(e["event"], e["event"]), "zdarzenie")

            # wejście na kartę
            multi_edge = self._edge("multi", multi)
            for c in self.cards:
                if not c[1] and t - c[0] <= self.card_window and (multi_edge or "weszlo_wiecej_niz_jedna" in names):
                    c[1] = True
                    self._alarm(t, "wejscie_karta", "więcej niż jedna osoba po jednym odbiciu karty", latch=True)
            if self.no_card_alarm and any(n in ("weszla_jedna_osoba", "weszlo_wiecej_niz_jedna") for n in names):
                if not any(0 <= t - c[0] <= self.card_window + 5 for c in self.cards):
                    self._alarm(t, "wejscie_karta", "wejście bez odbicia karty", latch=True)
            # zadymienie / strefa zamknięta / wzmożony ruch: alarm trwa, póki trwa warunek
            conds = {"zadymienie": (self.smoke and present, "osoby w pomieszczeniu zadymionym"),
                     "strefa_zamknieta": (self.zone_closed(t) and present, "obecność w strefie zamkniętej"),
                     "wzmozony_ruch": (wzm, "wzmożony ruch w pomieszczeniu")}
            for k, (cond, text) in conds.items():
                if cond:
                    self._alarm(t, k, text)
                else:
                    self.blocks[k]["wyciszony"] = False
            # anomalie: każda nowa osobno
            keys = set(out.get("anomaly_keys", []))
            texts = dict(zip(out.get("anomaly_keys", []), out.get("anomalies", [])))
            if any(a.startswith("brak pakietów na łączu głównym") for a in out.get("anomalies", [])):
                keys.add("brak_danych")
                texts["brak_danych"] = "brak danych z łącza głównego"
            for k in keys - self.active_anoms:
                self.blocks["anomalie"]["status"] = "czuwanie"        # każda nowa anomalia = nowy wpis
                self._alarm(t, "anomalie", texts.get(k, k), latch=True)
            self.active_anoms = keys
            # wygaszanie: alarmy warunkowe po hold_s bez warunku, zatrzaśnięte po hold_s albo po potwierdzeniu
            for k, b in self.blocks.items():
                if b["status"] in ACTIVE and b["until"] is not None and t > b["until"]:
                    self._clear(k)
            # informacja w blokach bez alarmu
            info = {"wejscie_karta": next((f"okno karty: zostało {self.card_window - (t - c[0]):.0f} s" for c in reversed(self.cards)
                                          if not c[1] and t - c[0] <= self.card_window), "czekam na odbicie karty"),
                    "zadymienie": ("DYM – " if self.smoke else "") + ("ktoś jest w sali" if present else "sala pusta"),
                    "strefa_zamknieta": ("zamknięta – " if self.zone_closed(t) else "otwarta – ") + ("ktoś jest" if present else "pusto"),
                    "wzmozony_ruch": f"energia ruchu {f.get('energy_ratio_6s') or 0:.1f}× pustej sali",
                    "anomalie": "; ".join(out.get("anomalies", [])) or "brak",
                    "kontrolna": "obraz kontrolny – bez detekcji",
                    "mapa_stref": "najedź i kliknij „Mapa stref”, aby odtworzyć kamerę z heatmapą"}
            for k, b in self.blocks.items():
                if b["status"] not in ACTIVE:
                    b["detail"] = info[k]
            return self.new

    def snapshot(self):
        with self.lock:
            t = self.view.get("t")
            return {**self.view,
                    "bloki": {k: {"tytul": BLOCKS[k][0], "opis": BLOCKS[k][1], "pomieszczenie": ROOMS[k], **{kk: v for kk, v in b.items() if kk != "until"},
                                  "od": datetime.fromtimestamp(b["alarm_since"]).strftime("%H:%M:%S") if b["alarm_since"] else None}
                              for k, b in self.blocks.items()},
                    "wejscia": {"dym": self.smoke, "strefa": "auto" if self.zone_manual is None else bool(self.zone_manual),
                                "strefa_zamknieta": bool(t and self.zone_closed(t)), "bez_karty": self.no_card_alarm,
                                "godziny": self.closed_hours},
                    "nagrywanie": ({"nazwa": self.rec["nazwa"], "sekund": round(time.time() - self.rec["t_wall"], 1),
                                    "pakiety": len(self.rec["rows"]), "calib_s": self.rec["calib_s"]} if self.rec else None),
                    "dziennik": list(self.log)}

    def close(self):
        self.server.shutdown()
