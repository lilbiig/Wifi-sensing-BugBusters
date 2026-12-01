#!/usr/bin/env python3
"""Sesja nagrań -> łącza, okna, cechy, wykresy diagnostyczne, dataset.npz.

    ./esp.sh analyze data/<sesja>          (opcje po --: --window 2 --step 0.5 --fs 30 --trim 2)

Biblioteka:
    from csi_dataset import load_session, build_dataset
    S = load_session("data/sala1")              # nagrania + łącza + baza z "pusty"
    D = build_dataset(S, window=2, step=0.5)    # D["X"] cechy, D["y"], D["groups"], D["reps"], D["persons"]
"""
import argparse
import csv
import glob
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csi_common import ARR_RE  # noqa: E402
from csi_features import (active_mask, calib_stats, link_metrics, min_packets, resample,  # noqa: E402
                          window_features)

EMPTY = "pusty"


# ---------------------------------------------------------------- wczytywanie
def load_recording(path):
    """{label, person, rep, file, links: {link: {t, amp [N,64], rssi}}}. Obsługuje też stary format (bez rx/link)."""
    per = {}
    label = person = rep = None
    with open(path, newline="") as f:
        r = csv.reader(f)
        h = next(r)
        ix = {k: h.index(k) for k in ("pc_time", "label", "person", "rep", "mac", "rssi")}
        i_link = h.index("link") if "link" in h else None
        for row in r:
            if len(row) <= ix["rssi"]:
                continue
            m = ARR_RE.search(row[-1])
            if not m:
                continue
            v = m.group(1).split()
            if len(v) < 128 or row[-1].count("CSI_DATA") > 0 or any(not x.lstrip("-").isdigit() for x in v[:128]):
                continue  # uszkodzona / sklejona linia z portu szeregowego
            lk = row[i_link] if i_link is not None else f"{row[ix['mac']]}>RX"
            d = per.setdefault(lk, ([], [], []))
            d[0].append(float(row[ix["pc_time"]])); d[1].append(v[:128]); d[2].append(int(row[ix["rssi"]]))
            label, person, rep = row[ix["label"]], row[ix["person"]], int(row[ix["rep"]])
    links = {}
    for lk, (t, raw, rssi) in per.items():
        a = np.array(raw, dtype=np.float32)
        links[lk] = {"t": np.array(t), "amp": np.hypot(a[:, 0::2], a[:, 1::2]), "rssi": np.array(rssi, np.float32)}
    return {"file": path, "label": label, "person": person, "rep": rep, "links": links} if links else None


def load_session(sess_dir, links=None, min_rate=5.0, verbose=False):
    # katalogi zaczynające się od "_" (np. _odrzucone/) są pomijane
    files = sorted(f for f in glob.glob(os.path.join(sess_dir, "*", "*.csv"))
                   if not os.path.basename(os.path.dirname(f)).startswith("_"))
    recs = [r for r in (load_recording(f) for f in files) if r is not None]
    if not recs:
        raise SystemExit(f"Brak nagrań w {sess_dir}")
    rejected = glob.glob(os.path.join(sess_dir, "_*", "*.csv"))
    if rejected and verbose:
        print(f"Pomijam {len(rejected)} odrzuconych nagrań: " + ", ".join(os.path.basename(f) for f in rejected))
    meta = {}
    mp = os.path.join(sess_dir, "session.json")
    if os.path.exists(mp):
        meta = json.load(open(mp))

    def rate(rec, l):
        d = rec["links"].get(l)
        return len(d["t"]) / max(d["t"][-1] - d["t"][0], 1e-6) if d is not None and len(d["t"]) > 1 else 0

    if links is None:
        links = meta.get("links")
    if not links:  # łącza obecne (z sensowną liczbą pakietów) we wszystkich nagraniach
        cand = set.intersection(*(set(r["links"]) for r in recs))
        links = sorted(l for l in cand if np.median([rate(r, l) for r in recs]) >= min_rate)
    bad = [r for r in recs if any(rate(r, l) < 2 for l in links)]
    if bad and verbose:
        print(f"! Pomijam {len(bad)} nagrań bez danych z któregoś łącza: " +
              ", ".join(os.path.basename(r["file"]) for r in bad[:5]) + (" …" if len(bad) > 5 else ""))
    recs = [r for r in recs if r not in bad]
    if not recs or not links:
        raise SystemExit("Brak nagrań z kompletem łączy.")
    masks = {l: active_mask(np.concatenate([r["links"][l]["amp"] for r in recs])) for l in links}
    S = {"dir": sess_dir, "recs": recs, "links": links, "masks": masks, "meta": meta}
    S["base"] = baseline(S)
    return S


def baseline(S, fs=30, window=2.0):
    """Średnia amplituda pustego pokoju per łącze + statystyki do z-score.
    Bez nagrań 'pusty' -> średnia ze wszystkiego (gorzej, ale działa)."""
    empt = [r for r in S["recs"] if r["label"] == EMPTY] or S["recs"]
    if all(r["label"] != EMPTY for r in S["recs"]):
        print("! Brak nagrań 'pusty' — baza liczona ze wszystkich nagrań. Nagraj pusty pokój!")
    base = {}
    for l in S["links"]:
        m = S["masks"][l]
        mean = np.concatenate([r["links"][l]["amp"][:, m] for r in empt]).mean(axis=0)
        mets = []
        for r in empt:
            for w in rec_windows(r, [l], {l: m}, fs, window, window / 2, trim=0.5):
                _, sh, mo = link_metrics(w[l], mean)
                mets.append((sh, mo))
        base[l] = {"mean": mean, "cal": calib_stats(mets) if mets else
                   {"shift_mu": 0, "shift_sd": 1, "motion_mu": 0, "motion_sd": 1}}
    return base


# ---------------------------------------------------------------- okna
def rec_windows(rec, links, masks, fs, window, step, trim):
    """Okna z WSPÓLNEJ siatki czasu dla wszystkich łączy. Zwraca listę {link: [W,S]}."""
    t0 = max(rec["links"][l]["t"][0] for l in links) + trim
    t1 = min(rec["links"][l]["t"][-1] for l in links) - trim
    if t1 - t0 < window:
        return []
    grid = np.arange(t0, t1, 1 / fs)
    res = {l: resample(rec["links"][l]["t"], rec["links"][l]["amp"][:, masks[l]], grid) for l in links}
    W, St = int(window * fs), max(1, int(step * fs))
    need = min_packets(window)
    out = []
    for s in range(0, len(grid) - W + 1, St):
        a, b = grid[s], grid[s] + window
        # pomiń okno, jeśli któreś łącze ma w nim za mało prawdziwych pakietów
        if all(np.count_nonzero((rec["links"][l]["t"] >= a) & (rec["links"][l]["t"] < b)) >= need for l in links):
            out.append({l: res[l][s:s + W] for l in links})
    return out


def build_dataset(S, fs=30, window=2.0, step=0.5, trim=2.0):
    X, y, groups, reps, persons = [], [], [], [], []
    for gi, rec in enumerate(S["recs"]):
        for w in rec_windows(rec, S["links"], S["masks"], fs, window, step, trim):
            X.append(window_features(w, S["links"], S["base"]))
            y.append(rec["label"]); groups.append(gi); reps.append(rec["rep"]); persons.append(rec["person"])
    if not X:
        raise SystemExit("Za krótkie nagrania na zadane okno — zmniejsz --window/--trim")
    return {"X": np.stack(X), "y": np.array(y), "groups": np.array(groups), "reps": np.array(reps),
            "persons": np.array(persons), "fs": fs, "window": window, "step": step, "trim": trim}


def link_scores_by_label(S, fs=30, window=2.0):
    """Średni wynik zaburzenia każdego łącza dla każdej etykiety — 'co widzi które łącze'."""
    from csi_features import link_score
    out = {}
    for rec in S["recs"]:
        for w in rec_windows(rec, S["links"], S["masks"], fs, window, window / 2, trim=1.0):
            for l in S["links"]:
                _, sh, mo = link_metrics(w[l], S["base"][l]["mean"])
                out.setdefault(rec["label"], {}).setdefault(l, []).append(link_score(sh, mo, S["base"][l]["cal"]))
    return {lab: {l: float(np.mean(v)) for l, v in d.items()} for lab, d in out.items()}


# ---------------------------------------------------------------- raport + wykresy
def summarize(S):
    labs = sorted({r["label"] for r in S["recs"]})
    print(f"\nNagrań: {len(S['recs'])}   łącza: {', '.join(S['links'])}   "
          f"osoby: {', '.join(sorted({r['person'] for r in S['recs']}))}")
    hdr = f"{'etykieta':<10}{'nagr.':>6}" + "".join(f"{l + ' pkt/s':>16}" for l in S["links"])
    print(hdr)
    for lab in labs:
        rs = [r for r in S["recs"] if r["label"] == lab]
        rates = [np.mean([len(r["links"][l]["t"]) / max(np.ptp(r["links"][l]["t"]), 1e-6) for r in rs])
                 for l in S["links"]]
        print(f"{lab:<10}{len(rs):>6}" + "".join(f"{x:>16.1f}" for x in rates))


def plot(S, out_dir, fs=30):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    os.makedirs(out_dir, exist_ok=True)
    scores = link_scores_by_label(S, fs)
    labs = sorted(scores)

    # 1) macierz: etykieta × łącze
    M = np.array([[scores[lab].get(l, 0) for l in S["links"]] for lab in labs])
    fig, ax = plt.subplots(figsize=(2 + 1.6 * len(S["links"]), 1 + 0.45 * len(labs)))
    im = ax.imshow(M, cmap="magma", aspect="auto")
    ax.set_xticks(range(len(S["links"])), S["links"]); ax.set_yticks(range(len(labs)), labs)
    for i in range(len(labs)):
        for j in range(len(S["links"])):
            ax.text(j, i, f"{M[i, j]:.1f}", ha="center", va="center", color="w" if M[i, j] < M.max() / 2 else "k")
    fig.colorbar(im, label="zaburzenie łącza (z-score vs pusty)")
    ax.set_title("Które łącze 'widzi' którą strefę")
    fig.tight_layout(); fig.savefig(os.path.join(out_dir, "link_vs_label.png"), dpi=110); plt.close(fig)

    # 2) mapy stref per łącze (jeśli jest układ i etykiety to strefy)
    lay = S["meta"].get("layout")
    if lay:
        from csi_common import zones_of
        zones = {z["id"].lower(): z for z in zones_of(lay)}
        nodes = {n["id"]: n for n in lay["nodes"]}
        n = len(S["links"])
        fig, axes = plt.subplots(1, n, figsize=(5.5 * n, 5.5 * lay["room"]["height_m"] / lay["room"]["width_m"] + 0.8),
                                 squeeze=False)
        vmax = max(1e-6, max(scores[z].get(l, 0) for z in scores if z in zones for l in S["links"]) if
                   any(z in zones for z in scores) else 1)
        cmap = plt.get_cmap("magma")
        for ax, l in zip(axes[0], S["links"]):
            for zid, z in zones.items():
                v = scores.get(zid, {}).get(l)
                ax.add_patch(Rectangle((z["x0"], z["y0"]), z["x1"] - z["x0"], z["y1"] - z["y0"],
                                       color=cmap(v / vmax) if v is not None else "lightgray", ec="white"))
                ax.text((z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2,
                        f"{zid.upper()}\n{v:.1f}" if v is not None else zid.upper(), ha="center", va="center",
                        color="w" if v is not None and v < vmax * 0.6 else "k")
            tx, rx = (nodes.get(x) for x in l.split(">"))
            if tx and rx:
                ax.plot([tx["x"], rx["x"]], [tx["y"], rx["y"]], color="cyan", lw=2)
                ax.plot(tx["x"], tx["y"], "^", color="red", ms=12); ax.plot(rx["x"], rx["y"], "s", color="tab:blue", ms=12)
            ax.set_xlim(-0.3, lay["room"]["width_m"] + 0.3); ax.set_ylim(-0.3, lay["room"]["height_m"] + 0.3)
            ax.set_aspect("equal"); ax.set_title(f"łącze {l}")
        fig.suptitle("Zaburzenie łącza, gdy osoba jest w danej strefie (oczekiwane: najjaśniej przy linii łącza)")
        fig.tight_layout(); fig.savefig(os.path.join(out_dir, "zones_per_link.png"), dpi=110); plt.close(fig)

    # 3) przebieg czasowy: pierwsze nagranie każdej etykiety
    from csi_features import link_metrics as lm
    fig, axes = plt.subplots(len(labs), 1, figsize=(11, 1.6 * len(labs)), squeeze=False, sharex=True)
    for ax, lab in zip(axes[:, 0], labs):
        rec = next(r for r in S["recs"] if r["label"] == lab)
        for l in S["links"]:
            ws = rec_windows(rec, [l], S["masks"], fs, 1.0, 0.25, trim=0)
            sc = [lm(w[l], S["base"][l]["mean"])[2] for w in ws]
            ax.plot(np.arange(len(sc)) * 0.25, sc, label=l)
        ax.set_ylabel(lab, rotation=0, ha="right")
    axes[0, 0].legend(loc="upper right", fontsize=8)
    axes[-1, 0].set_xlabel("czas [s]  (ruch na łączu)")
    fig.tight_layout(); fig.savefig(os.path.join(out_dir, "timeline.png"), dpi=100); plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("--fs", type=float, default=30)
    ap.add_argument("--window", type=float, default=2.0)
    ap.add_argument("--step", type=float, default=0.5)
    ap.add_argument("--trim", type=float, default=2.0, help="odcięcie początku/końca nagrania [s] (przejście do strefy)")
    ap.add_argument("--no-plots", action="store_true")
    args = ap.parse_args()

    S = load_session(args.session, verbose=True)
    summarize(S)
    D = build_dataset(S, args.fs, args.window, args.step, args.trim)
    out = os.path.join(args.session, "dataset.npz")
    np.savez_compressed(out, X=D["X"], y=D["y"], groups=D["groups"], reps=D["reps"], persons=D["persons"],
                        links=np.array(S["links"]))
    print(f"\nOkna: {D['X'].shape[0]} × {D['X'].shape[1]} cech; klasy: " +
          ", ".join(f"{l}={n}" for l, n in zip(*np.unique(D["y"], return_counts=True))))
    print(f"Zapisano {out}")
    if not args.no_plots:
        pdir = os.path.join(args.session, "plots")
        plot(S, pdir, args.fs)
        print(f"Wykresy: {pdir}/zones_per_link.png, link_vs_label.png, timeline.png")


if __name__ == "__main__":
    main()
