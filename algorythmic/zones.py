#!/usr/bin/env python3
"""Mapa stref (heatmapa sali z sektorami) z esp_workshop jako odtwarzanie nagranych zdarzeń.

Liczy dokładnie tym samym kodem co `esp_workshop/tools/live_map.py` (klasa Live: mapa zaburzeń RTI + model stref
z `train_zones.py`), ale offline: z nagrania powstaje plik `strefy.json` z klatką co 0,5 s, który panel odtwarza
razem z nagranym obrazem z kamery. Folder esp_workshop nie jest modyfikowany (tylko importowany).

    .venv/bin/python zones.py model                 # trening modelu stref (lezaki2–4) -> state/strefy_model.joblib
    .venv/bin/python zones.py demo                  # zdarzenie demonstracyjne z nagrań lezaki5 (bez wideo)
    .venv/bin/python zones.py build zdarzenia/<nazwa>   # przelicz zdarzenie nagrane w panelu (kamera + CSI)

Zdarzenie nagrane w panelu (`zdarzenia/<nazwa>/`): kamera.webm, csi.csv (pc_time,rx,linia CSI_DATA), meta.json.
Pierwsze `calib_s` sekund nagrania to pusta sala – z nich powstaje podstawa (jak kalibracja w live_map).
"""
import argparse
import csv
import glob
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))
ESP = os.path.normpath(os.path.join(ROOT, "..", "esp_workshop"))
sys.path.insert(0, os.path.join(ESP, "tools"))
EVENTS = os.path.join(ROOT, "zdarzenia")
MODEL = os.path.join(ROOT, "state", "strefy_model.joblib")
TRAIN_SESSIONS = ["lezaki2", "lezaki3", "lezaki4"]
DEMO_SESSION = "lezaki5"
STEP = 0.5
GRID = (40, 32)            # rozdzielczość zapisanej heatmapy (x, y)


def train_model(out=MODEL):
    sess = [os.path.join(ESP, "data", s) for s in TRAIN_SESSIONS]
    cmd = [sys.executable, os.path.join(ESP, "tools", "train_zones.py"), sess[0]]
    for s in sess[1:]:
        cmd += ["--extra", s]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    subprocess.run(cmd + ["--out", out], cwd=ESP, check=True)
    return out


def ensure_model():
    return MODEL if os.path.exists(MODEL) else train_model()


def _live(layout, model_path):
    from live_map import Live
    args = SimpleNamespace(model=model_path, window=None, fs=30, smooth=1.0, state_out=None, layout=None, no_sound=True)
    return Live(args, lay=layout)


def _downsample(img):
    ny, nx = img.shape
    gx, gy = GRID
    ys = np.linspace(0, ny, gy + 1).astype(int)
    xs = np.linspace(0, nx, gx + 1).astype(int)
    return [[round(float(img[ys[j]:ys[j + 1], xs[i]:xs[i + 1]].mean()), 2) for i in range(gx)] for j in range(gy)]


def _frames(L, rows, t0, truth=None, calib_until=None):
    """rows: [(pc_time, rx, linia CSI_DATA)] posortowane. Zwraca klatki co STEP s (t względem t0)."""
    out, i = [], 0
    if not rows:
        return out
    vnow = rows[0][0]
    L.clock = lambda: vnow
    while vnow < rows[-1][0]:
        vnow += STEP
        j = i
        while j < len(rows) and rows[j][0] <= vnow:
            j += 1
        L.ingest(rows[i:j])
        i = j
        img, scores = L.step()
        st = L.state
        z = st.get("zone")
        f = {"t": round(vnow - t0, 2), "img": _downsample(img), "status": st.get("status"),
             "pos": [round(v, 2) for v in st["position_m"]] if st.get("position_m") else None,
             "zone": z["id"] if z else None, "p": round(z["p"], 3) if z else None, "all": z["all"] if z else None,
             "links": {k: v["score"] for k, v in st.get("links", {}).items()}}
        if truth:
            f["truth"] = truth
        if calib_until is not None and vnow < calib_until:
            f["kalibracja"] = True
        out.append(f)
    return out


def _layout_json(lay):
    return {"room": {"w": lay["room"]["width_m"], "h": lay["room"]["height_m"], "name": lay["room"].get("name", "")},
            "nodes": [{"id": n["id"], "x": n["x"], "y": n["y"], "role": n["role"]} for n in lay["nodes"]],
            "zones": [{"id": z["id"], "x0": z["x0"], "y0": z["y0"], "x1": z["x1"], "y1": z["y1"]} for z in lay["zones_list"]]}


def _write(out_dir, lay, frames, video, source, L):
    vmax = max(L.th_presence * 2, float(np.percentile([max(max(r) for r in f["img"]) for f in frames], 95))) if frames else 5
    doc = {"zrodlo": source, "step": STEP, "grid": GRID, "vmax": round(vmax, 2), "prog": L.th_presence,
           "video": video, **_layout_json(lay), "frames": frames}
    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, "strefy.json.tmp")
    with open(tmp, "w") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, os.path.join(out_dir, "strefy.json"))
    return os.path.join(out_dir, "strefy.json")


# ------------------------------------------------------------------ demo z nagrań esp_workshop (bez wideo)
def build_demo(session=DEMO_SESSION, out_dir=None, model_path=None):
    from csi_common import prepare_layout
    from csi_dataset import baseline, load_session
    from replay import find_recordings, read_rows
    import joblib
    model_path = model_path or ensure_model()
    model = joblib.load(model_path)
    sdir = os.path.join(ESP, "data", session)
    meta = json.load(open(os.path.join(sdir, "session.json")))
    lay = prepare_layout(meta["layout"])
    S = load_session(sdir, links=model["links"])
    S["masks"] = model["masks"]
    base = baseline(S)
    order = ["pusty", "a1", "b1", "c1", "a2", "b2", "c2"]
    files = sorted(find_recordings([sdir]), key=lambda f: (order.index(os.path.basename(os.path.dirname(f)))
                                                           if os.path.basename(os.path.dirname(f)) in order else 99, f))
    seen, chosen = set(), []
    for f in files:                                   # po jednym nagraniu na etykietę -> ok. 2,5 min
        lab = os.path.basename(os.path.dirname(f))
        if lab not in seen:
            seen.add(lab)
            chosen.append(f)
    L = _live(lay, model_path)
    L.base = base
    frames, offset = [], 0.0
    for f in chosen:
        rows, label, _ = read_rows(f)
        if not rows:
            continue
        L.reset()
        fr = _frames(L, rows, rows[0][0] - offset, truth=label)
        frames += fr
        offset = (frames[-1]["t"] if frames else 0) + STEP
    out_dir = out_dir or os.path.join(EVENTS, f"demo_{session}")
    return _write(out_dir, lay, frames, None,
                  f"nagrania esp_workshop/data/{session} ({', '.join(os.path.basename(os.path.dirname(c)) for c in chosen)})", L)


# ------------------------------------------------------------------ zdarzenie nagrane w panelu (kamera + CSI)
def baseline_from_rows(rows, L, until):
    """Podstawa pustej sali z pierwszych sekund nagrania – ta sama matematyka co Live.calibrate_live."""
    from csi_common import line_mac, link_id, parse_amp
    from csi_features import active_mask, calib_stats, link_metrics, resample
    store = {l: [] for l in L.links}
    for t, rx, line in rows:
        if t > until:
            break
        l = link_id(L.macs, line_mac(line), rx)
        if l in store:
            a = parse_amp(line)
            if a:
                store[l].append((t, a))
    base = {}
    for l, v in store.items():
        if len(v) < 20:
            raise SystemExit(f"Za mało danych pustej sali z łącza {l} ({len(v)} pakietów) – wydłuż kalibrację.")
        t = np.array([p[0] for p in v])
        a = np.array([p[1] for p in v], dtype=np.float32)
        m = L.masks[l] if L.masks and l in L.masks else active_mask(a)
        mean = a[:, m].mean(axis=0)
        mets = []
        for s in np.arange(t[0], t[-1] - L.window, L.window / 2):
            g = np.arange(s, s + L.window, 1 / L.fs)
            _, sh, mo = link_metrics(resample(t, a[:, m], g), mean)
            mets.append((sh, mo))
        base[l] = {"mean": mean, "cal": calib_stats(mets) if len(mets) > 1 else
                   {"shift_mu": 0, "shift_sd": 0.05, "motion_mu": 0, "motion_sd": 0.05}}
    return base


def build_event(event_dir, model_path=None):
    from csi_common import load_layout
    model_path = model_path or ensure_model()
    meta = json.load(open(os.path.join(event_dir, "meta.json")))
    rows = []
    with open(os.path.join(event_dir, "csi.csv"), newline="") as fh:
        for r in csv.reader(fh):
            if len(r) >= 3 and r[0] != "pc_time":
                rows.append((float(r[0]), r[1], r[2]))
    rows.sort(key=lambda r: r[0])
    if not rows:
        raise SystemExit("Zdarzenie nie ma danych CSI (czy strumień z esp_workshop działał w trakcie nagrania?).")
    lay = load_layout(os.path.join(ESP, "layout.json"))
    L = _live(lay, model_path)
    t0 = float(meta["t_start"])
    calib_until = t0 + float(meta.get("calib_s", 10))
    L.base = baseline_from_rows(rows, L, calib_until)
    frames = _frames(L, rows, t0, calib_until=calib_until)
    video = "kamera.webm" if os.path.exists(os.path.join(event_dir, "kamera.webm")) else None
    return _write(event_dir, lay, frames, video, f"nagranie z panelu {meta.get('nazwa', '')}", L)


def list_events():
    out = []
    for d in sorted(glob.glob(os.path.join(EVENTS, "*")), reverse=True):
        meta = {}
        if os.path.exists(os.path.join(d, "meta.json")):
            meta = json.load(open(os.path.join(d, "meta.json")))
        ready = os.path.exists(os.path.join(d, "strefy.json"))
        out.append({"nazwa": os.path.basename(d), "gotowe": ready, "wideo": os.path.exists(os.path.join(d, "kamera.webm")),
                    "blad": meta.get("blad"), "opis": meta.get("opis", "")})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("model")
    d = sub.add_parser("demo")
    d.add_argument("--sesja", default=DEMO_SESSION)
    b = sub.add_parser("build")
    b.add_argument("event_dir")
    args = ap.parse_args()
    if args.cmd == "model":
        print(train_model())
    elif args.cmd == "demo":
        print(build_demo(args.sesja))
    else:
        print(build_event(args.event_dir))


if __name__ == "__main__":
    main()
