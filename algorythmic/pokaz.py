#!/usr/bin/env python3
"""Pokaz z nagrania: wskazany CSV / folder nagrań (+ opcjonalnie plik wideo) odtwarzany w panelu w pętli.

Nic nie jest zapisywane jako „zdarzenie” w systemie – to tylko tryb prezentacji. Na tym samym strumieniu
pakietów (ten sam proces Pythona co panel) liczone są naraz:
  * silnik flag `rt_engine` (ktoś jest, więcej niż 1 osoba, ktoś idzie, wzmożony ruch, wejścia, anomalie),
  * mapa stref esp_workshop (`live_map.Live`: heatmapa RTI + model stref) – przez `zones.py`.

Wynik (oś czasu względem początku nagrania) trafia do pamięci panelu i do pamięci podręcznej
`state/pokaz/<skrót>.json`, więc ponowne wczytanie tych samych danych jest natychmiastowe.

    .venv/bin/python pokaz.py ../esp_workshop/data/lezaki5            # samo przeliczenie (test)
    .venv/bin/python panel.py --pokaz ../esp_workshop/data/lezaki5 --wideo film.mp4   # panel z pokazem
"""
import argparse
import collections
import glob
import hashlib
import json
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(ROOT)
sys.path.insert(0, ROOT)
import rt_engine as E  # noqa: E402
from rt_sources import ReplaySource  # noqa: E402

CACHE = os.path.join(ROOT, "state", "pokaz")
VERSION = 5
ZSTEP = 0.12        # krok klatek mapy stref [s]: bufor kroczący, każda klatka bierze ostatnie HEAT_WIN s
HEAT_WIN = 2.0      # okno heatmapy i pozycji [s]; model stref liczy na oknie z treningu (2 s)
HEAT_MED = 3        # mediana wyników łączy z tylu ostatnich klatek (0,36 s; usuwa pojedyncze szpilki)
VIDEO_EXT = (".mp4", ".webm", ".mov", ".m4v", ".ogv", ".mkv")


def resolve(path):
    """Ścieżka podana przez użytkownika: bezwzględna, albo względna do repo / algorythmic / esp_workshop."""
    path = os.path.expanduser((path or "").strip().strip('"').strip("'"))
    if not path:
        return None
    if os.path.isabs(path):
        return path if os.path.exists(path) else None
    for base in (os.getcwd(), REPO, ROOT, os.path.join(REPO, "esp_workshop")):
        p = os.path.normpath(os.path.join(base, path))
        if os.path.exists(p):
            return p
    return None


def csv_files(path):
    """Pliki nagrań CSI: jeden plik albo wszystkie CSV w folderze (bez labels.csv i folderów '_…')."""
    if os.path.isfile(path):
        return [path]
    out = []
    for f in sorted(glob.glob(os.path.join(path, "**", "*.csv"), recursive=True)):
        rel = os.path.relpath(f, path).split(os.sep)
        if os.path.basename(f) == "labels.csv" or any(p.startswith("_") for p in rel[:-1]):
            continue
        out.append(f)
    return out


def find_session(path):
    """Folder sesji esp_workshop (z session.json) dla pliku/folderu – sam folder albo do 2 poziomów wyżej."""
    p = path if os.path.isdir(path) else os.path.dirname(path)
    for _ in range(3):
        if os.path.exists(os.path.join(p, "session.json")):
            return p
        p = os.path.dirname(p)
    return None


def suggestions():
    """Podpowiedzi dla pola ścieżki: sesje z esp_workshop/data i ich podfoldery etykiet."""
    out = []
    data = os.path.join(REPO, "esp_workshop", "data")
    for s in sorted(glob.glob(os.path.join(data, "*", "session.json"))):
        d = os.path.dirname(s)
        out.append(os.path.relpath(d, REPO))
        out += [os.path.relpath(x, REPO) for x in sorted(glob.glob(os.path.join(d, "*")))
                if os.path.isdir(x) and not os.path.basename(x).startswith("_") and glob.glob(os.path.join(x, "*.csv"))]
    for v in sorted(glob.glob(os.path.join(REPO, "**", "*"), recursive=True)):
        if v.lower().endswith(VIDEO_EXT) and "/.venv/" not in v and "/node_modules/" not in v:
            out.append(os.path.relpath(v, REPO))
    return out


def video_duration(path):
    """Długość wideo [s]: atom mvhd (mp4/mov/m4v), a gdy się nie da – ffprobe. None, gdy nieznana."""
    try:
        with open(path, "rb") as fh:
            def atoms(end):
                while fh.tell() + 8 <= end:
                    start = fh.tell()
                    size, typ = int.from_bytes(fh.read(4), "big"), fh.read(4)
                    if size == 1:
                        size = int.from_bytes(fh.read(8), "big")
                    elif size == 0:
                        size = end - start
                    if size < 8:
                        return
                    yield typ, start, size, fh.tell()
                    fh.seek(start + size)
            fh.seek(0, 2)
            total = fh.tell()
            fh.seek(0)
            for typ, start, size, body in atoms(total):
                if typ == b"moov":
                    fh.seek(body)
                    for t2, s2, z2, b2 in atoms(start + size):
                        if t2 == b"mvhd":
                            fh.seek(b2)
                            ver = fh.read(4)[0]
                            if ver == 1:
                                fh.read(16)
                                ts, du = int.from_bytes(fh.read(4), "big"), int.from_bytes(fh.read(8), "big")
                            else:
                                fh.read(8)
                                ts, du = int.from_bytes(fh.read(4), "big"), int.from_bytes(fh.read(4), "big")
                            return du / ts if ts else None
    except (OSError, IndexError):
        pass
    try:
        import subprocess
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=10)
        return float(r.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _session_meta(sess):
    try:
        return json.load(open(os.path.join(sess, "session.json")))
    except (OSError, ValueError):
        return {}


def _macs(meta):
    return sorted((n.get("id"), (n.get("mac") or "").upper()) for n in (meta.get("layout") or {}).get("nodes", []))


def empty_room_files(files, sess, pusta=None):
    """Nagrania pustej sali do kalibracji obu algorytmów (prefiks przed właściwym nagraniem).
    Kolejność: wskazane `pusta` -> folder 'pusty' tej sesji -> gdy samo odtwarzane nagranie JEST tym 'pusty'
    (np. sesja „pokaz” nagrana jako jedna etykieta) – 'pusty' z najbliższej wcześniejszej sesji o tym samym układzie
    płytek (te same MAC). Zwraca (pliki, opis) albo ([], None)."""
    if pusta:
        p = resolve(pusta)
        if not p:
            raise ValueError(f"nie ma nagrania pustej sali: {pusta}")
        return csv_files(p), os.path.relpath(p, REPO) if p.startswith(REPO) else p
    if not sess:
        return [], None
    own = csv_files(os.path.join(sess, "pusty")) if os.path.isdir(os.path.join(sess, "pusty")) else []
    played = {os.path.abspath(f) for f in files}
    if own and not played <= {os.path.abspath(f) for f in own}:
        return own, os.path.relpath(os.path.join(sess, "pusty"), REPO)
    meta = _session_meta(sess)
    me, created = _macs(meta), meta.get("created", "")
    cands = []
    for s in glob.glob(os.path.join(os.path.dirname(sess), "*", "session.json")):
        d = os.path.dirname(s)
        m = _session_meta(d)
        if d != sess and _macs(m) == me and glob.glob(os.path.join(d, "pusty", "*.csv")):
            c = m.get("created", "")
            cands.append((c <= created, c if c <= created else "~" + c, d))   # najpierw wcześniejsze, najbliższe
    if not cands:
        return [], None
    d = max(cands)[2]
    return csv_files(os.path.join(d, "pusty")), os.path.relpath(os.path.join(d, "pusty"), REPO)


def _key(files, calib_s):
    h = hashlib.sha1(f"v{VERSION}|{calib_s}|{ZSTEP}|{HEAT_WIN}|{HEAT_MED}".encode())
    for f in files:
        st = os.stat(f)
        h.update(f"{os.path.abspath(f)}|{st.st_size}|{st.st_mtime_ns}".encode())
    return h.hexdigest()[:16]


def _jsonable(o):
    return o.item() if hasattr(o, "item") else str(o)


# ------------------------------------------------------------------ silnik flag (osoby / ruch)
def _engine_pass(pkts, t0, dur, calib_s, log, prefix=()):
    """Opcjonalny prefiks pustej sali (kalibracja), potem dwa przebiegi po tych samych danych: pierwszy rozgrzewa
    silnik (łącza, podstawa, historia), wynik bierzemy z drugiego – każda pętla pokazu wygląda tak samo."""
    eng = E.Engine(log=log, calib_s=calib_s)
    gap = 0.05
    shift = dur + gap
    outs, prev = [], {}
    next_hop = None
    stream = [(t, p, -1) for t, p in prefix] + [(t, p, 0) for t, p in pkts] + [(t + shift, p, 1) for t, p in pkts]
    for t, p, k in stream:
        next_hop = t + E.HOP_S if next_hop is None else next_hop
        while t >= next_hop:
            out = eng.step(next_hop)
            rates = {}
            for l in eng.links.values():
                rates[l.name] = l.n_total - prev.get(l.name, l.n_total)
                prev[l.name] = l.n_total
            if k == 1 and next_hop >= t0 + shift:
                f = out.get("features") or {}
                outs.append({"t": round(next_hop - t0 - shift, 3), "mode": out.get("mode") or "",
                             "flags": out.get("flags", {}), "events": out.get("events", []),
                             "anomalies": out.get("anomalies", []), "anomaly_keys": out.get("anomaly_keys", []),
                             "features": {k2: f.get(k2) for k2 in ("active_fraction", "energy_ratio_4s",
                                                                   "energy_ratio_6s", "dev_ratio", "path_speed_p90")},
                             "lacza": rates})
            next_hop += E.HOP_S
        eng.ingest(p._replace(t=t))
    return outs, (eng.links_primary().name if eng.locked else None)


# ------------------------------------------------------------------ mapa stref (esp_workshop)
def _rows(pkts):
    return [(t, p.rx, f"CSI_DATA,{p.role},{p.mac},{p.rssi},[{' '.join(map(str, p.raw.tolist()))} ]") for t, p in pkts]


def _zones_pass(pkts, t0, files, sess, calib_s, log, prefix=(), prefix_desc=None):
    import zones
    from csi_common import load_layout, prepare_layout
    model_path = zones.ensure_model()
    lay = None
    if sess:
        meta = json.load(open(os.path.join(sess, "session.json")))
        if "layout" in meta:
            lay = prepare_layout(meta["layout"])
    lay = lay or load_layout(os.path.join(zones.ESP, "layout.json"))
    L = zones._live(lay, model_path)          # model stref: okno z treningu (2 s)
    H = zones._live(lay, model_path)          # heatmapa i pozycja: krótsze okno = szybsza reakcja
    H.model, H.window = None, HEAT_WIN        # te same łącza i maski podnośnych, bez klasyfikatora
    rows = _rows(pkts)
    base_src = None
    if prefix:
        try:
            pr = _rows(prefix)
            L.base = zones.baseline_from_rows(pr, L, pr[-1][0] + 1)
            H.base = zones.baseline_from_rows(pr, H, pr[-1][0] + 1)
            base_src = f"pusta sala: {prefix_desc}"
        except BaseException as e:            # noqa: BLE001 – brak łączy modelu w nagraniu pustej sali
            log(f"! podstawa z {prefix_desc} nieudana ({e}) – biorę początek nagrania")
    if base_src is None:
        cs = calib_s or 10.0
        L.base = zones.baseline_from_rows(rows, L, rows[0][0] + cs)
        H.base = zones.baseline_from_rows(rows, H, rows[0][0] + cs)
        base_src = f"pierwsze {cs:.0f} s nagrania (pusta sala)"
    frames = _zone_frames(L, H, rows, t0)
    vmax = max(L.th_presence * 2, float(np.percentile([max(max(r) for r in f["img"]) for f in frames], 90))) if frames else 5
    return {"step": ZSTEP, "okno_mapy": HEAT_WIN, "okno_modelu": L.window, "grid": zones.GRID, "vmax": round(vmax, 2),
            "prog": L.th_presence, "podstawa": base_src, **zones._layout_json(lay), "frames": frames}


def _zone_frames(L, H, rows, t0):
    """Klatki co ZSTEP s: heatmapa/pozycja/łącza z H (okno HEAT_WIN), strefa z modelu L (okno z treningu).
    Ta sama matematyka co live_map.Live.step, tylko gęściej i z krótszym oknem dla obrazu."""
    import zones
    out, i = [], 0
    if not rows:
        return out
    now = [rows[0][0]]
    L.clock = H.clock = lambda: now[0]
    L.proba_hist = collections.deque(maxlen=max(1, round(0.5 / ZSTEP)))   # wygładzanie modelu: 0,5 s
    hist = collections.deque(maxlen=HEAT_MED)
    H.t_first = rows[0][0]
    while now[0] < rows[-1][0]:
        now[0] += ZSTEP
        j = i
        while j < len(rows) and rows[j][0] <= now[0]:
            j += 1
        L.ingest(rows[i:j])
        H.ingest(rows[i:j])
        i = j
        L.step()
        img, pos, scores = _heat_step(H, hist)
        z = L.state.get("zone")
        status = L.state.get("status")
        if status == "Pusto" and pos:
            status = "Obecność wykryta"
        out.append({"t": round(now[0] - t0, 2), "img": [[round(v, 1) for v in r] for r in zones._downsample(img)],
                    "status": status, "pos": [round(v, 2) for v in pos] if pos else None,
                    "zone": z["id"] if z else None, "p": round(z["p"], 3) if z else None, "all": z["all"] if z else None,
                    "links": {k: round(v, 2) for k, v in scores.items()}})
    return out


def _heat_step(H, hist):
    """Heatmapa jak live_map.Live.step, ale wynik każdego łącza to mediana z HEAT_MED ostatnich klatek:
    pojedyncza błędna klatka (szpilka zakłóceń) nie zapala mapy, a prawdziwy ruch przechodzi z opóźnieniem 1 klatki."""
    from csi_features import link_metrics, link_score, rti_image
    wins, _ = H.current_windows()
    if H.clock() < H.t_first + H.window:      # okno jeszcze niepełne (początek nagrania): interpolacja udaje ruch
        wins = {}
    raw = {}
    for l, w in wins.items():
        _, sh, mo = link_metrics(w, H.base[l]["mean"])
        raw[l] = link_score(sh, mo, H.base[l]["cal"])
    hist.append(raw)
    scores = {}
    for l in H.links:
        if l in raw:                          # brak łącza w klatce = brak dowodu ruchu (0)
            scores[l] = float(np.median([h.get(l, 0.0) for h in hist]))
    img = rti_image(scores, H.geoms, H.X, H.Y, H.fresnel)
    pos = None
    if scores and max(scores.values()) >= H.th_presence:
        m = img >= img.max() * 0.8
        w = img * m
        pos = (float((H.X * w).sum() / w.sum()), float((H.Y * w).sum() / w.sum()))
    return img, pos, scores


def build(csi_path, calib_s=None, log=print, use_cache=True, pusta=None):
    """Przelicza pokaz. Zwraca dokument {nazwa, czas_s, timeline, silnik[], strefy{…}|None, strefy_blad}."""
    path = resolve(csi_path)
    if not path:
        raise ValueError(f"nie ma takiego pliku ani folderu: {csi_path}")
    files = csv_files(path)
    if not files:
        raise ValueError(f"brak plików CSV w {path}")
    sess = find_session(path)
    empty, empty_desc = empty_room_files(files, sess, pusta)
    calib = float(calib_s) if calib_s not in (None, "") else (0.0 if sess else 10.0)
    key = _key(files + empty, f"{calib}|{len(files)}")
    cpath = os.path.join(CACHE, key + ".json")
    if use_cache and os.path.exists(cpath):
        with open(cpath) as fh:
            doc = json.load(fh)
        log(f"# pokaz z pamięci podręcznej: {cpath}")
        return doc

    t_start = time.time()
    log(f"# wczytuję {len(files)} plików CSV z {path}")
    src = ReplaySource(files, speed=0)
    pkts = [(t, p) for t, p, _ in src]
    if len(pkts) < 100:
        raise ValueError("za mało pakietów CSI w nagraniu")
    t0, dur = pkts[0][0], pkts[-1][0] - pkts[0][0]
    timeline = [{"od": round(a - t0, 2), "do": round(b - t0, 2), "nazwa": n} for a, b, n in src.timeline]
    prefix = []
    if empty:
        es = ReplaySource(empty, speed=0)
        ep = [(t, p) for t, p, _ in es]
        sh = t0 - 1.0 - ep[-1][0]                 # pusta sala kończy się 1 s przed nagraniem
        prefix = [(t + sh, p._replace(t=t + sh)) for t, p in ep]
        calib = max(5.0, prefix[-1][0] - prefix[0][0] - 4.0)
        log(f"# kalibracja pustej sali z {empty_desc} ({calib:.0f} s) przed nagraniem")
    log(f"# {src.describe()}; liczę flagi (osoby / ruch)…")
    outs, primary = _engine_pass(pkts, t0, dur, calib, log, prefix)
    log(f"# flagi gotowe ({len(outs)} s); liczę mapę stref…")
    strefy, err = None, None
    try:
        strefy = _zones_pass(pkts, t0, files, sess, calib, log, prefix, empty_desc)
    except BaseException as e:                # noqa: BLE001 – flagi działają dalej bez mapy
        err = str(e) or e.__class__.__name__
        log(f"! mapa stref niedostępna: {err}")
    doc = {"wersja": VERSION, "nazwa": os.path.relpath(path, REPO) if path.startswith(REPO) else path,
           "sciezka": path, "sesja": os.path.basename(sess) if sess else None, "pliki": len(files),
           "czas_s": round(dur, 2), "kalibracja_s": calib, "pusta_sala": empty_desc, "lacze_glowne": primary, "timeline": timeline,
           "silnik": outs, "strefy": strefy, "strefy_blad": err}
    os.makedirs(CACHE, exist_ok=True)
    tmp = cpath + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"), default=_jsonable)
    os.replace(tmp, cpath)
    with open(cpath) as fh:                   # ta sama postać co z pamięci podręcznej (bez typów numpy)
        doc = json.load(fh)
    log(f"# pokaz przeliczony w {time.time() - t_start:.0f} s: {dur:.0f} s nagrania")
    return doc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csi", help="plik CSV albo folder z nagraniami (sesja esp_workshop, folder etykiety, …)")
    ap.add_argument("--calib-s", type=float, default=None,
                    help="sekundy pustej sali na początku (domyślnie 0 dla sesji esp_workshop, 10 dla innych)")
    ap.add_argument("--pusta", help="nagranie pustej sali do kalibracji (domyślnie wykrywane)")
    ap.add_argument("--bez-cache", action="store_true")
    a = ap.parse_args()
    doc = build(a.csi, a.calib_s, use_cache=not a.bez_cache, pusta=a.pusta)
    on = {}
    for o in doc["silnik"]:
        for k, v in o["flags"].items():
            on[k] = on.get(k, 0) + bool(v)
    print(f"{doc['nazwa']}: {doc['czas_s']:.0f} s, flagi [s]: {on}, "
          f"mapa stref: {'tak, ' + str(len(doc['strefy']['frames'])) + ' klatek' if doc['strefy'] else doc['strefy_blad']}")


if __name__ == "__main__":
    main()
