#!/usr/bin/env python3
"""Odtwarzanie nagrań CSV przez DOKŁADNIE ten sam kod co mapa na żywo (live_map.Live).

Pokazuje to samo okno co ./esp.sh live, a dodatkowo prawdziwą etykietę i bieżącą trafność.

    ./esp.sh replay data/lezaki5 -- --model data/model_x.joblib     # cała sesja
    ./esp.sh replay data/lezaki5/b2/b2_daniel_01.csv                  # jedno nagranie
    ./esp.sh replay data -- --no-gui                                  # wszystkie sesje, sam raport
    ./esp.sh replay data/lezaki5 -- --speed 4 --only b2,c2            # 4× szybciej, wybrane etykiety

Baza pustego pokoju: z nagrań 'pusty' tej samej sesji (jak przy treningu). --model-base = baza z modelu.
UWAGA: odtwarzanie nagrań, na których model był trenowany, daje zawyżony wynik.
"""
import argparse
import csv
import glob
import json
import os
import sys
import time
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csi_common import load_layout, prepare_layout, default_layout_path  # noqa: E402
from live_map import Live  # noqa: E402

STEP = 0.5  # co tyle sekund model podejmuje decyzję — tak samo jak w live


def find_recordings(paths):
    """Pliki CSV nagrań z podanych ścieżek: plik, folder sesji, albo katalog z wieloma sesjami."""
    files = []
    for p in paths:
        if os.path.isfile(p) and p.endswith(".csv"):
            files.append(p)
        elif os.path.isdir(p) and glob.glob(os.path.join(p, "*.csv")) and \
                not os.path.exists(os.path.join(p, "session.json")):
            files += sorted(f for f in glob.glob(os.path.join(p, "*.csv")))  # folder jednej strefy
        elif os.path.isdir(p):
            sessions = [p] if os.path.exists(os.path.join(p, "session.json")) else \
                sorted(os.path.dirname(f) for f in glob.glob(os.path.join(p, "**", "session.json"), recursive=True))
            for s in sessions:
                files += sorted(f for f in glob.glob(os.path.join(s, "*", "*.csv"))
                                if not os.path.basename(os.path.dirname(f)).startswith("_"))
        else:
            sys.exit(f"Nie ma takiego pliku/katalogu: {p}")
    # tylko nowy format (z kolumnami rx i link)
    ok = []
    for f in files:
        with open(f) as fh:
            h = fh.readline()
        if ",rx,link," in h:
            ok.append(f)
    skipped = len(files) - len(ok)
    if skipped:
        print(f"Pomijam {skipped} plików w starym formacie (bez kolumn rx/link).")
    return ok


def read_rows(path):
    """[(czas, rx, linia CSI_DATA)], etykieta, osoba."""
    rows, label, person = [], None, None
    with open(path) as f:
        next(f)
        for line in f:
            p = line.rstrip("\n").split(",", 6)  # pc_time,label,person,rep,rx,link,<CSI_DATA...>
            if len(p) < 7 or not p[6].startswith("CSI_DATA"):
                continue
            try:
                rows.append((float(p[0]), p[4], p[6]))
            except ValueError:
                continue
            label, person = p[1], p[2]
    return rows, label, person


def session_of(path):
    return os.path.dirname(os.path.dirname(os.path.abspath(path)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="plik CSV, folder sesji albo katalog z sesjami")
    ap.add_argument("--model", required=True)
    ap.add_argument("--speed", type=float, default=1.0, help="tempo odtwarzania (1 = czas rzeczywisty)")
    ap.add_argument("--smooth", type=float, default=0, help="wygładzanie decyzji [s], jak w live (domyślnie 0)")
    ap.add_argument("--only", default=None, help="tylko te etykiety (np. b2,c2,pusty)")
    ap.add_argument("--no-gui", action="store_true", help="bez okna, sam raport trafności")
    ap.add_argument("--model-base", action="store_true", help="baza pustego pokoju z modelu zamiast z sesji")
    ap.add_argument("--layout", default=None, help="układ (domyślnie kopia z session.json nagrania)")
    args = ap.parse_args()

    import joblib
    model = joblib.load(args.model)
    files = find_recordings(args.paths)
    if args.only:
        only = {x.strip().lower() for x in args.only.split(",")}
        files = [f for f in files if os.path.basename(os.path.dirname(f)).lower() in only]
    if not files:
        sys.exit("Brak nagrań do odtworzenia.")
    trained_on = {os.path.normpath(os.path.abspath(s)) for s in model.get("sessions", [])}
    holdout = model.get("holdout", [])
    seen = sorted({session_of(f) for f in files} & trained_on)
    if seen:
        print("⚠ Model był trenowany na sesjach: " + ", ".join(os.path.relpath(s) for s in seen) +
              (f" (odłożone: {', '.join(holdout)})" if holdout else "") + " — wynik na nich będzie ZAWYŻONY.")
    print(f"Model: {args.model}  klasy: {', '.join(model['labels'])}")
    print(f"Nagrań: {len(files)}  tempo: {args.speed}×  wygładzanie: {args.smooth:g}s")

    # baza pustego pokoju per sesja (z maską podnośnych modelu)
    from csi_dataset import baseline, load_session
    bases, layouts = {}, {}
    for s in sorted({session_of(f) for f in files}):
        meta = json.load(open(os.path.join(s, "session.json"))) if os.path.exists(os.path.join(s, "session.json")) else {}
        layouts[s] = prepare_layout(meta["layout"]) if "layout" in meta and not args.layout else \
            load_layout(args.layout or default_layout_path())
        if args.model_base:
            bases[s] = model["base"]
            continue
        try:
            S = load_session(s, links=model["links"])
            S["masks"] = model["masks"]
            bases[s] = baseline(S)
        except SystemExit as e:
            print(f"! {s}: {e} — używam bazy z modelu")
            bases[s] = model["base"]

    live_args = SimpleNamespace(model=args.model, window=None, fs=30, smooth=args.smooth, state_out=None,
                                layout=None, no_sound=True)
    gui = not args.no_gui
    L = None
    cur_key = None
    total_ok = total_n = 0
    conf = {}
    per_file = []
    try:
        for fi, path in enumerate(files, 1):
            s = session_of(path)
            key = json.dumps([layouts[s]["room"], layouts[s]["nodes"], layouts[s].get("zones")], sort_keys=True)
            if L is None or key != cur_key:  # nowe okno tylko przy innym układzie płytek
                if L is not None and gui:
                    L.plt.close(L.fig)
                L = Live(live_args, lay=layouts[s]); cur_key = key
                if gui:
                    L.setup_plot(headless=False)
                    L.plt.ion(); L.plt.show()
            L.base = bases[s]
            L.reset()
            rows, label, person = read_rows(path)
            if not rows:
                continue
            truth = label
            vnow = rows[0][0]
            L.clock = lambda: vnow
            i, ok, n = 0, 0, 0
            t_end = rows[-1][0]
            while vnow < t_end:
                vnow += STEP
                j = i
                while j < len(rows) and rows[j][0] <= vnow:
                    j += 1
                L.ingest(rows[i:j]); i = j
                img, sc = L.step()
                z = L.state.get("zone")
                if z:  # liczymy tylko, gdy model miał komplet danych (jak w live)
                    n += 1; ok += z["id"] == truth
                    conf.setdefault(truth, {}).setdefault(z["id"], 0)
                    conf[truth][z["id"]] += 1
                if gui:
                    if not L.plt.fignum_exists(L.fig.number):
                        raise KeyboardInterrupt
                    acc_all = (total_ok + ok) / max(1, total_n + n) * 100
                    L.truth = (truth, f"[{fi}/{len(files)}] {os.path.basename(path)}  prawda: {truth.upper()}  "
                                      f"| trafność: to nagranie {ok / max(1, n) * 100:.0f}%, łącznie {acc_all:.0f}%")
                    L.render(img, sc)
                    L.plt.pause(max(0.001, STEP / args.speed))
            total_ok += ok; total_n += n
            per_file.append((os.path.relpath(path), truth, person, ok, n))
            if args.no_gui:
                print(f"  {os.path.relpath(path):<45} prawda {truth.upper():<6} trafność {ok / max(1, n) * 100:5.1f}%  ({n} decyzji)")
    except KeyboardInterrupt:
        print("\nPrzerwano.")

    if total_n:
        labs = sorted(set(conf) | {p for d in conf.values() for p in d})
        print(f"\nŁĄCZNIE: trafność {total_ok / total_n * 100:.1f}%  ({total_n} decyzji co {STEP}s, wygładzanie {args.smooth:g}s)")
        occ = sum(v for t, d in conf.items() for p, v in d.items() if (t == "pusty") == (p == "pusty"))
        print(f"Wykrywanie obecności (ktoś jest / pusto): {occ / total_n * 100:.1f}%")
        w = max(7, max(len(l) for l in labs) + 1)
        print("Macierz pomyłek (wiersz = prawda, kolumna = model):")
        print(" " * w + "".join(f"{l.upper():>{w}}" for l in labs))
        for t in labs:
            print(f"{t.upper():<{w}}" + "".join(f"{conf.get(t, {}).get(p, 0):>{w}}" for p in labs))


if __name__ == "__main__":
    main()
