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
            POST /api/kalibracja?akcja=dalej|pomin  (kalibracja z osobą: osoba jest w sali / pomiń)
Pokazy z nagrań (pokaz.py), dwa niezależne „cele”, każdy: CSV/folder + opcjonalne wideo, w pętli:
    mapa  kamera K7 (sala konferencyjna): wideo + mapa stref (heatmapa) + flagi silnika z tego samego nagrania;
          reszta panelu bez zmian
    sala  pozostałe pomieszczenia: bloki K1–K5, alarmy i dziennik z nagrania zamiast danych na żywo z ESP
Pętla obejmuje część wspólną CSV i wideo (wideo startuje w sekundzie `wideo_start` nagrania CSI).
Pliki podane w komendzie startu (--mapa-csv / --sala-csv …) blokują ładowanie plików w przeglądarce.
            GET /api/pokaz/podpowiedzi · POST /api/pokaz?cel=mapa|sala&csi=..&wideo=..&start=..&calib=..
            POST /api/pokaz/stop?cel=.. · POST /api/pokaz/pauza?cel=..&stan=1|0 · POST /api/pokaz/skok?cel=..&t=..
            POST /api/pokaz/sync?cel=..&start=..  · GET /pokaz/<cel>/dane.json · GET /pokaz/<cel>/wideo

Samodzielnie (bez ESP):  .venv/bin/python panel.py --mapa-csv ../esp_workshop/data/pokaz --mapa-wideo ../esp_workshop/IMG_3163_h264.mp4 --mapa-start 1.9
"""
import argparse
import json
import mimetypes
import os
import time
import re
import threading
import urllib.parse
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import rt_engine as E

ROOT = os.path.dirname(os.path.abspath(__file__))
_VIDEOS = {"t": 0.0, "lista": []}


def _repo_videos():
    """Pliki wideo z repo (ścieżki względne), odświeżane co 30 s – źródła obrazu „nagranie” dla kamer w panelu."""
    if time.time() - _VIDEOS["t"] > 30:
        import pokaz
        _VIDEOS["lista"] = [p for p in pokaz.suggestions() if p.lower().endswith(pokaz.VIDEO_EXT)]
        _VIDEOS["t"] = time.time()
    return _VIDEOS["lista"]


WARMUP =("identyfikacja łączy", "kalibracja")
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
CELE = ("mapa", "sala")                 # pokaz dla kamery K7 (mapa stref) i dla pozostałych pomieszczeń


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
    def __init__(self, port=8000, host="127.0.0.1", card_window=20.0, hold_s=20.0, closed_hours=None, open_browser=True,
                 shows=None):
        self.lock = threading.Lock()
        self.card_window, self.hold_s = card_window, hold_s
        self.closed_hours = closed_hours or []
        self.smoke, self.zone_manual, self.no_card_alarm = False, None, False   # zone_manual: None = wg godzin
        self.pending_cards, self.cards = deque(), deque(maxlen=20)              # [t, użyta]
        self.on_card = None             # (t, id) przy każdym odbiciu karty – np. znacznik w nagraniu CSV (--nagraj)
        self.blocks = {k: {"status": "czuwanie", "detail": "", "alarm_since": None, "until": None, "latched": False,
                           "wyciszony": False} for k in BLOCKS}
        self.log = deque(maxlen=60)
        self.prev = {}
        self.active_anoms = set()
        self.rates, self.prev_counts = {}, {}
        self.view = {"mode": "czekam na dane"}
        self.eng = None                                  # silnik na żywo (potwierdzenie kalibracji z osobą)
        self.shows = {c: None for c in CELE}             # pokazy z nagrań (pokaz.py)
        self.show_state = {c: {"stan": "", "blad": None, "nr": 0} for c in CELE}
        self.show_req = {c: None for c in CELE}
        self.cli_locked = bool(shows)                    # pliki z komendy startu -> bez ładowania w przeglądarce
        for cel, sp in (shows or {}).items():
            self.load_show(cel, sp["csi"], sp.get("wideo"), sp.get("calib"), sp.get("start", 0.0), sp.get("pusta"))
        threading.Thread(target=self._show_player, daemon=True).start()
        self.address = f"http://{host}:{port}"
        self.server = ThreadingHTTPServer((host, int(port)), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if open_browser:
            threading.Timer(0.5, lambda: webbrowser.open(self.address)).start()

    # -------------------------------------------------------------- pokazy z nagrań
    def packet(self, p):
        """Pakiet z silnika na żywo – panel sam pakietów nie potrzebuje (zostawione dla zgodności z run())."""

    def load_show(self, cel, csi, video=None, calib=None, vstart=0.0, pusta=None):
        """Przelicza pokaz w tle (ten sam proces Pythona) i uruchamia go w pętli dla celu 'mapa' albo 'sala'."""
        import pokaz
        if cel not in CELE:
            raise ValueError(f"nieznany cel pokazu: {cel}")
        vpath, vdur = None, None
        if video:
            vpath = pokaz.resolve(video)
            if not vpath or not os.path.isfile(vpath):
                raise ValueError(f"nie ma takiego pliku wideo: {video}")
            if not vpath.lower().endswith(pokaz.VIDEO_EXT):
                raise ValueError("nieobsługiwany plik wideo (mp4, webm, mov, m4v, ogv, mkv)")
            vdur = pokaz.video_duration(vpath)
        if not pokaz.resolve(csi):
            raise ValueError(f"nie ma takiego pliku ani folderu: {csi}")
        req = object()
        self.show_req[cel] = req
        st = self.show_state[cel]
        st.update(stan=f"przeliczam {csi} (flagi + mapa stref)…", blad=None)

        def work():
            try:
                doc = pokaz.build(csi, calib, log=lambda m: st.update(stan=m.lstrip("#! ")), pusta=pusta)
            except BaseException as e:            # noqa: BLE001 – błąd pokazu nie może zatrzymać panelu
                if self.show_req[cel] is req:
                    st.update(stan=f"błąd: {e}", blad=str(e))
                return
            if self.show_req[cel] is not req:     # w międzyczasie wczytano coś innego
                return
            sil = [{"t": o["t"], "flagi": {k: bool(o["flags"].get(k)) for k in FLAG_NAMES},
                    "cechy": {"ruch": o["features"].get("active_fraction"), "energia": o["features"].get("energy_ratio_6s"),
                              "zmiana_kanalu": o["features"].get("dev_ratio")}} for o in doc["silnik"]]
            dane = json.dumps({"strefy": doc.get("strefy"), "strefy_blad": doc.get("strefy_blad"), "silnik": sil,
                               "progi": self._progi()}, ensure_ascii=False, separators=(",", ":")).encode()
            sh = {"cel": cel, "doc": doc, "video": vpath, "vdur": vdur, "dane": dane,
                  "start": time.time(), "paused_at": None, "last": None, "loop": 0}
            self._set_range(sh, float(vstart or 0))
            with self.lock:
                self.shows[cel] = sh
                st.update(stan="odtwarzanie", nr=st["nr"] + 1, blad=None)
                if cel == "sala":
                    self._reset_blocks()
                self._log(time.time(), "mapa_stref", f"pokaz {'mapy stref' if cel == 'mapa' else 'sali'}: {doc['nazwa']} "
                          f"({sh['do'] - sh['od']:.0f} s w pętli)" + (f", wideo {os.path.basename(vpath)}" if vpath else ""), "info")
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _set_range(sh, vstart):
        """Zakres pętli [od, do] w czasie CSI: część wspólna nagrania CSI i wideo."""
        dur = sh["doc"]["czas_s"]
        od, do = 0.0, dur
        if sh["video"] and sh["vdur"]:
            od, do = max(0.0, vstart), min(dur, vstart + sh["vdur"])
            if do - od < 2:                       # wideo prawie się nie pokrywa z CSI – całe CSI
                od, do = 0.0, dur
        sh.update(vstart=vstart, od=od, do=do, last=None)

    @staticmethod
    def _progi(eng=None):
        """Progi do pasków cech; z silnika na żywo, gdy kalibracja z osobą ustawiła własne."""
        return {"ruch": E.T_MOVING_ACTIVE, "obecnosc_ruch": E.T_PRESENCE_ACTIVE,
                "wiele_osob": getattr(eng, "t_multi", E.T_MULTI_ENERGY), "wzmozony": getattr(eng, "t_wzm_e", E.T_WZM_ENERGY),
                "zmiana_kanalu": E.T_PRESENCE_DEV, "z_kalibracji": bool(getattr(eng, "thresholds", None))}

    def stop_show(self, cel):
        with self.lock:
            self.show_req[cel] = None
            if self.shows.get(cel):
                self.shows[cel] = None
                if cel == "sala":
                    self._reset_blocks()
                    self.view = {"mode": "czekam na dane"}
                self._log(time.time(), "mapa_stref", f"koniec pokazu {'mapy stref' if cel == 'mapa' else 'sali'}", "info")
            self.show_state[cel].update(stan="", blad=None)

    def _reset_blocks(self):
        for k in self.blocks:
            self.blocks[k].update(status="czuwanie", detail="", alarm_since=None, until=None, latched=False, wyciszony=False)
        self.prev, self.active_anoms, self.rates = {}, set(), {}
        self.cards.clear()

    def show_pos(self, sh, now=None):
        """Pozycja w czasie CSI (od..do) i numer obiegu pętli."""
        span = max(sh["do"] - sh["od"], 1.0)
        el = (sh["paused_at"] if sh["paused_at"] is not None else (now or time.time())) - sh["start"]
        return sh["od"] + el % span, int(el // span)

    def seek_show(self, cel, t=None, pause=None, vstart=None):
        with self.lock:
            sh = self.shows.get(cel)
            if not sh:
                return
            now = time.time()
            pos, _ = self.show_pos(sh, now)
            if vstart is not None:
                self._set_range(sh, float(vstart))
                self._log(now, "mapa_stref", f"synchronizacja wideo ({cel}): start wideo = {float(vstart):.2f} s CSI "
                          f"(do komendy: --{cel}-start {float(vstart):.2f})", "info")
            if t is not None:
                pos = float(t)
                sh["last"] = None
            pos = min(max(pos, sh["od"]), sh["do"] - 0.01) - sh["od"]
            if pause is True and sh["paused_at"] is None:
                sh["start"], sh["paused_at"] = now - pos, now
            elif pause is False or (pause is None and sh["paused_at"] is None):
                sh["start"], sh["paused_at"] = now - pos, None
            else:
                sh["start"] = sh["paused_at"] - pos

    def _show_player(self):
        """Co 0,1 s: wyniki silnika z nagrania sali, których czas minął w pętli -> ta sama logika bloków co na żywo.
        Pokaz mapy (K7) nie rusza bloków – jego flagi i mapa są liczone w przeglądarce z /pokaz/mapa/dane.json."""
        while True:
            time.sleep(0.1)
            sh = self.shows.get("sala")
            if not sh or sh["paused_at"] is not None:
                continue
            outs = [o for o in sh["doc"]["silnik"] if sh["od"] <= o["t"] < sh["do"]]
            pos, loop = self.show_pos(sh)
            last = sh["last"]
            if last is None:                       # start / skok: od razu bieżący stan, bez nadrabiania
                due = [o for o in outs if o["t"] <= pos][-1:]
            elif loop != sh["loop"]:               # zawinięcie pętli
                due = [o for o in outs if o["t"] > last] + [o for o in outs if o["t"] <= pos]
            else:
                due = [o for o in outs if last < o["t"] <= pos]
            sh["last"], sh["loop"] = pos, loop
            for o in due:
                if self.shows.get("sala") is not sh:
                    break
                self.update(dict(o, t=time.time()), None, _from_show=True)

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

            def _file(self, path):
                """Plik wideo z obsługą Range (przewijanie w przeglądarce)."""
                size = os.path.getsize(path)
                ctype = mimetypes.guess_type(path)[0] or "video/mp4"
                a, b, code = 0, size - 1, 200
                m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
                if m and (m.group(1) or m.group(2)):
                    if m.group(1):
                        a, b = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
                    else:
                        a = max(0, size - int(m.group(2)))
                    code = 206
                    if a > b:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.end_headers()
                        return
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(b - a + 1))
                if code == 206:
                    self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
                self.end_headers()
                try:
                    with open(path, "rb") as fh:
                        fh.seek(a)
                        left = b - a + 1
                        while left > 0:
                            chunk = fh.read(min(1 << 20, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                if u.path in ("/", "/index.html"):
                    with open(page, "rb") as fh:
                        return self._send(200, fh.read(), "text/html; charset=utf-8")
                if u.path == "/api/stan":
                    return self._json(panel.snapshot())
                if u.path == "/api/pokaz/podpowiedzi":
                    import pokaz
                    return self._json(pokaz.suggestions())
                if u.path == "/api/wideo/lista":           # nagrania wideo z repo do wyboru jako obraz kamery
                    return self._json(_repo_videos())
                if u.path == "/wideo":                     # tylko pliki z listy powyżej (bez dowolnych ścieżek)
                    p = urllib.parse.parse_qs(u.query).get("p", [""])[-1]
                    if p in _repo_videos():
                        import pokaz
                        return self._file(os.path.join(pokaz.REPO, p))
                m = re.fullmatch(r"/pokaz/(mapa|sala)/(dane\.json|wideo)", u.path)
                sh = panel.shows.get(m.group(1)) if m else None
                if sh and m.group(2) == "dane.json":
                    return self._send(200, sh["dane"], "application/json")
                if sh and m.group(2) == "wideo" and sh["video"]:
                    return self._file(sh["video"])
                return self._json({"blad": "nie ma takiej strony"}, 404)

            def do_POST(self):
                u = urllib.parse.urlparse(self.path)
                q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
                on = q.get("stan", "1") not in ("0", "false", "off")
                cel = q.get("cel", "mapa")
                if u.path.startswith("/api/pokaz") and cel not in CELE:
                    return self._json({"ok": False, "blad": "cel: mapa albo sala"}, 400)
                if u.path in ("/api/pokaz", "/api/pokaz/stop") and panel.cli_locked:
                    return self._json({"ok": False, "blad": "pliki pokazu ustawione w komendzie startu"}, 403)
                if u.path == "/api/pokaz":
                    try:
                        panel.load_show(cel, q.get("csi", ""), q.get("wideo") or None, q.get("calib") or None,
                                        float(q.get("start") or 0))
                    except (ValueError, OSError) as e:
                        return self._json({"ok": False, "blad": str(e)}, 400)
                    return self._json({"ok": True})
                if u.path == "/api/kalibracja":
                    eng = panel.eng
                    if eng is None or eng.walk_phase not in ("czekam", "osoba"):
                        return self._json({"ok": False, "blad": "kalibracja z osobą nie trwa"}, 409)
                    if q.get("akcja", "dalej") == "pomin":
                        eng.walk_skip()
                        panel._log(None, "sala", "kalibracja z osobą pominięta (operator)", "info")
                    else:
                        eng.walk_continue()
                        panel._log(None, "sala", "osoba kalibrująca w sali – start kalibracji z osobą (operator)", "info")
                    return self._json({"ok": True})
                if u.path == "/api/pokaz/stop":
                    panel.stop_show(cel)
                    return self._json({"ok": True})
                if u.path == "/api/pokaz/pauza":
                    panel.seek_show(cel, pause=on)
                    return self._json({"ok": True})
                if u.path == "/api/pokaz/skok":
                    panel.seek_show(cel, t=float(q.get("t") or 0))
                    return self._json({"ok": True})
                if u.path == "/api/pokaz/sync":
                    panel.seek_show(cel, vstart=float(q.get("start") or 0))
                    return self._json({"ok": True})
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

    def update(self, out, eng, _from_show=False):
        """Decyzja silnika -> stan bloków. Zwraca listę nowych zgłoszeń (blok, tekst, ALARM|OSTRZEŻENIE).
        Podczas pokazu z nagrania decyzje silnika na żywo są pomijane."""
        if self.shows.get("sala") is not None and not _from_show:
            return []
        with self.lock:
            self.new = []
            t, F, f = out["t"], out.get("flags", {}), out.get("features") or {}
            if "lacza" in out:
                self.rates = dict(out["lacza"])
            else:
                for l in eng.links.values():
                    self.rates[l.name] = l.n_total - self.prev_counts.get(l.name, l.n_total)
                    self.prev_counts[l.name] = l.n_total
            mode = out.get("mode") or ""
            if eng is not None and hasattr(eng, "walk_phase"):
                self.eng = eng
            calib = out.get("kalibracja")
            if calib is None:
                m = re.search(r"zostało ([\d.]+) s", mode)
                if m and eng is not None and eng.calib_s:
                    calib = {"etap": "pusta", "zostalo": float(m.group(1)), "razem": eng.calib_s}
            if calib is not None:
                calib = {**calib, "osoba_s": getattr(eng, "walk_s", 0)}
            self.view = {"t": t, "czas": datetime.fromtimestamp(t).strftime("%H:%M:%S"), "mode": mode.split(",")[0],
                         "kalibracja": calib, "flagi": {k: bool(F.get(k)) for k in FLAG_NAMES},
                         "cechy": {"ruch": f.get("active_fraction"), "energia": f.get("energy_ratio_6s"),
                                   "zmiana_kanalu": f.get("dev_ratio")},
                         "progi": self._progi(eng),
                         "lacza": dict(self.rates), "anomalie": list(out.get("anomalies", []))}
            while self.pending_cards:
                ident = self.pending_cards.popleft()
                self.cards.append([t, False])
                self._log(t, "wejscie_karta", f"odbito kartę{' ' + ident if ident else ''}", "info")
                if self.on_card:
                    self.on_card(t, ident)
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
                    "pokaz": self._show_view(),
                    "dziennik": list(self.log)}

    def _show_view(self):
        out = {"cli": self.cli_locked}
        for cel in CELE:
            st, sh = self.show_state[cel], self.shows.get(cel)
            v = {"stan": st.get("stan", ""), "blad": st.get("blad"), "nr": st["nr"], "aktywny": bool(sh)}
            if sh:
                d = sh["doc"]
                pos, loop = self.show_pos(sh)
                lab = next((x["nazwa"] for x in d["timeline"] if x["od"] <= pos <= x["do"]), "")
                v.update(nazwa=d["nazwa"], pos=round(pos, 3), od=sh["od"], do=sh["do"], petla=loop + 1,
                         pauza=sh["paused_at"] is not None, wideo=os.path.basename(sh["video"]) if sh["video"] else None,
                         wideo_sciezka=sh["video"], wideo_start=sh["vstart"], strefy=bool(d.get("strefy")),
                         strefy_blad=d.get("strefy_blad"), etykieta=lab, pusta_sala=d.get("pusta_sala"))
            out[cel] = v
        return out

    def close(self):
        self.server.shutdown()


def add_show_args(ap):
    """Opcje pokazów z nagrań – wspólne dla panel.py, scan.py i realtime.py."""
    g = ap.add_argument_group("pokazy z nagrań (pliki z komendy = bez ładowania plików w przeglądarce)")
    for cel, opis in (("mapa", "kamera K7: mapa stref + flagi"), ("sala", "pozostałe pomieszczenia zamiast ESP na żywo")):
        g.add_argument(f"--{cel}-csv", metavar="CSV|FOLDER", help=f"{opis}: nagranie CSI")
        g.add_argument(f"--{cel}-wideo", metavar="PLIK", help=f"{cel}: wideo do nagrania")
        g.add_argument(f"--{cel}-start", type=float, default=0.0, metavar="S",
                       help=f"{cel}: w której sekundzie nagrania CSI zaczyna się wideo (może być ujemna)")
        g.add_argument(f"--{cel}-pusta", metavar="CSV|FOLDER", help=f"{cel}: nagranie pustej sali (domyślnie wykrywane)")


def shows_from_args(a):
    out = {}
    for cel in CELE:
        csi = getattr(a, f"{cel}_csv", None)
        if csi:
            out[cel] = {"csi": csi, "wideo": getattr(a, f"{cel}_wideo"), "start": getattr(a, f"{cel}_start"),
                        "pusta": getattr(a, f"{cel}_pusta")}
    return out


def main():
    ap = argparse.ArgumentParser(description="Panel alarmowy bez ESP – pokazy z nagrań CSV (+ wideo) w pętli.")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    add_show_args(ap)
    ap.add_argument("--godziny-zamkniecia", default="", metavar="22:00-06:00,...")
    ap.add_argument("--okno-karty", type=float, default=20.0, metavar="S", help="panel: ile sekund po odbiciu karty liczy się wejście (domyślnie 20; wykrycie 2 osób trwa 6–10 s od wejścia w strefę łącza)")
    ap.add_argument("--bez-przegladarki", action="store_true")
    a = ap.parse_args()
    p = Panel(a.port, a.host, card_window=a.okno_karty, closed_hours=[h for h in a.godziny_zamkniecia.split(",") if h],
              open_browser=not a.bez_przegladarki, shows=shows_from_args(a))
    print(p.describe(), flush=True)
    last = None
    try:
        while True:
            time.sleep(1)
            st = " | ".join(f"{c}: {p.show_state[c]['stan']}" for c in CELE if p.show_state[c]["stan"])
            if st != last:
                print(st, flush=True)
                last = st
    except KeyboardInterrupt:
        p.close()


if __name__ == "__main__":
    main()
