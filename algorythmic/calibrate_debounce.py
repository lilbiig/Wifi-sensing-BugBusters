#!/usr/bin/env python3
"""Dobór liczby kolejnych sekund potrzebnych do potwierdzenia flagi (debounce) na nagraniach z etykietami.

    .venv/bin/python calibrate_debounce.py          # -> debounce.json + output/realtime/debounce_calibration.md

Metoda: każda sesja jest odtwarzana przez silnik czasu rzeczywistego, a surowy wynik każdej sekundy jest
porównywany z etykietą nagrania. CHWILOWY błąd to seria błędnych sekund otoczona z obu stron poprawnymi
(w obrębie jednego nagrania) – to właśnie błąd pomiarowy / zakłócenie, które ma zostać odfiltrowane.
Błędy trwające do końca nagrania są systematyczne (np. osoby nie widać z tego miejsca) i debounce ich nie naprawi.

    N_on  = najdłuższy chwilowy fałszywy alarm (surowo 1, prawda 0) + 1
    N_off = najdłuższy chwilowy zanik (surowo 0, prawda 1) + 1
ograniczone do N_MAX sekund, żeby opóźnienie flagi pozostało rozsądne.
"""
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rt_engine as E  # noqa: E402
from rt_sources import ReplaySource  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "..", "esp_workshop", "data")
SESSIONS = ["20261201_1305", "20261201_1318", "20261201_1341", "sala1"]
N_MAX = 6
SKIP_START_S = 2.0      # pierwsze sekundy nagrania: opóźnienie Dopplera po zmianie aktywności

ZONE = lambda lab: len(lab) == 2 and lab[0] in "abc" and lab[1].isdigit()  # noqa: E731


def truth(label, session):
    """Oczekiwany surowy wynik per grupa flag (None = brak pewnej etykiety)."""
    if ZONE(label):
        return {"obecnosc": 1, "ruch": 0, "wiele_osob": 0}
    if label == "pusty":
        if session == "sala1":            # 2 osoby w pobliżu „poza zasięgiem” – etykieta niepewna
            return {}
        return {"obecnosc": 0, "ruch": 0, "wiele_osob": 0}
    t = {"obecnosc": 1}
    t["ruch"] = {"stoi": 0, "siedzi": 0, "chodzi": 1, "dwie": 1, "trzy": 1}.get(label)
    t["wiele_osob"] = {"stoi": 0, "siedzi": 0, "chodzi": 0, "dwie": 1, "trzy": 1}.get(label)
    return {k: v for k, v in t.items() if v is not None}


def collect(debounce=None):
    """Zwraca listę sekund: (sesja, nagranie, t_od_startu_nagrania, raw{}, confirmed{}, truth{})."""
    if debounce:
        E.DEBOUNCE.update(debounce)
    rows = []
    for sess in SESSIONS:
        src = ReplaySource([os.path.join(DATA, sess)], speed=0)
        eng = E.Engine(log=lambda *_: None)
        next_hop = None
        for t, pkt, _ in src:
            if next_hop is None:
                next_hop = t + E.HOP_S
            while t >= next_hop:
                out = eng.step(next_hop)
                tl = next_hop - E.DOP_LAG_S - 0.5
                rec = next(((t0, n) for t0, t1, n in src.timeline if t0 <= tl <= t1), None)
                if rec and out.get("raw"):
                    lab = rec[1].split("/")[-1].split("#")[0]
                    conf = {"obecnosc": out["flags"]["ktos_jest"], "ruch": out["flags"]["ktos_idzie"],
                            "wiele_osob": out["flags"]["wiecej_niz_jedna_osoba"]}
                    rows.append((sess, rec[1], tl - rec[0], out["raw"], conf, truth(lab, sess)))
                next_hop += E.HOP_S
            eng.ingest(pkt)
    return rows


def runs(rows, key, which):
    """Długości serii błędów per nagranie. which='fp' (raw 1, prawda 0) albo 'fn'."""
    by_rec = defaultdict(list)
    for sess, rec, tr, raw, conf, tru in rows:
        if key in tru and tr >= SKIP_START_S:
            by_rec[rec].append((bool(raw[key]), tru[key]))
    transient, systematic = [], []
    for rec, seq in by_rec.items():
        wrong = [(r != bool(t)) and ((r and not t) if which == "fp" else (not r and t)) for r, t in seq]
        i = 0
        while i < len(wrong):
            if not wrong[i]:
                i += 1
                continue
            j = i
            while j < len(wrong) and wrong[j]:
                j += 1
            (transient if i > 0 and j < len(wrong) else systematic).append((j - i, rec))
            i = j
    return transient, systematic


def error_rates(rows, key):
    n = raw_bad = conf_bad = 0
    for sess, rec, tr, raw, conf, tru in rows:
        if key in tru and tr >= SKIP_START_S:
            n += 1
            raw_bad += bool(raw[key]) != bool(tru[key])
            conf_bad += bool(conf[key]) != bool(tru[key])
    return n, raw_bad, conf_bad


def main():
    print("1/2 zbieram surowe wyniki (domyślne potwierdzanie)…")
    rows = collect()
    deb, lines = {}, []
    for key in ["obecnosc", "ruch", "wiele_osob"]:
        res = {}
        for which in ("fp", "fn"):
            tr, sy = runs(rows, key, which)
            res[which] = (tr, sy)
        n_on = min(N_MAX, max([l for l, _ in res["fp"][0]], default=0) + 1)
        n_off = min(N_MAX, max([l for l, _ in res["fn"][0]], default=0) + 1)
        deb[key] = {"on": max(n_on, 2), "off": max(n_off, 2)}
        lines.append((key, res, deb[key]))
    deb["wzmozony"] = dict(deb["ruch"])
    deb["anomalia"] = {"on": max(v["on"] for v in deb.values()), "off": max(v["off"] for v in deb.values())}

    with open(os.path.join(ROOT, "debounce.json"), "w") as fh:
        json.dump({"debounce": deb, "sessions": SESSIONS, "n_max": N_MAX}, fh, indent=2)

    print("2/2 sprawdzam błędy po potwierdzaniu z nowymi N…")
    rows2 = collect(deb)

    L = ["# Kalibracja potwierdzania flag\n",
         f"Sesje: {', '.join(SESSIONS)} (bez `sala1/pusty` – w pobliżu były 2 osoby). Pominięte pierwsze "
         f"{SKIP_START_S:.0f} s każdego nagrania (opóźnienie Dopplera po zmianie aktywności).\n",
         "**Chwilowy błąd** = seria błędnych surowych wyników otoczona poprawnymi w obrębie jednego nagrania. "
         "**Systematyczny** = trwa do końca nagrania (debounce go nie usunie).\n",
         "| grupa flag | chwilowe fałszywe alarmy [s] | chwilowe zaniki [s] | systematyczne (FA / zanik) [s] | N włącz | N wyłącz |",
         "|---|---|---|---|---|---|"]
    for key, res, d in lines:
        fp = sorted(l for l, _ in res["fp"][0])
        fn = sorted(l for l, _ in res["fn"][0])
        sfp = sorted(l for l, _ in res["fp"][1])
        sfn = sorted(l for l, _ in res["fn"][1])
        L.append(f"| {key} | {fp or '–'} | {fn or '–'} | {sfp or '–'} / {sfn or '–'} | {d['on']} | {d['off']} |")
    L.append(f"| wzmozony | (brak etykiet – jak ruch) | | | {deb['wzmozony']['on']} | {deb['wzmozony']['off']} |")
    L.append(f"| anomalia | (brak etykiet – najdłuższe z powyższych) | | | {deb['anomalia']['on']} | {deb['anomalia']['off']} |")
    L.append("\n## Odsetek błędnych sekund: surowo vs po potwierdzaniu\n")
    L.append("| grupa flag | sekund | błędne surowo | błędne po potwierdzeniu |\n|---|---|---|---|")
    for key in ["obecnosc", "ruch", "wiele_osob"]:
        n, rb, cb = error_rates(rows2, key)
        L.append(f"| {key} | {n} | {rb} ({100 * rb / max(n, 1):.0f}%) | {cb} ({100 * cb / max(n, 1):.0f}%) |")
    L.append("\nPotwierdzone błędy, które zostają, to głównie błędy systematyczne (cały fragment nagrania) "
             "oraz opóźnienie przy prawdziwej zmianie stanu (flaga zmienia się N sekund po fakcie).")
    os.makedirs(os.path.join(ROOT, "output", "realtime"), exist_ok=True)
    out = os.path.join(ROOT, "output", "realtime", "debounce_calibration.md")
    with open(out, "w") as fh:
        fh.write("\n".join(L) + "\n")
    print("\n".join(L))
    print(f"\nZapisano debounce.json i {out}")


if __name__ == "__main__":
    main()
