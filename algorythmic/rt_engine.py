"""Silnik flag w czasie rzeczywistym.

Co sekundę (HOP_S) z bieżących pakietów powstaje REKORD historii (profil kanału, wskaźnik ruchu,
ramki Dopplera, zmiany skokowe kanału, RSSI) i zestaw flag. Historia obejmuje ostatnie 5 minut i jest trzymana
tylko w pamięci (do zapisu danych z flagami służy recorder.CsvRecorder – nagranie CSV).

PODSTAWA (odniesienie, względem którego liczone są wszystkie progi) pochodzi z historii:
  * "pusty pokój" – rekordy, w których system orzekł, że nikogo nie ma (co najmniej MIN_EMPTY_S s);
  * "tło startowe" – gdy takich rekordów brak (pierwsze uruchomienie, ktoś cały czas jest):
    najspokojniejsze rekordy z historii, które nie były oznaczone jako obecność. Podstawa uaktualnia się
    co sekundę, więc flagi oznaczają wtedy "zmianę względem poprzednich chwil";
  * "kalibracja" – pierwsze sekundy, gdy historii jest za mało na jakąkolwiek decyzję.
KALIBRACJA Z OSOBĄ (opcjonalna, po kalibracji pustej sali): silnik czeka, aż osoba kalibrująca wejdzie do sali
i potwierdzi (walk_continue – przycisk w panelu / Enter w terminalu), potem przez walk_s sekund ta osoba chodzi
po sali. Z energii jej ruchu powstaje próg "więcej niż jedna osoba" (i proporcjonalnie próg energii wzmożonego
ruchu), bo energia jednej osoby względem pustej sali zależy od ustawienia płytek (przy 4 m łączu ~2× większa
niż przy 12 m) – stały próg dobrany na jednym ustawieniu nie pasuje do innego. Z tego samego chodu: typowa prędkość
(do wzmożonego ruchu) i typowa zmiana profilu łączy wywołana przez jedną osobę (do "więcej niż 1 osoba" bez ruchu).
Rekordy z obecnością nie wchodzą do podstawy, więc nieruchoma osoba nie "znika". Jeśli jednak kanał
trwale się zmienił, a przez REANCHOR_S nie było żadnego ruchu, podstawa jest przestawiana
(anomalia "zmiana otoczenia").
"""
import json
import os
from bisect import bisect_left
from collections import Counter, deque
from datetime import datetime

import numpy as np
from scipy import signal

import dsp

LAMBDA = 299_792_458 / 2.472e9   # długość fali dla kanału 13 [m]; dla kanału 8 (2.447 GHz) różnica ~1%

# progi decyzji (względem podstawy "pusty pokój"); dobrane na nagraniach z etykietami, opis w README
T_PRESENCE_DEV = 6.0      # zmiana profilu statycznego / szum podstawy        -> ktoś jest
T_PRESENCE_ENERGY = 1.6   # energia ruchu (Doppler) / podstawa                -> ktoś jest
T_PRESENCE_ACTIVE = 0.15  # udział aktywnych ramek Dopplera                   -> ktoś jest
T_ACTIVE_E = 4.0          # ramka aktywna, gdy energia > 4 × podstawa
T_MOVING_ACTIVE = 0.30    # udział aktywnych ramek                            -> ktoś idzie
T_MULTI_ENERGY = 5.2      # mediana energii / podstawa (1 osoba w ruchu: 2–5×) -> więcej niż jedna osoba
ENTRY_QUIET_S = 1.5       # wejście: cisza przed ruchem
ENTRY_ACTIVE_S = 3.0      # wejście: ruch po ciszy
BIN_S = 0.5               # rozdzielczość osi czasu przy wykrywaniu wejść

HIST_S = 300.0          # długość historii
HOP_S = 1.0             # co ile sekund decyzja
BUF_S = 15.0            # bufor surowych pakietów (Doppler potrzebuje 8 s)
DOP_WIN_S = 8.0         # okno do spektrogramu
DOP_LAG_S = 1.0         # ramki brane z [t-2, t-1] (brzeg filtru) -> opóźnienie ~1-2 s
FS_D = 40.0
MIN_EMPTY_S = 8         # tyle sekund "pusto" w historii wystarcza na podstawę "pusty pokój"
CALIB_MIN_S = 6         # minimalna liczba sekund historii przed pierwszą decyzją
EXCL_S = 2.0            # ostatnie sekundy nie wchodzą do podstawy
WIN_MOVE_S = 4.0
WIN_MULTI_S = 6.0
EVENT_HOLD_S = 5.0      # jak długo flaga wejścia jest widoczna po zdarzeniu
REANCHOR_S = 180.0
# wzmożony ruch = ktoś idzie i co najmniej WZM_VOTES z trzech cech (jedna cecha sama dawała dużo fałszywych alarmów):
WZM_E_K = 1.5           #  1) energia (6 s) ≥ 1.5 × próg "więcej niż 1 osoba" (kilka osób idących spokojnie to jeszcze nie wzmożenie)
WZM_HI_K = 1.2          #  2) szybkie składowe: energia górnego pasma (≥ BAND_HI) ≥ 1.2 × jej poziom w chodzie 1 osoby z kalibracji
T_WZM_HI = 3.0          #     ... bez kalibracji z osobą: ≥ 3 × pusta sala (chód 1 osoby: 1.3–2.6× na próbach 12/9/5 m)
T_WZM_REL = 2.0         #  3) energia (4 s) ≥ 2 × typowy ruch z ostatnich 5 minut
WZM_VOTES = 2
WZM_HI_VOTES = 2        # ile głosów ma cecha 2) (szybkie składowe) – jedyna rozdzielająca wzmożony ruch od chodu na próbach 9 i 5 m
T_NOISE_Z = 2.0         # anomalia "szum szerokopasmowy": górne pasmo ≥ 3 × pusta sala, gdy nikt się nie rusza
HI_FLOOR_S = 120.0      # cecha 2) liczona ponad poziom górnego pasma w sekundach BEZ ruchu z ostatnich 2 min: stały szum
                        # (próba 12 m: 8–15× przez minutę przy stojących osobach) nie jest wzmożonym ruchem
T_WZM_ENERGY = WZM_E_K * T_MULTI_ENERGY   # próg energii wzmożonego ruchu bez kalibracji
BAND_HI = 13.0          # [Hz] górne pasmo Dopplera (> 1.6 m/s zmiany ścieżki): szybkie ruchy rąk/ciała i szum szerokopasmowy
BAND_LO = (1.0, 6.5)    # [Hz] pasmo chodu
NOISE_ALPHA = 0.2       # szum szerokopasmowy (zakłócenia, niestabilny odbiornik) podnosi CAŁE widmo równo, człowiek głównie
                        # 1–6 Hz (nadwyżka górnego pasma ≤ ~0.1 × nadwyżki pasma chodu). Szum = część nadwyżki górnego pasma,
                        # której ruch nie tłumaczy: n = max(0, (hi−1) − α(lo−1)) / (1−α); odejmowany od energii ruchu
                        # (bez tego stojąca osoba przy zakłóceniach = "idzie", a odjęcie całej nadwyżki zaniżało energię kilku osób)
STATIC_MULTI = False    # więcej niż 1 osoba bez ruchu (zmiana profilu każdego łącza) – WYŁĄCZONE: na próbach 9 i 5 m jedna
                        # stojąca osoba zaburzała łącza tak samo jak dwie (fałszywe "więcej niż 1" w 24–65% sekund)
T_STATIC_K = 2.0        # (gdy włączone) zmiana profilu na NAJMNIEJ zaburzonym łączu ≥ 2 × mediana z chodu 1 osoby
T_DOOR = 10.0           # zmiana skokowa kanału: > 10 × p99 podstawy
WALK_Q, WALK_K = 90, 1.1  # kalibracja z osobą: próg wielu osób = 1.1 × p90 energii (6 s) chodu jednej osoby
WALK_MIN_S = 8          # ... z co najmniej tylu sekund, w których osoba faktycznie szła (udział aktywnych ramek ≥ 0.30)
T_MULTI_RANGE = (2.5, 40.0)   # dopuszczalny zakres progu z kalibracji
VALID_IDX = {0: np.r_[38:64, 2:27], 1: np.r_[6:32, 33:59], 2: np.r_[6:32, 33:59]}
# Potwierdzanie: stan flagi zmienia się dopiero, gdy surowy wynik utrzyma się przez N kolejnych decyzji (sekund).
# Wartości (opis pochodzenia) są w debounce.json; poniżej zapas na wypadek braku pliku.
DEBOUNCE = {"obecnosc": {"on": 2, "off": 6}, "ruch": {"on": 2, "off": 2},
            "wiele_osob": {"on": 3, "off": 10}, "wzmozony": {"on": 5, "off": 2}, "anomalia": {"on": 3, "off": 6},
            "wiele_osob_statycznie": {"on": 3, "off": 3}}
ANOM_IMMEDIATE = ("skok_kanalu", "zmiana_otoczenia", "brak_pakietow")   # zdarzenia jednorazowe / już mierzone czasem
_DEB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "debounce.json")
if os.path.exists(_DEB_PATH):
    try:
        with open(_DEB_PATH) as _fh:
            DEBOUNCE.update({k: v for k, v in json.load(_fh).get("debounce", {}).items() if k in DEBOUNCE})
    except (OSError, ValueError):
        pass


def detect_entry(timeline, t_bins, d_t, d_E, e_med, door_events, t_multi=T_MULTI_ENERGY):
    """Wejście = co najmniej ENTRY_QUIET_S ciszy, potem (opcjonalnie krótkie epizody) ruch trwający co najmniej
    ENTRY_ACTIVE_S. Więcej niż jedna osoba, gdy energia ruchu po wejściu ≥ t_multi albo ≥ 2 skoki kanału."""
    v = np.asarray(timeline)
    act = v >= 0.5
    for i in range(1, len(act) - 1):
        if not act[i] and act[i - 1] and act[i + 1]:
            act[i] = True
    quiet = v < T_PRESENCE_ACTIVE
    entries, i, n = [], 0, len(v)
    while i < n:
        if not quiet[i]:
            i += 1
            continue
        q0 = i
        while i < n and quiet[i]:
            i += 1
        q1 = i
        while i < n and not quiet[i] and not act[i]:
            i += 1
        a0 = i
        while i < n and act[i]:
            i += 1
        if (q1 - q0) * BIN_S >= ENTRY_QUIET_S and (i - a0) * BIN_S >= ENTRY_ACTIVE_S:
            t0, t1 = t_bins[q1], t_bins[i - 1] + BIN_S
            m = (d_t >= t0) & (d_t <= t1)
            er = float(np.median(d_E[m]) / e_med)
            doors = [x for x in door_events if t0 <= x <= t1 + 0.5]
            entries.append({"t_start": round(float(t0), 2), "energy_after": round(er, 2), "door_events": doors,
                            "multi": bool(er >= t_multi or len(doors) >= 2)})
    return entries


class Debounce:
    """Przełącza stan dopiero po n_on (False->True) albo n_off (True->False) kolejnych zgodnych surowych wynikach."""
    def __init__(self, n_on, n_off):
        self.n_on, self.n_off, self.state, self.count = int(n_on), int(n_off), False, 0

    def update(self, raw):
        raw = bool(raw)
        if raw == self.state:
            self.count = 0
        else:
            self.count += 1
            if self.count >= (self.n_on if raw else self.n_off):
                self.state, self.count = raw, 0
        return self.state

    def reset(self, state=False):
        self.state, self.count = state, 0


FLAG_NAMES = ["nikogo_nie_ma", "ktos_jest", "wiecej_niz_jedna_osoba", "ktos_idzie", "idzie_wiecej_niz_jedna",
              "wzmozony_ruch", "weszla_jedna_osoba", "weszlo_wiecej_niz_jedna"]


class Link:
    def __init__(self, name, rx, mac):
        self.name, self.rx, self.mac = name, rx, mac
        self.t, self.c, self.rssi = [], [], []
        self.n_total = 0

    def add(self, t, c, rssi):
        self.t.append(t)
        self.c.append(c)
        self.rssi.append(rssi)
        self.n_total += 1
        if len(self.t) > 4000 and self.t[0] < t - BUF_S:
            k = bisect_left(self.t, t - BUF_S)
            del self.t[:k], self.c[:k], self.rssi[:k]

    def window(self, t0, t1):
        i0, i1 = bisect_left(self.t, t0), bisect_left(self.t, t1 + 1e-9)
        if i1 - i0 == 0:
            return np.empty(0), np.empty((0, 0), complex), np.empty(0)
        return np.array(self.t[i0:i1]), np.array(self.c[i0:i1]), np.array(self.rssi[i0:i1], float)

    @property
    def last_t(self):
        return self.t[-1] if self.t else None


def _f(x, nd=3):
    return None if x is None or not np.isfinite(x) else round(float(x), nd)


class Engine:
    def __init__(self, sta_mac=None, hist_s=HIST_S, log=print, baseline_path=None,
                 calib_s=0.0, baseline_out=None, walk_s=0.0, walk_auto_s=None):
        self.sta_mac = sta_mac.upper() if sta_mac else None
        self.hist_s, self.log = hist_s, log
        self.baseline, self._baseline_raw = None, None
        self.calib_s, self.baseline_out, self.calib_end, self.calib_done = calib_s, baseline_out, None, False
        # kalibracja z osobą: faza None -> "czekam" (na potwierdzenie) -> "osoba" (chodzi walk_s s) -> "gotowe"
        # walk_auto_s: potwierdzenie automatyczne po tylu sekundach od pierwszej decyzji (nagrania, testy)
        self.walk_s, self.walk_auto_s, self.walk_phase, self.walk_end = float(walk_s or 0), walk_auto_s, None, None
        self.walk_samples, self._walk_cmd, self.t_first = [], None, None
        self.hi_still, self.hi_floor = deque(), 1.0      # górne pasmo w sekundach bez ruchu (poziom szumu)
        self.t_multi, self.t_wzm_e, self.thresholds = T_MULTI_ENERGY, T_WZM_ENERGY, None
        self.t_wzm_h, self.t_static = T_WZM_HI, None    # t_static: tylko z kalibracji z osobą (i STATIC_MULTI)
        if baseline_path:
            with open(baseline_path) as fh:
                self._baseline_raw = json.load(fh)
        self.counts = Counter()
        self.links, self.locked, self.pending = {}, False, []
        self.primary = None
        self.history = deque()
        self.last_ref = None
        self.deb = {k: Debounce(v["on"], v["off"]) for k, v in DEBOUNCE.items() if k not in ("anomalia", "wiele_osob_statycznie")}
        self.deb_static = Debounce(DEBOUNCE["wiele_osob_statycznie"]["on"], DEBOUNCE["wiele_osob_statycznie"]["off"])
        self.anom_count, self.anom_active, self.anom_miss = Counter(), {}, {}
        self.present = False
        self.was_present = False
        self.empty_streak = 0
        self.entries, self.doors = [], []
        self.foreign = deque()
        self.prev_mode, self.prev_anoms = None, set()

    # ------------------------------------------------------------ pakiety
    def ingest(self, p):
        self.counts[(p.rx, p.role, p.mac)] += 1
        if not self.locked:
            self.pending.append(p)
            if len(self.pending) % 50 == 0:
                self._try_lock()
            return
        self._route(p)

    def _route(self, p):
        link = self.links.get((p.rx, p.mac))
        is_own = link is not None
        self.foreign.append((p.t, not is_own))
        if not is_own:
            return
        idx = VALID_IDX.get(p.sec, VALID_IDX[0])
        raw = p.raw.astype(np.float32)
        c = (raw[1::2] + 1j * raw[0::2])[idx]
        link.add(p.t, c, p.rssi)

    def _try_lock(self):
        ap_pk = {k: v for k, v in self.counts.items() if k[1] == "AP"}
        total = sum(self.counts.values())
        if self.sta_mac:
            sta = self.sta_mac
        elif sum(ap_pk.values()) >= 100:
            sta = Counter({k[2]: v for k, v in ap_pk.items()}).most_common(1)[0][0]
        elif total >= 400:
            sta = Counter({k[2]: v for k, v in self.counts.items()}).most_common(1)[0][0]
        else:
            return
        by_rx = Counter({k[0]: v for k, v in self.counts.items() if k[2] == sta})
        if not by_rx:
            return
        ap_rx = [k[0] for k in ap_pk if k[2] == sta]
        prx = ap_rx[0] if ap_rx else by_rx.most_common(1)[0][0]
        self.primary = f"STA→{prx}"
        self.links = {(prx, sta): Link(self.primary, prx, sta)}
        for rx in by_rx:
            if rx != prx:
                self.links[(rx, sta)] = Link(f"STA→{rx}", rx, sta)
        others = Counter({(k[0], k[2]): v for k, v in self.counts.items() if k[0] != prx and k[2] != sta})
        if others:
            (rx2, mac2), n2 = others.most_common(1)[0]
            if n2 >= 30:
                self.links[(rx2, mac2)] = Link(f"TX2→{rx2}", rx2, mac2)
        self.locked = True
        self.log("# łącza: " + ", ".join(f"{l.name} ({l.mac})" for l in self.links.values())
                 + f"; główne: {self.primary}")
        for p in self.pending:
            self._route(p)
        self.pending = []
        self._adopt_baseline()

    def _finish_calibration(self, now):
        self.calib_done = True
        ref = self._compute_reference(now + EXCL_S)
        if ref is None:
            self.log("! kalibracja nieudana (za mało spójnych danych) – podstawa budowana na bieżąco")
            return
        ref["t"] = now
        self.last_ref = ref
        self.baseline = {**ref, "mode": "pusty pokój (kalibracja)"}
        self.log(f"# kalibracja zakończona: {ref['n']} s spójnych danych pustej sali")
        if self.baseline_out:
            self.save_baseline(self.baseline_out, ref, source=f"kalibracja {datetime.fromtimestamp(now):%Y-%m-%d %H:%M:%S}")
            self.log(f"# kalibracja zapisana: {self.baseline_out}")

    def links_primary(self):
        return next(l for l in self.links.values() if l.name == self.primary)

    def _adopt_baseline(self):
        """Podstawa 'pusty pokój' wczytana z pliku (realtime.py calibrate) – zamiast zgadywania tła na starcie."""
        b, self._baseline_raw = self._baseline_raw, None
        if not b:
            return
        names = {l.name: l.mac for l in self.links.values()}
        if b.get("primary") != self.primary or any(names.get(k) not in (None, v) for k, v in b.get("links", {}).items()):
            self.log("! plik kalibracji pochodzi z innego układu łączy – pomijam")
            return
        ref = b["ref"]
        for v in ref["links"].values():
            v["prof"] = np.array(v["prof"])
        ref["mode"] = "pusty pokój (kalibracja)"
        self.baseline = ref
        self.log(f"# wczytano kalibrację pustego pokoju ({ref.get('n')} s, {b.get('source', '?')})")
        if b.get("progi"):
            pr = b["progi"]
            self.set_thresholds(pr["wiele_osob"], pr, pr.get("chod_szybkie"), pr.get("chod_dev_min"))
            self.log("# wczytano progi z kalibracji z osobą: " + self.describe_thresholds())

    def save_baseline(self, path, ref, source=""):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w") as fh:
            json.dump({"primary": self.primary, "links": {l.name: l.mac for l in self.links.values()},
                       "source": source, "ref": self._ref_json(), "progi": self.thresholds}, fh)

    # ------------------------------------------------------------ kalibracja z osobą
    def walk_continue(self):
        """Osoba kalibrująca jest w sali – zacznij część z chodzeniem (wołane z panelu / terminala, inny wątek)."""
        self._walk_cmd = "dalej"

    def walk_skip(self):
        """Pomiń kalibrację z osobą (zostają progi domyślne)."""
        self._walk_cmd = "pomin"

    def set_thresholds(self, t_multi, info=None, walk_hi=None, walk_dev_min=None):
        """Progi z chodu jednej osoby: t_multi (energia), walk_hi (typowa energia górnego pasma – szybkie składowe),
        walk_dev_min (typowa zmiana profilu najmniej zaburzonego łącza; używana tylko przy STATIC_MULTI)."""
        lo, hi = T_MULTI_RANGE
        self.t_multi = float(min(hi, max(lo, t_multi)))
        self.t_wzm_e = WZM_E_K * self.t_multi
        self.t_wzm_h = WZM_HI_K * walk_hi if walk_hi else T_WZM_HI
        self.t_static = T_STATIC_K * walk_dev_min if walk_dev_min and STATIC_MULTI else None
        keep = {k: v for k, v in (info or {}).items() if k in ("zrodlo", "chod_s", "chod_p50", "chod_p90")}
        self.thresholds = {**keep, "wiele_osob": round(self.t_multi, 2), "wzmozony_energia": round(self.t_wzm_e, 2),
                           "chod_szybkie": _f(walk_hi, 3), "wzmozony_szybkie": round(self.t_wzm_h, 3),
                           "chod_dev_min": _f(walk_dev_min, 4), "wiele_osob_statycznie": _f(self.t_static, 4)}

    def describe_thresholds(self):
        return (f"więcej niż 1 osoba ≥ {self.t_multi:.1f}× energii pustej sali"
                + (f" albo bez ruchu: zmiana profilu każdego łącza ≥ {self.t_static:.2f}× szumu" if self.t_static else "")
                + f"; wzmożony ruch: szybkie składowe ≥ {self.t_wzm_h:.1f}× pustej sali albo naraz energia "
                  f"≥ {self.t_wzm_e:.1f}× i ≥ {T_WZM_REL:g}× typowego ruchu")

    def _finish_walk(self, now):
        self.walk_phase = "gotowe"
        x = np.array([s[0] for s in self.walk_samples])
        if len(x) < WALK_MIN_S:
            self.log(f"! kalibracja z osobą nieudana: tylko {len(x)} s chodu (potrzeba {WALK_MIN_S}) – zostają progi domyślne")
            return
        p50, p90 = float(np.median(x)), float(np.percentile(x, WALK_Q))
        h = [s[1] for s in self.walk_samples if s[1] is not None]
        dm = [s[2] for s in self.walk_samples if s[2] is not None]
        self.deb["obecnosc"].state = True        # osoba kalibrująca jest w sali – bez mignięcia "nikogo nie ma"
        self.set_thresholds(WALK_K * p90, {"zrodlo": f"kalibracja z osobą {datetime.fromtimestamp(now):%Y-%m-%d %H:%M:%S}",
                                           "chod_s": len(x), "chod_p50": round(p50, 2), "chod_p90": round(p90, 2)},
                            float(np.median(h)) if len(h) >= WALK_MIN_S else None,
                            float(np.median(dm)) if len(dm) >= WALK_MIN_S else None)
        self.log(f"# kalibracja z osobą zakończona ({len(x)} s chodu, energia 1 osoby: mediana {p50:.1f}×, p90 {p90:.1f}×): "
                 + self.describe_thresholds())
        if self.baseline_out and os.path.exists(self.baseline_out):
            try:
                with open(self.baseline_out) as fh:
                    b = json.load(fh)
                b["progi"] = self.thresholds
                with open(self.baseline_out, "w") as fh:
                    json.dump(b, fh)
                self.log(f"# progi zapisane razem z kalibracją: {self.baseline_out}")
            except (OSError, ValueError) as e:
                self.log(f"! nie udało się zapisać progów: {e}")

    def _ref_json(self):
        if self.last_ref is None:
            return None
        r = dict(self.last_ref)
        r["links"] = {k: {**v, "prof": [round(float(x), 5) for x in v["prof"]]} for k, v in r["links"].items()}
        return r

    # ------------------------------------------------------------ podstawa
    def reference(self, now):
        """Podstawa z historii; gdy historia jej nie daje (np. ktoś jest w pokoju dłużej niż 5 min i chwile
        kalibracji wypadły z historii), używana jest ostatnia wyznaczona podstawa – tryb '(z pamięci)'."""
        ref = self._compute_reference(now)
        if self.baseline is not None and (ref is None or not ref["mode"].startswith("pusty pokój")):
            return self.baseline          # kalibracja z pliku ma pierwszeństwo przed "tłem startowym"
        if ref is not None:
            ref["t"] = now
            self.last_ref = ref
            return ref
        if self.last_ref is not None:
            return {**self.last_ref, "mode": self.last_ref["mode"].split(" (")[0] + " (z pamięci)"}
        return None

    def _compute_reference(self, now):
        recs = [r for r in self.history if r["t"] < now - EXCL_S]
        empty = [r for r in recs if r.get("state") == "empty"]
        if len(empty) >= MIN_EMPTY_S:
            mode, R = "pusty pokój", empty
        else:
            # tylko chwile bez orzeczonej obecności/ruchu (kalibracja startowa albo pewne "pusto")
            cand = [r for r in recs if r.get("state") in (None, "empty") and r.get("E")
                    and self.primary in r["links"]]
            if len(cand) < CALIB_MIN_S:
                return None
            em = np.array([np.median(r["E"]) for r in cand])
            R = [r for r, e in zip(cand, em) if e <= np.percentile(em, 70)]     # bez sekund z ruchem
            mode = "tło startowe"
        R = self._consistent(R)
        if len(R) < 3:
            return None
        ref = {"mode": mode, "n": len(R), "links": {}}
        for name in {k for r in R for k in r["links"]}:
            rr = [r for r in R if name in r["links"]]
            rs = [r["links"][name] for r in rr]
            if len(rs) < 3:
                continue
            P = np.array([x["prof"] for x in rs])
            prof = np.median(P, axis=0)
            # szum liczony tak jak decyzja: profil z 2 kolejnych sekund vs mediana POZOSTAŁYCH rekordów
            pairs = [(i, i + 1) for i in range(len(rr) - 1) if rr[i + 1]["t"] - rr[i]["t"] <= 1.5 * HOP_S]
            groups = pairs if len(pairs) >= 3 else [(i,) for i in range(len(P))]
            dev = []
            for g in groups:
                rest = np.delete(P, list(g), 0) if len(P) - len(g) >= 2 else P
                dev.append(1 - np.corrcoef(P[list(g)].mean(0), np.median(rest, axis=0))[0, 1])
            dev = np.array(dev)
            noise = max(float(np.percentile(dev, 90)), 1.5 * float(np.median(dev)), 1e-4)
            ref["links"][name] = {"prof": prof, "dev_noise": noise,
                                  "mi": float(np.median([x["mi"] for x in rs])),
                                  "rssi": float(np.median([x["rssi"] for x in rs])),
                                  "rate": float(np.median([x["n"] for x in rs]))}
        E = np.concatenate([r["E"] for r in R if r.get("E")]) if any(r.get("E") for r in R) else np.array([])
        D = np.concatenate([r["d"] for r in R if r.get("d")]) if any(r.get("d") for r in R) else np.array([])
        if not len(E) or self.primary not in ref["links"]:
            return None
        ref["E"] = float(np.median(E))
        H = np.concatenate([r["Eh"] for r in R if r.get("Eh")]) if any(r.get("Eh") for r in R) else np.array([])
        ref["Eh"] = float(np.median(H)) if len(H) else None
        Lo = np.concatenate([r["El"] for r in R if r.get("El")]) if any(r.get("El") for r in R) else np.array([])
        ref["El"] = float(np.median(Lo)) if len(Lo) else None
        ref["d_noise"] = max(float(np.percentile(D, 99)), 1e-4) if len(D) >= 10 else None
        return ref

    def _consistent(self, R):
        """Spójna większość: odrzuca rekordy, których profil odstaje od mediany (np. pierwsze sekundy z osobą)."""
        R = [r for r in R if self.primary in r["links"]]
        if len(R) < 5:
            return R
        P = np.array([r["links"][self.primary]["prof"] for r in R])
        m0 = np.median(P, axis=0)
        d = np.array([1 - np.corrcoef(p, m0)[0, 1] for p in P])
        keep = d <= 3 * np.median(d) + 1e-6
        return [r for r, k in zip(R, keep) if k]

    # ------------------------------------------------------------ cechy bieżącej sekundy
    def _record(self, now):
        rec = {"t": now, "links": {}}
        for l in self.links.values():
            tt, cc, rr = l.window(now - 4.0, now)
            if len(tt) < 4:
                continue
            a, _ = dsp.hampel(dsp.normalized_amp(cc), k=5)
            m = tt > now - HOP_S
            if m.sum() < 3:
                continue
            seg = a[m]
            rec["links"][l.name] = {"prof": seg.mean(0), "mi": float((seg.std(0) / np.maximum(seg.mean(0), 1e-9)).mean()),
                                    "n": int(m.sum()), "rssi": float(rr[m].mean())}
        pl = self.links_primary()
        tt, cc, _ = pl.window(now - DOP_WIN_S, now)
        if len(tt) >= 60 and tt[-1] - tt[0] > 3.0:
            a, _ = dsp.hampel(dsp.normalized_amp(cc), k=5)
            tn, x, _ = dsp.resample(tt, a, FS_D, max_gap=0.25)
            x = dsp.butter_filter(x, FS_D, lo=0.5, order=3)
            pcs, _, _ = dsp.pca(x, 3)
            S = None
            for k in range(pcs.shape[1]):
                f, ts, Sk = signal.spectrogram(pcs[:, k], FS_D, nperseg=32, noverlap=28, mode="psd")
                S = Sk if S is None else S + Sk
            band = f >= 1.0
            E = S[band].sum(0)
            cum = np.cumsum(S[band], axis=0) / np.maximum(E, 1e-18)
            f85 = f[band][np.argmax(cum >= 0.85, axis=0)]
            ft = ts + tn[0]
            sel = (ft > now - DOP_LAG_S - HOP_S) & (ft <= now - DOP_LAG_S)
            rec["E"], rec["f85"], rec["ft"] = E[sel].tolist(), f85[sel].tolist(), ft[sel].tolist()
            rec["Eh"] = S[f >= BAND_HI].sum(0)[sel].tolist()
            rec["El"] = S[(f >= BAND_LO[0]) & (f < BAND_LO[1])].sum(0)[sel].tolist()
            # skokowa zmiana profilu w punkcie c: korelacja profili 1.25 s przed i po (opóźnienie 1.45 s)
            d, dt = [], []
            for c in np.arange(now - 1.45 - HOP_S + 0.1, now - 1.45 + 1e-9, 0.1):
                i0, i1, i2, i3 = np.searchsorted(tt, [c - 1.45, c - 0.2, c + 0.2, c + 1.45])
                if i1 - i0 >= 5 and i3 - i2 >= 5:
                    d.append(float(1 - np.corrcoef(a[i0:i1].mean(0), a[i2:i3].mean(0))[0, 1]))
                    dt.append(float(c))
            rec["d"], rec["dt"] = d, dt
        while self.foreign and self.foreign[0][0] < now - 5:
            self.foreign.popleft()
        rec["foreign"] = (sum(x[1] for x in self.foreign) / len(self.foreign)) if self.foreign else 0.0
        return rec

    def _dev2(self, rec, ref, name, now):
        """Zmiana profilu łącza `name` (2 s) względem podstawy, w jednostkach szumu podstawy tego łącza."""
        if name not in rec["links"] or name not in ref["links"]:
            return None
        prof = [rec["links"][name]["prof"]]
        if self.history and name in self.history[-1]["links"] and now - self.history[-1]["t"] < 1.5 * HOP_S:
            prof.append(self.history[-1]["links"][name]["prof"])
        rl = ref["links"][name]
        return float((1 - np.corrcoef(np.mean(prof, 0), rl["prof"])[0, 1]) / rl["dev_noise"])

    def _frames(self, rec, t0):
        """Ramki Dopplera od t0: energia, f85, czas, energia górnego pasma i pasma chodu, szum tej sekundy (z)."""
        E, F, T, H, L, Z = [], [], [], [], [], []
        for r in list(self.history) + [rec]:
            if r.get("ft") and r["t"] >= t0:
                nan = [np.nan] * len(r["E"])
                E += r["E"]; F += r["f85"]; T += r["ft"]; H += r.get("Eh") or nan; L += r.get("El") or nan
                Z += [r.get("z", 0.0)] * len(r["E"])
        return np.array(E), np.array(F), np.array(T), np.array(H), np.array(L), np.array(Z)

    @staticmethod
    def _noise(H, L, ref):
        """(hi, n): energia górnego pasma / pusta sala (mediana okna) i szum szerokopasmowy n (× pustej sali);
        (None, 0) przy starej podstawie bez Eh/El."""
        ok = np.isfinite(H) & np.isfinite(L) if len(H) else np.zeros(0, bool)
        if not (ref.get("Eh") and ref.get("El") and ok.any()):
            return None, 0.0
        hi, lo = float(np.median(H[ok]) / ref["Eh"]), float(np.median(L[ok]) / ref["El"])
        return hi, max(0.0, (hi - 1) - NOISE_ALPHA * (lo - 1)) / (1 - NOISE_ALPHA)

    # ------------------------------------------------------------ krok
    def step(self, now):
        out = {"t": now, "time": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S.%f")[:-5],
               "flags": {}, "events": [], "anomalies": []}
        if not self.locked:
            out["mode"] = "identyfikacja łączy"
            return out
        pl = self.links_primary()
        if pl.last_t is None or now - pl.last_t > 2.0:
            out["mode"] = self.prev_mode or "kalibracja"
            out["anomalies"].append(f"brak pakietów na łączu głównym {self.primary} od "
                                    f"{(now - pl.last_t) if pl.last_t else float('inf'):.0f} s")
            return self._finish(out, None)
        while self.history and self.history[0]["t"] < now - self.hist_s:
            self.history.popleft()
        rec = self._record(now)
        self.t_first = now if self.t_first is None else self.t_first
        if self.calib_s > 0 and not self.calib_done:
            if self.calib_end is None:
                self.calib_end = now + self.calib_s
            if now < self.calib_end:                       # kalibracja: sala z założenia pusta
                rec["state"] = "empty" if rec.get("ft") else None
                out["mode"] = f"kalibracja pustej sali, zostało {self.calib_end - now:.0f} s"
                out["kalibracja"] = {"etap": "pusta", "zostalo": round(self.calib_end - now, 1), "razem": self.calib_s}
                return self._finish(out, rec)
            self._finish_calibration(now)
            if self.walk_s > 0:
                if self.baseline is None:
                    self.log("! kalibracja z osobą pominięta (brak kalibracji pustej sali)")
                else:
                    self.walk_phase = "czekam"
                    self.log("# kalibracja z osobą: wejdź do sali i potwierdź (przycisk w panelu albo Enter w terminalu)")
        if self.walk_phase in ("czekam", "osoba"):
            cmd, self._walk_cmd = self._walk_cmd, None
            if cmd is None and self.walk_phase == "czekam" and self.walk_auto_s is not None \
                    and now >= self.t_first + self.walk_auto_s:
                cmd = "dalej"
            if cmd == "pomin":
                self.walk_phase = "gotowe"
                self.log("# kalibracja z osobą pominięta przez operatora – progi domyślne")
            elif cmd == "dalej" and self.walk_phase == "czekam":
                self.walk_phase, self.walk_end, self.walk_samples = "osoba", now + self.walk_s, []
                self.log(f"# kalibracja z osobą: chodź po całej sali przez {self.walk_s:.0f} s")
        if self.walk_phase == "czekam":                    # stoimy, aż osoba kalibrująca potwierdzi
            rec["state"] = "kalibracja_osoba"
            out["mode"] = "kalibracja: czekam na osobę kalibrującą – wejdź do sali i potwierdź"
            out["kalibracja"] = {"etap": "czekam"}
            return self._finish(out, rec)
        ref = self.reference(now)
        if ref is None or self.primary not in rec["links"] or not rec.get("ft"):
            out["mode"] = "kalibracja"
            out["ref_s"] = len(self.history)
            rec["state"] = None
            return self._finish(out, rec)
        out["mode"], out["ref_s"] = ref["mode"], ref["n"]

        # --- obecność statyczna (profil z 2 s)
        prof = [rec["links"][self.primary]["prof"]]
        if self.history and self.primary in self.history[-1]["links"] and now - self.history[-1]["t"] < 1.5 * HOP_S:
            prof.append(self.history[-1]["links"][self.primary]["prof"])
        rp = ref["links"][self.primary]
        dev = (1 - np.corrcoef(np.mean(prof, 0), rp["prof"])[0, 1]) / rp["dev_noise"]

        # --- ruch (Doppler)
        E4, F4, _, H4, L4, _ = self._frames(rec, now - WIN_MOVE_S)
        E6, _, _, H6, L6, _ = self._frames(rec, now - WIN_MULTI_S)
        # szum szerokopasmowy (× pustej sali) odejmowany od energii ruchu – patrz NOISE_ALPHA
        (hi4, z4), (_, z6) = self._noise(H4, L4, ref), self._noise(H6, L6, ref)
        r4 = E4 / ref["E"] - z4
        act4 = r4 > T_ACTIVE_E
        af = float(act4.mean()) if len(E4) else 0.0
        er4 = float(np.median(r4)) if len(E4) else 0.0
        er6 = float(np.median(E6) / ref["E"] - z6) if len(E6) else 0.0
        # obecność i "pewnie pusto": energia BEZ odejmowania szumu – drobne ruchy siedzącej osoby (pisanie, gesty) dają
        # widmo podobne do szumu i korekta je wycinała (osoba przy laptopie niewidoczna, a jej sekundy wchłaniane do podstawy)
        r4raw = E4 / ref["E"]
        af_raw = float((r4raw > T_ACTIVE_E).mean()) if len(E4) else 0.0
        er4_raw = float(np.median(r4raw)) if len(E4) else 0.0
        speed = float(np.percentile(F4[act4], 90) * LAMBDA) if act4.sum() >= 3 else None
        speed50 = float(np.median(F4[act4]) * LAMBDA) if act4.sum() >= 3 else None
        devs = [d for d in (self._dev2(rec, ref, n, now) for n in ref["links"]) if d is not None]
        dev_min = min(devs) if len(devs) >= 2 else None      # najmniej zaburzone łącze
        rec["af"] = float((np.array(rec["E"]) / ref["E"] - z4 > T_ACTIVE_E).mean()) if rec["E"] else 0.0
        rec["z"] = z4

        # surowe wyniki tej sekundy
        mov_hist = [r["er"] for r in self.history if r.get("state") == "moving" and r.get("er")]
        rel = er4 / np.median(mov_hist) if len(mov_hist) >= 20 else 0
        if self.walk_phase == "osoba":                     # kalibracja z osobą: zbieraj energię chodu, bez decyzji
            if af >= T_MOVING_ACTIVE:
                self.walk_samples.append((er6, hi4, dev_min))
            rec["state"], rec["er"] = "kalibracja_osoba", er4
            if now < self.walk_end:
                out["mode"] = f"kalibracja z osobą: chodź po całej sali, zostało {self.walk_end - now:.0f} s"
                out["kalibracja"] = {"etap": "osoba", "zostalo": round(self.walk_end - now, 1), "razem": self.walk_s,
                                     "chod_s": len(self.walk_samples)}
                out["features"] = {"dev_ratio": _f(dev, 1), "active_fraction": _f(af, 2), "energy_ratio_4s": _f(er4, 2),
                                   "energy_ratio_6s": _f(er6, 2), "path_speed_p90": _f(speed, 2),
                                   "path_speed_p50": _f(speed50, 2), "dev_min_links": _f(dev_min, 2), "hi_ratio": _f(hi4, 2)}
                return self._finish(out, rec)
            self._finish_walk(now)
        raw = {"obecnosc": dev > T_PRESENCE_DEV or af_raw >= T_PRESENCE_ACTIVE or er4_raw >= T_PRESENCE_ENERGY,
               "ruch": af >= T_MOVING_ACTIVE,
               "wiele_osob": er6 >= self.t_multi}
        # więcej niż 1 osoba bez ruchu: wszystkie łącza wyraźnie zaburzone (tylko z kalibracji z osobą)
        # (osobne potwierdzanie: pojedyncze sekundy nie mogą podtrzymywać flagi przez jej 10-sekundowe wygaszanie)
        static_multi = self.deb_static.update(STATIC_MULTI and self.t_static is not None and dev_min is not None
                                              and not raw["ruch"] and dev_min >= self.t_static)
        raw["wiele_osob"] = raw["wiele_osob"] or static_multi
        if hi4 is not None and not raw["ruch"]:
            self.hi_still.append((now, hi4))
        while self.hi_still and self.hi_still[0][0] < now - HI_FLOOR_S:
            self.hi_still.popleft()
        if len(self.hi_still) >= 5:
            self.hi_floor = float(np.median([h for _, h in self.hi_still]))
        fast = (hi4 or 0) - max(0.0, self.hi_floor - 1.0)
        votes = int(er6 >= self.t_wzm_e) + WZM_HI_VOTES * int(fast >= self.t_wzm_h) + int(rel >= T_WZM_REL)
        raw["wzmozony"] = raw["ruch"] and votes >= WZM_VOTES
        # potwierdzone stany (N kolejnych zgodnych sekund)
        st = {k: self.deb[k].update(v) for k, v in raw.items()}
        moving = st["ruch"]
        self.present = st["obecnosc"] or moving
        multi = self.present and st["wiele_osob"]
        wzm = moving and st["wzmozony"]
        out["raw"] = raw
        if self.was_present and not self.present:
            last_move = max((r["t"] for r in self.history if r.get("state") == "moving"), default=None)
            if last_move is not None and now - last_move <= 20:
                out["events"].append({"t": last_move, "event": "wszyscy_wyszli", "energy_after": None,
                                      "doors": [], "from_empty": False})
        self.was_present = self.present
        out["af_sec"] = rec["af"]
        sure_empty = dev < 0.5 * T_PRESENCE_DEV and af_raw < 0.05 and er4_raw < 1.3
        rec["state"] = "moving" if moving else "present" if self.present else "empty" if sure_empty else "uncertain"
        rec["er"] = er4
        F = out["flags"]
        F.update(nikogo_nie_ma=not self.present, ktos_jest=self.present, ktos_idzie=moving,
                 wiecej_niz_jedna_osoba=multi, idzie_wiecej_niz_jedna=moving and multi, wzmozony_ruch=wzm)
        out["features"] = {"dev_ratio": _f(dev, 1), "active_fraction": _f(af, 2), "energy_ratio_4s": _f(er4, 2),
                           "energy_ratio_6s": _f(er6, 2), "path_speed_p90": _f(speed, 2), "rel_to_typical_motion": _f(rel, 2),
                           "path_speed_p50": _f(speed50, 2), "dev_min_links": _f(dev_min, 2), "wzm_votes": votes,
                           "hi_ratio": _f(hi4, 2), "noise": _f(z4, 2), "hi_floor": _f(self.hi_floor, 2),
                           "energy_ratio_4s_raw": _f(er4_raw, 2), "multi_static": bool(static_multi)}
        for name, rl in ref["links"].items():                      # cechy wszystkich łączy (diagnostyka)
            if name in rec["links"]:
                cur = rec["links"][name]
                out["features"][f"dev1s_{name}"] = _f((1 - np.corrcoef(cur["prof"], rl["prof"])[0, 1]) / rl["dev_noise"], 2)
                out["features"][f"mi_{name}"] = _f(cur["mi"] / max(rl["mi"], 1e-9), 3)
                out["features"][f"rssi_{name}"] = _f(cur["rssi"] - rl["rssi"], 1)

        # --- zdarzenia skokowe (drzwi)
        if ref["d_noise"] and rec.get("d"):
            d, dt = np.array(rec["d"]), np.array(rec["dt"])
            for i in np.where(d > T_DOOR * ref["d_noise"])[0]:
                if not self.doors or dt[i] - self.doors[-1] > 1.5:
                    self.doors.append(float(dt[i]))
                    out.setdefault("doors_new", []).append(float(dt[i]))
        self.doors = [x for x in self.doors if x > now - 60]

        # --- wejścia (ta sama reguła co flags.py, na osi 0.5 s z ostatnich 25 s)
        self._entries(rec, ref, now, out)

        # --- anomalie
        self._anomalies(rec, ref, now, out, dev, moving, speed, multi)
        return self._finish(out, rec)

    def _confirm_anomalies(self, found, out):
        """found: lista (klucz, tekst). Anomalia pojawia się po DEBOUNCE['anomalia']['on'] kolejnych sekundach
        i znika po ['off'] kolejnych sekundach nieobecności (zdarzenia jednorazowe – od razu)."""
        n_on, n_off = DEBOUNCE["anomalia"]["on"], DEBOUNCE["anomalia"]["off"]
        cur = dict(found)
        for k in set(self.anom_count) | set(cur) | set(self.anom_active):
            if k in cur:
                self.anom_count[k] += 1
                self.anom_miss[k] = 0
                if k.startswith(ANOM_IMMEDIATE) or self.anom_count[k] >= n_on:
                    self.anom_active[k] = cur[k]
            else:
                self.anom_count.pop(k, None)
                if k in self.anom_active:
                    self.anom_miss[k] = self.anom_miss.get(k, 0) + 1
                    if k.startswith(ANOM_IMMEDIATE) or self.anom_miss[k] >= n_off:
                        del self.anom_active[k]
                        self.anom_miss.pop(k, None)
        out["anomalies"] += list(self.anom_active.values())
        out["anomaly_keys"] = sorted(self.anom_active)

    def _entries(self, rec, ref, now, out):
        E, _, T, _, _, Z = self._frames(rec, now - 25)
        if len(T) < 20:
            return
        E = np.maximum(E - Z * ref["E"], 0.0)            # bez szumu szerokopasmowego (jak w step)
        b0 = np.floor((T[0]) / BIN_S) * BIN_S
        bins = np.arange(b0, T[-1] - BIN_S / 2, BIN_S)
        act = E > T_ACTIVE_E * ref["E"]
        tl = []
        for b in bins:
            m = (T >= b) & (T < b + BIN_S)
            tl.append(float(act[m].mean()) if m.any() else 0.0)
        found = detect_entry(tl, bins, T, E, ref["E"], self.doors, self.t_multi)
        for e in found:
            prev = next((x for x in self.entries if abs(x["t_start"] - e["t_start"]) <= 1.0), None)
            before = [r for r in self.history if e["t_start"] - 5 <= r["t"] < e["t_start"] - 0.5]
            prior_empty = len(before) >= 3 and sum(r.get("state") in ("empty", "uncertain") for r in before) >= 0.75 * len(before)
            # kierunku (wejście/wyjście) przy osobach w sali nie da się wiarygodnie ustalić z 2 łączy –
            # wejście zgłaszamy tylko do pustego pokoju, resztę jako "ruch po bezruchu"
            if prior_empty:
                desc = "weszlo_wiecej_niz_jedna" if e["multi"] else "weszla_jedna_osoba"
            else:
                desc = "ruch_po_bezruchu"
            ev = {"t": e["t_start"], "event": desc, "energy_after": e["energy_after"], "doors": e["door_events"],
                  "from_empty": prior_empty}
            if prev is None:
                self.entries.append({"t_start": e["t_start"], "multi": e["multi"], "shown": now, "entry": prior_empty})
                out["events"].append(ev)
            elif prev["entry"] and e["multi"] and not prev["multi"] and now - prev["t_start"] < 15:
                prev["multi"], prev["shown"] = True, now
                ev["event"] = "weszlo_wiecej_niz_jedna"
                ev["update"] = True
                out["events"].append(ev)
        self.entries = [x for x in self.entries if x["t_start"] > now - 60]
        recent = [x for x in self.entries if now - x["shown"] <= EVENT_HOLD_S and x["entry"]]
        out["flags"]["weszlo_wiecej_niz_jedna"] = any(x["multi"] for x in recent)
        out["flags"]["weszla_jedna_osoba"] = any(not x["multi"] for x in recent) and not out["flags"]["weszlo_wiecej_niz_jedna"]

    def _static_run(self, state, now):
        n = 0
        for r in reversed(self.history):
            if r.get("state") != state or (r.get("af") or 0) >= T_PRESENCE_ACTIVE:
                break
            n += 1
        return n * HOP_S

    def _anomalies(self, rec, ref, now, out, dev, moving, speed, multi):
        found = []
        lp = rec["links"][self.primary]
        rp = ref["links"][self.primary]
        if rp["rate"] >= 10 and lp["n"] < 0.6 * rp["rate"]:
            found.append(("spadek_pakietow", f"spadek pakietów na {self.primary}: {lp['n']}/s (zwykle {rp['rate']:.0f}/s)"))
        for l in self.links.values():
            if l.name != self.primary and l.n_total > 50 and l.last_t is not None and now - l.last_t > 5:
                found.append((f"brak_pakietow_{l.name}", f"brak pakietów na {l.name} od {now - l.last_t:.0f} s"))
        if abs(lp["rssi"] - rp["rssi"]) >= 3:
            found.append(("rssi_podstawa", f"RSSI {self.primary} zmienione o {lp['rssi'] - rp['rssi']:+.0f} dB względem podstawy"
                      + (" (zasłonięcie / ktoś przy antenie)" if self.present else " (zmiana tła)")))
        recent = [r for r in self.history if r["t"] >= now - 60 and self.primary in r["links"]]
        if len(recent) >= 20:
            med = np.median([r["links"][self.primary]["rssi"] for r in recent])
            if abs(lp["rssi"] - med) >= 4 and abs(lp["rssi"] - rp["rssi"]) < 3:
                found.append(("rssi_nagla", f"nagła zmiana RSSI o {lp['rssi'] - med:+.0f} dB względem ostatniej minuty"))
        if rec["foreign"] > 0.3:
            found.append(("obcy_nadawcy", f"{100 * rec['foreign']:.0f}% pakietów od obcych nadawców (zakłócenia na kanale)"))
        if rec.get("z", 0.0) >= T_NOISE_Z and not moving:
            found.append(("szum_szerokopasmowy", f"szum szerokopasmowy w kanale (~{rec['z'] + 1:.0f}× pustej sali w całym paśmie, "
                          "bez ruchu) – zakłócenia radiowe albo niestabilny odbiornik; flagi ruchu i wzmożenia mniej pewne"))
        if self.doors and now - self.doors[-1] <= 3 and not moving and not any(
                r.get("state") == "moving" for r in self.history if r["t"] >= self.doors[-1] - 2):
            found.append(("skok_kanalu", f"skokowa zmiana kanału bez ruchu ({datetime.fromtimestamp(self.doors[-1]).strftime('%H:%M:%S')}) – drzwi? przestawienie?"))
        if dev > 100 and not moving:
            found.append(("duza_zmiana_kanalu", f"bardzo duża trwała zmiana kanału ({dev:.0f}× szumu podstawy) bez ruchu – ktoś tuż przy antenie "
                      f"lub przestawione urządzenie"))
        for l in self.links.values():
            if l.name == self.primary or l.name not in rec["links"] or l.name not in ref["links"]:
                continue
            r = rec["links"][l.name]["mi"] / max(ref["links"][l.name]["mi"], 1e-9)
            if r > 2.0 and not moving:
                found.append((f"ruch_poza_lacze_{l.name}", f"{l.name} widzi ruch (×{r:.1f}), łącze główne nie – ruch poza strefą łącza głównego"))
        # przestawienie podstawy przy trwałej zmianie tła
        if self.present and not moving:
            run = self._static_run("present", now)
            if run >= REANCHOR_S:
                for r in self.history:
                    if r["t"] >= now - run:
                        r["state"] = "empty"
                rec["state"] = "empty"
                self.present = False
                for d in self.deb.values():
                    d.reset(False)
                found.append(("zmiana_otoczenia", f"zmiana otoczenia: {run:.0f} s trwałej zmiany kanału bez ruchu – nowa podstawa"))
        self._confirm_anomalies(found, out)

    def _finish(self, out, rec):
        if rec is not None:
            self.history.append(rec)
        if out.get("mode") != self.prev_mode:
            out["mode_changed"] = True
            self.prev_mode = out.get("mode")
        return out
