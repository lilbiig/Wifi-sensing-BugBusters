#!/usr/bin/env python3
"""Wykresy do dokumentacji (docs/img/*.png) liczone na prawdziwych nagraniach z esp_workshop/data.

Wszystkie cechy i flagi pochodzą z tego samego silnika co tryb na żywo (`rt_engine.Engine`), uruchomionego
na nagraniu jak na strumieniu. Osie czasu operatora (prawda) są w `docs/dane/osie_czasu.json`.

    .venv/bin/python docs/make_figures.py            # wszystkie wykresy (pierwsze uruchomienie ~1–2 min)
    .venv/bin/python docs/make_figures.py --bez-cache

Wymaga matplotlib (nie jest potrzebny do działania systemu). Wyniki liczbowe trafiają też do
`docs/dane/wyniki.json`, skąd są przepisane do docs/walidacja.md.
"""
import argparse
import json
import os
import pickle
import sys

import numpy as np

DOCS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(DOCS)
DATA = os.path.normpath(os.path.join(ROOT, "..", "esp_workshop", "data"))
IMG = os.path.join(DOCS, "img")
CACHE = os.path.join(ROOT, "state", "docs_cache")
sys.path.insert(0, ROOT)

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from scipy import signal  # noqa: E402

import dsp  # noqa: E402
import rt_engine as E  # noqa: E402
from rt_sources import ReplaySource  # noqa: E402

# ------------------------------------------------------------------ styl (paleta referencyjna, jasny motyw)
INK, INK2, GRID, SURF = "#191919", "#666666", "#e6e6e6", "#ffffff"
C1, C2, C3, C4, C5, C6, C7, C8 = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"
TRUTH_FILL = "#efefef"
plt.rcParams.update({
    "figure.facecolor": SURF, "axes.facecolor": SURF, "savefig.facecolor": SURF, "font.size": 9.5,
    "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.7, "axes.spines.top": False, "axes.spines.right": False,
    "axes.titlesize": 10.5, "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlecolor": INK,
    "lines.linewidth": 1.6, "legend.frameon": False, "legend.fontsize": 8.5, "figure.dpi": 110,
})

RECS = {   # nagranie: (plik, przesunięcie wideo -> dane [s] szacowane z obecności i ruchu, kalibracja [s])
    "dlugie2": ("dlugie2/0/0_osoba1_01.csv", None, 0.0),
    "1605": ("20261201_1605/0/0_osoba1_01.csv", None, 0.0),
}
TOL = 5.0        # sekundy wokół zmian na osi czasu operatora pomijane w ocenie (czasy z wideo są przybliżone)


def save(fig, name):
    os.makedirs(IMG, exist_ok=True)
    fig.savefig(os.path.join(IMG, name), dpi=130, bbox_inches="tight")
    plt.close(fig)
    print("  ->", os.path.relpath(os.path.join(IMG, name), ROOT))


def cached(name, fn, use):
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, name + ".pkl")
    if use and os.path.exists(p):
        with open(p, "rb") as fh:
            return pickle.load(fh)
    v = fn()
    with open(p, "wb") as fh:
        pickle.dump(v, fh)
    return v


# ------------------------------------------------------------------ uruchomienie silnika na nagraniu
def run_engine(paths, calib_s=0.0, baseline_path=None, baseline_out=None):
    src = ReplaySource(paths, speed=0, keep_gaps=True)
    eng = E.Engine(log=lambda *_: None, calib_s=calib_s, baseline_path=baseline_path, baseline_out=baseline_out)
    t0 = src.timeline[0][0]
    outs, nxt = [], None
    for t, p, _ in src:
        nxt = t + E.HOP_S if nxt is None else nxt
        while t >= nxt:
            o = eng.step(nxt)
            rec = eng.history[-1] if eng.history and eng.history[-1]["t"] == nxt else {}
            outs.append({"t": nxt - t0, "mode": o.get("mode", ""), "flags": o.get("flags", {}), "raw": o.get("raw"),
                         "features": o.get("features"), "events": [{**e, "t": e["t"] - t0} for e in o.get("events", [])],
                         "anomaly_keys": o.get("anomaly_keys", []), "af_sec": o.get("af_sec"),
                         "doors": [d - t0 for d in o.get("doors_new", [])], "state": rec.get("state"),
                         "E": rec.get("E"), "ft": [x - t0 for x in rec.get("ft", [])], "f85": rec.get("f85"),
                         "refE": (eng.reference(nxt) or {}).get("E") if o.get("features") else None})
            nxt += E.HOP_S
        eng.ingest(p)
    link = eng.links_primary()
    return {"outs": outs, "t0": t0, "primary": eng.primary, "link": (link.rx, link.mac),
            "links": {l.name: (l.rx, l.mac) for l in eng.links.values()}}


def primary_csi(path, rx, mac, t0):
    """Pakiety łącza głównego: czasy względne, zespolone CSI na ważnych podnośnych, RSSI."""
    src = ReplaySource([path], speed=0, keep_gaps=True)
    T, Cx, R = [], [], []
    for t, p, _ in src:
        if p.rx == rx and p.mac == mac:
            raw = p.raw.astype(np.float32)
            T.append(t - t0)
            Cx.append((raw[1::2] + 1j * raw[0::2])[E.VALID_IDX.get(p.sec, E.VALID_IDX[0])])
            R.append(p.rssi)
    return np.array(T), np.array(Cx), np.array(R, float)


def doppler_image(T, Cx, t_from, t_to):
    """Spektrogram Dopplera dokładnie jak w rt_engine._record: okno 8 s co 1 s, z każdego okna ramki z [t-2, t-1]."""
    cols, ftimes, f_axis = [], [], None
    for now in np.arange(t_from + E.DOP_WIN_S, t_to, E.HOP_S):
        m = (T > now - E.DOP_WIN_S) & (T <= now)
        tt, cc = T[m], Cx[m]
        if len(tt) < 60 or tt[-1] - tt[0] < 3:
            continue
        a, _ = dsp.hampel(dsp.normalized_amp(cc), k=5)
        tn, x, _ = dsp.resample(tt, a, E.FS_D, max_gap=0.25)
        x = dsp.butter_filter(x, E.FS_D, lo=0.5, order=3)
        pcs, _, _ = dsp.pca(x, 3)
        S = None
        for k in range(pcs.shape[1]):
            f, ts, Sk = signal.spectrogram(pcs[:, k], E.FS_D, nperseg=32, noverlap=28, mode="psd")
            S = Sk if S is None else S + Sk
        ft = ts + tn[0]
        sel = (ft > now - E.DOP_LAG_S - E.HOP_S) & (ft <= now - E.DOP_LAG_S)
        cols.append(S[:, sel])
        ftimes += ft[sel].tolist()
        f_axis = f
    return np.array(ftimes), f_axis, np.concatenate(cols, axis=1)


# ------------------------------------------------------------------ prawda z osi czasu operatora
def load_truth():
    with open(os.path.join(DOCS, "dane", "osie_czasu.json")) as fh:
        return json.load(fh)


def truth_at(gt, v, tol=TOL):
    segs = gt["segments"]
    for a, b, n, m, w, *_ in segs:
        if a <= v < b:
            if tol and any(abs(v - x) < tol for x in (a, b) if x not in (segs[0][0], segs[-1][1])):
                return None
            return n, m, w
    return None


def decided(outs):
    return [o for o in outs if o["features"] and "ktos_jest" in o["flags"]]


def score(outs, gt, off):
    res = {k: {"tp": 0, "fn": 0, "fp": 0, "tn": 0} for k in ("ktos_jest", "wiecej", "idzie", "wzm")}
    for o in decided(outs):
        tr = truth_at(gt, o["t"] - off)
        if tr is None:
            continue
        n, m, w = tr
        F = o["flags"]
        for k, p, t in (("ktos_jest", F["ktos_jest"], None if n is None else n > 0),
                        ("wiecej", F["wiecej_niz_jedna_osoba"], None if n is None else n > 1),
                        ("idzie", F["ktos_idzie"], None if m is None else bool(m)),
                        ("wzm", F["wzmozony_ruch"], None if w is None else bool(w))):
            if t is not None:
                res[k]["tp" if p and t else "fn" if t else "fp" if p else "tn"] += 1
    for r in res.values():
        tpr = r["tp"] / (r["tp"] + r["fn"]) if r["tp"] + r["fn"] else None
        tnr = r["tn"] / (r["tn"] + r["fp"]) if r["tn"] + r["fp"] else None
        r["czulosc"], r["swoistosc"] = tpr, tnr
        vals = [x for x in (tpr, tnr) if x is not None]
        r["bal_acc"] = float(np.mean(vals)) if vals else None
        r["n"] = r["tp"] + r["fn"] + r["fp"] + r["tn"]
    return res


def estimate_offset(outs, gt):
    """Przesunięcie wideo -> dane tylko z flag obecności i ruchu (nie z ocenianych progów liczby osób / wzmożenia)."""
    def acc(off):
        s = score(outs, gt, off)
        return sum((s[k]["bal_acc"] or 0) for k in ("ktos_jest", "idzie"))
    return max(range(0, 31), key=acc)


def shade_truth(ax, gt, off, key, color=TRUTH_FILL, t_max=None):
    """Tło: przedziały, w których według operatora warunek jest prawdziwy (przesunięte do czasu danych)."""
    idx = {"osoby": 2, "ruch": 3, "wzm": 4}[key[0]]
    for s in gt["segments"]:
        v = s[idx]
        if v is None:
            continue
        on = key[1](v)
        if on:
            ax.axvspan(s[0] + off, min(s[1] + off, t_max or 1e9), color=color, lw=0, zorder=0)


# ------------------------------------------------------------------ dane
def compute_long(use_cache):
    gt_all = load_truth()
    out = {}
    for name, (rel, _, calib) in RECS.items():
        r = cached(f"long_{name}", lambda rel=rel, calib=calib: run_engine([os.path.join(DATA, rel)], calib), use_cache)
        gt = gt_all[name]
        off = estimate_offset(r["outs"], gt)
        r["off"], r["score"], r["gt"] = off, score(r["outs"], gt, off), gt
        out[name] = r
    return out


def compute_static(use_cache):
    """Obecność statyczna: podstawa z pusty_01, ocena na pozostałych nagraniach pustej sali i osobie w sektorach."""
    res = {}
    for sess in ("sala1", "lezaki5", "lezaki4", "lezaki3", "lezaki2"):
        sdir = os.path.join(DATA, sess)
        if not os.path.isdir(sdir):
            continue

        def work(sdir=sdir, sess=sess):
            empties = sorted(f for f in os.listdir(os.path.join(sdir, "pusty")) if f.endswith(".csv"))
            bl = os.path.join(CACHE, f"baseline_{sess}.json")
            os.makedirs(CACHE, exist_ok=True)
            first = os.path.join(sdir, "pusty", empties[0])
            src = ReplaySource([first], speed=0)
            dur = src.timeline[-1][1] - src.timeline[0][0]
            if os.path.exists(bl):
                os.remove(bl)
            run_engine([first], calib_s=max(6.0, dur - 3), baseline_out=bl)
            if not os.path.exists(bl):
                raise RuntimeError(f"kalibracja z {empties[0]} nieudana (za mało spójnych danych) – sesja pominięta")
            vals = {}
            for lab in sorted(os.listdir(sdir)):
                d = os.path.join(sdir, lab)
                if lab.startswith("_") or not os.path.isdir(d):
                    continue
                for f in sorted(os.listdir(d)):
                    if not f.endswith(".csv") or (lab == "pusty" and f == empties[0]):
                        continue
                    r = run_engine([os.path.join(d, f)], baseline_path=bl)
                    vals.setdefault(lab, []).extend(
                        [{"dev": o["features"]["dev_ratio"], "obecnosc": o["flags"]["ktos_jest"]} for o in decided(r["outs"])])
            return vals
        try:
            res[sess] = cached(f"static_{sess}", work, use_cache)
        except (SystemExit, Exception) as e:      # noqa: BLE001
            print(f"  ! {sess}: {e}")
    return res


# ------------------------------------------------------------------ wykresy
def fig_pipeline(L):
    r = L["dlugie2"]
    T, Cx, R = primary_csi(os.path.join(DATA, RECS["dlugie2"][0]), *r["link"], r["t0"])
    a0, a1 = 18.0, 46.0
    m = (T >= a0) & (T <= a1)
    t, c = T[m], Cx[m]
    amp = np.abs(c)
    norm = dsp.normalized_amp(c)
    ham, bad = dsp.hampel(norm, k=5)
    rms = np.sqrt((amp ** 2).mean(1))
    fig, ax = plt.subplots(4, 1, figsize=(9, 8.2), sharex=True, gridspec_kw={"height_ratios": [1, 2.2, 2.2, 1.2]})
    ax[0].plot(t, rms, color=C1, lw=1.2)
    ax[0].set_title("1. Moc pakietu (RMS amplitudy po podnośnych) – skoki AGC odbiornika")
    ax[0].set_ylabel("RMS")
    ext = [t[0], t[-1], 0, amp.shape[1]]
    ax[1].imshow(amp.T, aspect="auto", origin="lower", extent=ext, cmap="Blues", interpolation="nearest")
    ax[1].set_title("2. Surowa amplituda |CSI| (podnośne × czas)")
    ax[1].set_ylabel("podnośna"); ax[1].grid(False)
    ax[2].imshow(ham.T, aspect="auto", origin="lower", extent=ext, cmap="Blues", interpolation="nearest",
                 vmin=np.percentile(ham, 2), vmax=np.percentile(ham, 98))
    ax[2].set_title("3. Po normalizacji AGC (÷ RMS pakietu) i filtrze Hampela – widać wzór ruchu")
    ax[2].set_ylabel("podnośna"); ax[2].grid(False)
    k = int(np.argmax(norm.std(0)))
    ax[3].plot(t, norm[:, k], color="#b0b0b0", lw=0.8, label="po normalizacji")
    ax[3].plot(t, ham[:, k], color=C1, lw=1.2, label="po filtrze Hampela")
    ax[3].scatter(t[bad[:, k]], norm[bad[:, k], k], s=12, color=C8, zorder=3, label="impuls zastąpiony medianą")
    ax[3].set_title(f"4. Jedna podnośna (nr {k}) – usunięte impulsy")
    ax[3].legend(loc="upper left", ncol=3); ax[3].set_xlabel("czas od początku nagrania dlugie2 [s]")
    gt = L["dlugie2"]["gt"]
    for s in gt["segments"]:
        x = s[0] + r["off"]
        if a0 < x < a1:
            for a in ax:
                a.axvline(x, color=INK2, lw=0.8, ls="--")
            ax[0].text(x + 0.3, ax[0].get_ylim()[1], s[5], va="top", fontsize=8, color=INK2)
    fig.tight_layout()
    save(fig, "01_przetwarzanie_csi.png")


def fig_doppler(L):
    r = L["dlugie2"]
    T, Cx, _ = primary_csi(os.path.join(DATA, RECS["dlugie2"][0]), *r["link"], r["t0"])
    ft, f, S = doppler_image(T, Cx, T[0], T[-1])
    band = f >= 1.0
    E_ = S[band].sum(0)
    refE = np.median([o["refE"] for o in r["outs"] if o["refE"]])
    cum = np.cumsum(S[band], 0) / np.maximum(E_, 1e-18)
    f85 = f[band][np.argmax(cum >= 0.85, 0)]
    fig, ax = plt.subplots(3, 1, figsize=(10, 7.4), sharex=True, gridspec_kw={"height_ratios": [2.3, 1.3, 1.3]})
    ax[0].pcolormesh(ft, f, 10 * np.log10(S + 1e-12), shading="nearest", cmap="Blues",
                     vmin=np.percentile(10 * np.log10(S + 1e-12), 30), vmax=np.percentile(10 * np.log10(S + 1e-12), 99.5))
    ax[0].axhline(1.0, color=C2, lw=1, ls="--")
    ax[0].text(ft[0] + 1, 1.6, "pasmo ruchu ≥ 1 Hz", color=INK, fontsize=8, bbox=dict(facecolor=SURF, edgecolor="none", alpha=0.85, pad=1.5))
    ax[0].set_ylabel("częstotliwość [Hz]"); ax[0].grid(False)
    ax[0].set_title("Spektrogram Dopplera (suma 3 składowych PCA, okno 8 s jak w silniku) – dlugie2")
    ax[1].semilogy(ft, E_ / refE, color=C1, lw=0.7)
    ax[1].axhline(E.T_ACTIVE_E, color=INK2, lw=1, ls="--")
    ax[1].text(ft[-1], E.T_ACTIVE_E * 0.55, f"ramka aktywna > {E.T_ACTIVE_E:.0f}× pustej sali", ha="right", va="top", fontsize=8, color=INK, bbox=dict(facecolor=SURF, edgecolor="none", alpha=0.85, pad=1.5))
    ax[1].set_ylabel("energia / podstawa")
    ax[1].set_title("Energia ruchu w ramce względem pustej sali")
    sp = np.where(E_ / refE > E.T_ACTIVE_E, f85 * E.LAMBDA, np.nan)
    ax[2].plot(ft, sp, ".", ms=2.5, color=C2)
    ax[2].axhline(E.T_WZM_SPEED, color=INK2, lw=1, ls="--")
    ax[2].text(ft[-1], E.T_WZM_SPEED + 0.15, f"wzmożony: p90 ≥ {E.T_WZM_SPEED} m/s", ha="right", fontsize=8, color=INK, bbox=dict(facecolor=SURF, edgecolor="none", alpha=0.85, pad=1.5))
    ax[2].set_ylabel("m/s"); ax[2].set_ylim(0, 4)
    ax[2].set_title("Prędkość zmiany długości ścieżki f85·λ (tylko ramki aktywne)")
    ax[2].set_xlabel("czas od początku nagrania [s]")
    gt = r["gt"]
    for a in ax[1:]:
        shade_truth(a, gt, r["off"], ("ruch", lambda v: v == 1))
    for a in ax[1:]:
        shade_truth(a, gt, r["off"], ("wzm", lambda v: v == 1), color="#fde3d4")
    ax[1].text(0.005, 0.97, "tło szare: operator – ktoś chodzi, pomarańczowe: wzmożony ruch", transform=ax[1].transAxes,
               fontsize=8, va="top", color=INK, bbox=dict(facecolor=SURF, edgecolor="none", alpha=0.85, pad=1.5))
    fig.tight_layout()
    save(fig, "02_doppler.png")


def fig_profile(S):
    """Profil statyczny: pusta sala vs osoba w sektorach (sala1) + odchylenie od podstawy dla wszystkich nagrań."""
    sess = "sala1" if "sala1" in S else next(iter(S))
    sdir = os.path.join(DATA, sess)
    profs = {}
    for lab in ("pusty", "a1", "b2", "c1"):
        fs = sorted(x for x in os.listdir(os.path.join(sdir, lab)) if x.endswith(".csv"))
        r = run_engine([os.path.join(sdir, lab, fs[-1])])
        T, Cx, _ = primary_csi(os.path.join(sdir, lab, fs[-1]), *r["link"], r["t0"])
        profs[lab] = dsp.hampel(dsp.normalized_amp(Cx), k=5)[0].mean(0)
    fig, ax = plt.subplots(1, 2, figsize=(10.5, 3.8), gridspec_kw={"width_ratios": [1.5, 1]})
    for lab, col in zip(profs, (INK, C1, C2, C3)):
        ax[0].plot(profs[lab], color=col, lw=2.2 if lab == "pusty" else 1.4, label="pusta sala" if lab == "pusty" else f"osoba w {lab}")
    ax[0].set_title(f"Średni profil amplitudy łącza głównego ({sess})")
    ax[0].set_xlabel("podnośna (ważne indeksy)"); ax[0].set_ylabel("amplituda / RMS"); ax[0].legend(ncol=4, loc="lower center")
    labs = list(profs)
    M = np.array([[1 - np.corrcoef(profs[a], profs[b])[0, 1] for b in labs] for a in labs])
    im = ax[1].imshow(M, cmap="Blues")
    ax[1].set_xticks(range(len(labs)), labs); ax[1].set_yticks(range(len(labs)), labs); ax[1].grid(False)
    for i in range(len(labs)):
        for j in range(len(labs)):
            ax[1].text(j, i, f"{M[i, j]:.4f}", ha="center", va="center", fontsize=8,
                       color=SURF if M[i, j] > M.max() * 0.6 else INK)
    ax[1].set_title("1 − korelacja profili (różnica kształtu)")
    fig.colorbar(im, ax=ax[1], fraction=0.046)
    fig.tight_layout()
    save(fig, "03_profil_statyczny.png")


def fig_static_dist(S):
    sess = [s for s in S if S[s]]
    fig, axes = plt.subplots(1, len(sess), figsize=(3.0 * len(sess), 3.9), sharey=True, squeeze=False)
    summary = {}
    for ax, s in zip(axes[0], sess):
        labs = ["pusty"] + sorted(k for k in S[s] if k != "pusty")
        rng = np.random.default_rng(0)
        for i, lab in enumerate(labs):
            v = np.array([x["dev"] for x in S[s].get(lab, []) if x["dev"] is not None])
            if not len(v):
                continue
            col = C1 if lab == "pusty" else C2
            ax.scatter(i + rng.uniform(-0.18, 0.18, len(v)), np.maximum(v, 0.05), s=9, color=col, alpha=0.55, lw=0)
            ax.plot([i - 0.28, i + 0.28], [np.median(np.maximum(v, 0.05))] * 2, color=INK, lw=2)
        ax.set_yscale("log")
        ax.axhline(E.T_PRESENCE_DEV, color=INK2, ls="--", lw=1)
        ax.set_xticks(range(len(labs)), labs, rotation=0)
        ax.set_title(s)
        neg = [x["dev"] > E.T_PRESENCE_DEV for x in S[s].get("pusty", []) if x["dev"] is not None]
        pos = {k: [x["dev"] > E.T_PRESENCE_DEV for x in S[s].get(k, []) if x["dev"] is not None] for k in labs[1:]}
        allpos = [v for k in pos for v in pos[k]]
        summary[s] = {"pusty_ponizej_progu": float(1 - np.mean(neg)) if neg else None,
                      "osoba_powyzej_progu": float(np.mean(allpos)) if allpos else None,
                      "osoba_powyzej_progu_wg_sektora": {k: round(float(np.mean(v)), 2) for k, v in pos.items() if v},
                      "n_pusty": len(neg), "n_osoba": len(allpos)}
    axes[0][0].set_ylabel("odchylenie profilu / szum podstawy")
    axes[0][-1].text(len(labs) - 0.5, E.T_PRESENCE_DEV * 1.15, f"próg {E.T_PRESENCE_DEV:.0f}×", ha="right", fontsize=8, color=INK2)
    fig.suptitle("Obecność statyczna: podstawa z jednego nagrania pustej sali, ocena na pozostałych (punkt = 1 s)",
                 x=0.01, ha="left", fontsize=10.5, fontweight="bold")
    fig.tight_layout()
    save(fig, "06_obecnosc_statyczna.png")
    return summary


def feat(outs, key):
    return np.array([(o["features"] or {}).get(key) if o["features"] else np.nan for o in outs], dtype=float)


def fig_features(L, name, fname):
    r = L[name]
    o = decided(r["outs"])
    t = np.array([x["t"] for x in o])
    gt, off = r["gt"], r["off"]
    rows = [("dev_ratio", "zmiana profilu / szum", E.T_PRESENCE_DEV, ("osoby", lambda v: v > 0), "ktoś jest (statycznie)", True),
            ("active_fraction", "udział ramek aktywnych (4 s)", E.T_MOVING_ACTIVE, ("ruch", lambda v: v == 1), "ktoś idzie", False),
            ("energy_ratio_6s", "mediana energii / podstawa (6 s)", E.T_MULTI_ENERGY, ("osoby", lambda v: v > 1), "więcej niż jedna osoba", True),
            ("_wzm", "max(E/10, v/1,8, rel/2,5)", 1.0, ("wzm", lambda v: v == 1), "wzmożony ruch (gdy ktoś idzie)", True)]
    fig, axes = plt.subplots(len(rows), 1, figsize=(10, 9), sharex=True)
    for ax, (k, lab, thr, tk, fl, logy) in zip(axes, rows):
        shade_truth(ax, gt, off, tk, t_max=t[-1])
        idx = {"osoby": 2, "ruch": 3, "wzm": 4}[tk[0]]
        for sg in gt["segments"]:
            if sg[idx] is None:
                ax.axvspan(sg[0] + off, min(sg[1] + off, t[-1]), facecolor="none", hatch="////", edgecolor="#dddddd", lw=0, zorder=0)
        if k == "_wzm":
            v = np.array([max((x["features"]["energy_ratio_6s"] or 0) / E.T_WZM_ENERGY, (x["features"]["path_speed_p90"] or 0) / E.T_WZM_SPEED,
                              (x["features"]["rel_to_typical_motion"] or 0) / E.T_WZM_REL) if x["flags"]["ktos_idzie"] else np.nan for x in o])
        else:
            v = feat(o, k)
        if logy:
            ax.set_yscale("log")
            v = np.maximum(v, 0.05)
        ax.plot(t, v, color=C1, lw=1.2)
        if logy:
            from matplotlib.ticker import FuncFormatter, NullFormatter
            ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
            ax.yaxis.set_minor_formatter(NullFormatter())
            if k == "_wzm":
                from matplotlib.ticker import FixedLocator
                ax.yaxis.set_major_locator(FixedLocator([0.3, 0.5, 1, 2, 3]))
        ax.axhline(thr, color=C8, lw=1, ls="--")
        ax.text(t[-1], thr, f" próg {thr:g}", va="center", fontsize=8, color=INK2)
        ax.set_ylabel(lab, fontsize=8.5)
        ax.set_title(f"{fl}: cecha i próg (tło szare: wg operatora prawda, kreskowane: nie wiadomo)", fontsize=9.5)
    axes[-1].set_xlabel(f"czas od początku nagrania {name} [s] (oś operatora przesunięta o {off} s)")
    fig.tight_layout()
    save(fig, fname)


def fig_flags_vs_truth(L, name, fname):
    r = L[name]
    o = r["outs"]
    t = np.array([x["t"] for x in o])
    gt, off = r["gt"], r["off"]
    rows = [("ktoś jest", "ktos_jest", 2, lambda v: v > 0), ("więcej niż 1 osoba", "wiecej_niz_jedna_osoba", 2, lambda v: v > 1),
            ("ktoś idzie", "ktos_idzie", 3, lambda v: v == 1), ("wzmożony ruch", "wzmozony_ruch", 4, lambda v: v == 1)]
    fig, ax = plt.subplots(figsize=(10, 3.9))
    y = 0
    ticks = []
    for lab, key, idx, fn in rows:
        for s in gt["segments"]:
            v = s[idx]
            a, b = s[0] + off, min(s[1] + off, t[-1])
            if b <= 0:
                continue
            if v is None:
                ax.add_patch(Rectangle((max(a, 0), y + 0.55), b - max(a, 0), 0.35, color="#f6f6f6", hatch="////", ec="#cfcfcf", lw=0))
            elif fn(v):
                ax.add_patch(Rectangle((max(a, 0), y + 0.55), b - max(a, 0), 0.35, color="#9c9c9c", lw=0))
        on = np.array([bool(x["flags"].get(key)) for x in o])
        for i in np.where(on)[0]:
            ax.add_patch(Rectangle((t[i] - 0.5, y + 0.1), 1.0, 0.35, color=C1, lw=0))
        ticks += [(y + 0.72, f"{lab} – operator"), (y + 0.28, f"{lab} – system")]
        y += 1.25
    for x in o:
        for e in x["events"]:
            mk = {"weszla_jedna_osoba": ("v", C3), "weszlo_wiecej_niz_jedna": ("v", C7), "wszyscy_wyszli": ("^", C2),
                  "ruch_po_bezruchu": ("d", C4)}.get(e["event"], ("o", INK2))
            ax.plot(e["t"], y + 0.15, mk[0], color=mk[1], ms=8, mec=SURF, mew=1.5)
    for v, kind, n in gt["events"]:
        ax.plot(v + off, y + 0.6, "v" if kind == "wejscie" else "^", color="#9c9c9c", ms=7)
    ticks += [(y + 0.15, "zdarzenia – system"), (y + 0.6, "zdarzenia – operator")]
    ax.set_yticks([a for a, _ in ticks], [b for _, b in ticks], fontsize=8)
    ax.set_xlim(0, t[-1]); ax.set_ylim(-0.1, y + 0.9); ax.grid(axis="y", visible=False)
    ax.set_xlabel(f"czas od początku nagrania {name} [s]")
    from matplotlib.lines import Line2D
    h = [Rectangle((0, 0), 1, 1, color="#9c9c9c"), Rectangle((0, 0), 1, 1, color="#f6f6f6", hatch="////", ec="#cfcfcf"),
         Rectangle((0, 0), 1, 1, color=C1),
         Line2D([], [], marker="v", ls="", color=C3, ms=7), Line2D([], [], marker="v", ls="", color=C7, ms=7),
         Line2D([], [], marker="^", ls="", color=C2, ms=7), Line2D([], [], marker="d", ls="", color=C4, ms=7)]
    ax.legend(h, ["operator: tak", "operator: nie wiadomo", "system: flaga włączona", "weszła 1 osoba", "weszło > 1",
                  "wszyscy wyszli", "ruch po bezruchu"], ncol=7, loc="upper center", bbox_to_anchor=(0.5, -0.2), fontsize=7.5)
    ax.set_title(f"Flagi systemu vs oś czasu operatora – {name}")
    fig.tight_layout()
    save(fig, fname)


def fig_distributions(L):
    """Rozkład cechy w sekundach, gdy warunek jest prawdziwy / fałszywy (wg operatora), z progiem silnika."""
    specs = [("ktoś jest (dlugie2)", ["dlugie2"], "dev_ratio", 2, lambda v: v > 0, E.T_PRESENCE_DEV, True,
              "zmiana profilu / szum", ("nikogo", "ktoś jest")),
             ("ktoś idzie", ["dlugie2", "1605"], "active_fraction", 3, lambda v: v == 1, E.T_MOVING_ACTIVE, False,
              "udział ramek aktywnych", ("bez ruchu", "chodzi")),
             ("więcej niż 1 osoba (gdy ktoś idzie)", ["dlugie2", "1605"], "energy_ratio_6s", 2, lambda v: v > 1, E.T_MULTI_ENERGY, True,
              "mediana energii / podstawa", ("1 osoba", "2–3 osoby")),
             ("wzmożony ruch (gdy ktoś idzie)", ["dlugie2", "1605"], "_wzm", 4, lambda v: v == 1, 1.0, True,
              "max(E/10, v/1.8, rel/2.5)", ("zwykły ruch", "wzmożony"))]
    fig, axes = plt.subplots(1, 4, figsize=(12.5, 3.6))
    stats = {}
    for ax, (title, names, key, idx, fn, thr, logx, xl, cls) in zip(axes, specs):
        neg, pos = [], []
        for nm in names:
            r = L[nm]
            for o in decided(r["outs"]):
                tr = truth_at(r["gt"], o["t"] - r["off"])
                if tr is None or tr[idx - 2] is None:
                    continue
                f = o["features"]
                if key in ("energy_ratio_6s", "_wzm") and not o["flags"]["ktos_idzie"]:
                    continue
                if key == "_wzm":
                    v = max((f["energy_ratio_6s"] or 0) / E.T_WZM_ENERGY, (f["path_speed_p90"] or 0) / E.T_WZM_SPEED,
                            (f["rel_to_typical_motion"] or 0) / E.T_WZM_REL)
                else:
                    v = f[key]
                if v is None:
                    continue
                (pos if fn(tr[idx - 2]) else neg).append(max(v, 0.02) if logx else v)
        neg, pos = np.array(neg), np.array(pos)
        allv = np.concatenate([neg, pos])
        bins = np.logspace(np.log10(max(allv.min(), 0.02)), np.log10(allv.max() * 1.05), 30) if logx else np.linspace(0, 1, 26)
        ax.hist(neg, bins=bins, color=C1, alpha=0.55, label=f"{cls[0]} (n={len(neg)})")
        ax.hist(pos, bins=bins, color=C2, alpha=0.55, label=f"{cls[1]} (n={len(pos)})")
        if logx:
            ax.set_xscale("log")
        ax.axvline(thr, color=INK, ls="--", lw=1.2)
        ax.text(thr, ax.get_ylim()[1] * 0.97, f" próg {thr:g}", fontsize=8, va="top", color=INK2)
        if key == "_wzm":
            from matplotlib.ticker import FixedLocator, NullLocator, FuncFormatter
            ax.xaxis.set_major_locator(FixedLocator([0.2, 0.5, 1, 2]))
            ax.xaxis.set_minor_locator(NullLocator())
            ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}"))
        ax.set_title(title, fontsize=9.5); ax.set_xlabel(xl)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), fontsize=7.5, ncol=1)
        stats[title] = {"ponizej_progu_neg": float((neg < thr).mean()) if len(neg) else None,
                        "powyzej_progu_pos": float((pos >= thr).mean()) if len(pos) else None, "n_neg": len(neg), "n_pos": len(pos)}
    axes[0].set_ylabel("liczba sekund")
    fig.suptitle("Rozdzielność cech: sekundy, gdy warunek jest prawdziwy (pomarańczowe) i fałszywy (niebieskie) wg operatora",
                 x=0.01, ha="left", fontsize=10.5, fontweight="bold")
    fig.tight_layout()
    save(fig, "05_rozklady_cech.png")
    return stats


def fig_debounce(L):
    r = L["1605"]
    o = [x for x in decided(r["outs"]) if x["raw"]]
    t = np.array([x["t"] for x in o])
    m = (t >= 0) & (t <= 140)
    o, t = [x for x, k in zip(o, m) if k], t[m]
    rows = [("obecność", "obecnosc", "ktos_jest"), ("ruch", "ruch", "ktos_idzie"), ("więcej osób", "wiele_osob", "wiecej_niz_jedna_osoba")]
    fig, ax = plt.subplots(figsize=(10, 2.9))
    y, ticks = 0, []
    for lab, rk, fk in rows:
        raw = np.array([x["raw"][rk] for x in o])
        con = np.array([bool(x["flags"][fk]) for x in o])
        for i in np.where(raw)[0]:
            ax.add_patch(Rectangle((t[i] - 0.5, y + 0.55), 1, 0.35, color="#b9b9b9", lw=0))
        for i in np.where(con)[0]:
            ax.add_patch(Rectangle((t[i] - 0.5, y + 0.1), 1, 0.35, color=C1, lw=0))
        d = E.DEBOUNCE[rk]
        ticks += [(y + 0.72, f"{lab}: surowy wynik"), (y + 0.28, f"{lab}: flaga ({d['on']}/{d['off']} s)")]
        y += 1.2
    ax.set_yticks([a for a, _ in ticks], [b for _, b in ticks], fontsize=8)
    ax.set_xlim(t[0] - 1, t[-1] + 1); ax.set_ylim(-0.1, y); ax.grid(axis="y", visible=False)
    ax.set_xlabel("czas od początku nagrania 1605 [s]")
    ax.set_title("Potwierdzanie (debounce): flaga zmienia stan po N kolejnych zgodnych sekundach (włącz/wyłącz)")
    fig.tight_layout()
    save(fig, "07_potwierdzanie.png")


def fig_entries(L):
    r = L["dlugie2"]
    o = r["outs"]
    E_, T_ = [], []
    for x in o:
        if x["E"] and x["refE"]:
            E_ += list(np.array(x["E"]) / x["refE"]); T_ += x["ft"]
    E_, T_ = np.array(E_), np.array(T_)
    bins = np.arange(np.floor(T_[0]), T_[-1], E.BIN_S)
    tl = np.array([(E_[(T_ >= b) & (T_ < b + E.BIN_S)] > E.T_ACTIVE_E).mean() if ((T_ >= b) & (T_ < b + E.BIN_S)).any() else 0
                   for b in bins])
    lim = (0, 140)
    m = (bins >= lim[0]) & (bins <= lim[1])
    fig, ax = plt.subplots(figsize=(10, 3.2))
    cols = np.where(tl[m] >= 0.5, C2, np.where(tl[m] < E.T_PRESENCE_ACTIVE, "#cfcfcf", C4))
    ax.bar(bins[m] + E.BIN_S / 2, np.maximum(tl[m], 0.015), width=E.BIN_S * 0.8, color=cols, lw=0)
    ax.axhline(0.5, color=INK2, ls="--", lw=0.8); ax.axhline(E.T_PRESENCE_ACTIVE, color=INK2, ls=":", lw=0.8)
    ax.text(lim[1], 0.52, " aktywny ≥ 0,5", fontsize=8, color=INK2); ax.text(lim[1], E.T_PRESENCE_ACTIVE + 0.02, f" cisza < {E.T_PRESENCE_ACTIVE}", fontsize=8, color=INK2)
    EVM = {"weszla_jedna_osoba": ("v", C3, "weszła 1 osoba"), "weszlo_wiecej_niz_jedna": ("v", C7, "weszło > 1 osoba"),
           "wszyscy_wyszli": ("^", C2, "wszyscy wyszli"), "ruch_po_bezruchu": ("d", C4, "ruch po bezruchu")}
    seen = set()
    for x in o:
        for e in x["events"]:
            if lim[0] <= e["t"] <= lim[1]:
                mk, col, lab = EVM.get(e["event"], ("o", INK2, e["event"]))
                ax.plot(e["t"], 1.15, mk, color=col, ms=9, mec=SURF, mew=1.5, label=None if lab in seen else f"system: {lab}")
                seen.add(lab)
    for v, kind, n in r["gt"]["events"]:
        if lim[0] <= v + r["off"] <= lim[1]:
            ax.annotate(f"operator: {kind} ({n})", (v + r["off"], -0.03), xytext=(v + r["off"], -0.3), fontsize=7.5, ha="center",
                        color=INK2, arrowprops=dict(arrowstyle="-|>", color="#9c9c9c", lw=1.2))
    ax.set_ylim(-0.4, 1.3); ax.set_xlim(*lim); ax.set_yticks([0, 0.5, 1])
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.25), ncol=4)
    ax.set_ylabel("udział ramek aktywnych"); ax.set_xlabel("czas od początku nagrania dlugie2 [s]")
    ax.set_title("Wykrywanie wejść: oś 0,5 s – cisza ≥ 1,5 s (szare), potem ruch ≥ 3 s (pomarańczowe)")
    fig.tight_layout()
    save(fig, "08_wejscia.png")


def fig_accuracy(L):
    keys = [("ktos_jest", "ktoś jest"), ("idzie", "ktoś idzie"), ("wiecej", "więcej niż 1 osoba"), ("wzm", "wzmożony ruch")]
    fig, ax = plt.subplots(figsize=(8, 3.4))
    w = 0.36
    for j, (nm, col, lab) in enumerate((("dlugie2", C1, "dlugie2 – sala pusta przy starcie"),
                                        ("1605", C2, "1605 – ktoś w sali przy starcie"))):
        vals = [L[nm]["score"][k]["bal_acc"] or 0 for k, _ in keys]
        xs = np.arange(len(keys)) + (j - 0.5) * (w + 0.03)
        ax.bar(xs, vals, width=w, color=col, label=lab)
        for x, v in zip(xs, vals):
            ax.text(x, v + 0.015, f"{100 * v:.0f}%", ha="center", fontsize=8.5, color=INK)
    ax.axhline(0.5, color=INK2, ls=":", lw=1)
    ax.text(len(keys) - 0.5, 0.51, "losowo 50%", ha="right", fontsize=8, color=INK2)
    ax.set_xticks(range(len(keys)), [b for _, b in keys]); ax.set_ylim(0, 1.12); ax.set_yticks([0, .25, .5, .75, 1], ["0", "25", "50", "75", "100%"])
    ax.grid(axis="x", visible=False)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=2)
    ax.set_title("Trafność zbalansowana (średnia czułości i swoistości) na sekundach z osią operatora")
    fig.tight_layout()
    save(fig, "09_trafnosc.png")


def fig_zones():
    p = os.path.join(ROOT, "zdarzenia", "demo_lezaki5", "strefy.json")
    if not os.path.exists(p):
        print("  ! brak zdarzenia demo mapy stref (zones.py demo) – pomijam wykres 10")
        return None
    d = json.load(open(p))
    fr = d["frames"]
    labs = ["pusty", "a1", "b1", "c1", "a2", "b2", "c2"]
    show = ["pusty", "a1", "c1", "b2"]
    fig = plt.figure(figsize=(12, 5.6))
    gs = fig.add_gridspec(2, 4, width_ratios=[1, 1, 1.25, 1.25])
    W, H = d["room"]["w"], d["room"]["h"]
    for i, lab in enumerate(show):
        ax = fig.add_subplot(gs[i // 2, i % 2])
        imgs = np.array([f["img"] for f in fr if f.get("truth") == lab])
        img = np.median(imgs, 0)
        ax.imshow(img, origin="lower", extent=[0, W, 0, H], cmap="inferno", vmin=0, vmax=d["vmax"])
        for z in d["zones"]:
            ax.add_patch(Rectangle((z["x0"], z["y0"]), z["x1"] - z["x0"], z["y1"] - z["y0"], fill=False, ec="#ffffff", lw=0.6, alpha=0.6))
            ax.text((z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2, z["id"], color="#ffffff", ha="center", va="center", fontsize=8, alpha=0.8)
        for n in d["nodes"]:
            ax.plot(n["x"], n["y"], "s", color=C3, ms=7, mec="#ffffff", clip_on=False)
            ax.text(min(max(n["x"], 0.35), W - 0.35), n["y"] + (0.25 if n["y"] < H - 0.5 else -0.4), n["id"], color="#ffffff",
                    fontsize=7, ha="center", fontweight="bold")
        ax.set_title(f"osoba: {lab}" if lab != "pusty" else "pusta sala", fontsize=9.5)
        ax.set_xticks([]); ax.set_yticks([]); ax.grid(False)
    ax = fig.add_subplot(gs[:, 2:])
    pred = [str(f.get("zone")).lower() for f in fr if f.get("truth")]
    tru = [f["truth"] for f in fr if f.get("truth")]
    M = np.zeros((len(labs), len(labs)))
    for a, b in zip(tru, pred):
        if a in labs and b in labs:
            M[labs.index(a), labs.index(b)] += 1
    Mn = M / np.maximum(M.sum(1, keepdims=True), 1)
    ax.imshow(Mn, cmap="Blues", vmin=0, vmax=1)
    for i in range(len(labs)):
        for j in range(len(labs)):
            if M[i, j]:
                ax.text(j, i, f"{100 * Mn[i, j]:.0f}%", ha="center", va="center", fontsize=8.5, color=SURF if Mn[i, j] > 0.55 else INK)
    ax.set_xticks(range(len(labs)), labs); ax.set_yticks(range(len(labs)), labs); ax.grid(False)
    ax.set_xlabel("strefa wskazana przez model"); ax.set_ylabel("strefa prawdziwa (etykieta nagrania)")
    acc = float(np.trace(M) / M.sum())
    ax.set_title(f"Macierz pomyłek mapy stref – lezaki5, nagrania spoza treningu (trafność {100 * acc:.0f}%)", fontsize=9.5)
    fig.suptitle("Mapa stref (esp_workshop live_map): mediana heatmapy RTI dla etykiety i trafność strefy",
                 x=0.01, ha="left", fontsize=10.5, fontweight="bold")
    fig.tight_layout()
    save(fig, "10_mapa_stref.png")
    return {"trafnosc": acc, "klatek": int(M.sum())}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bez-cache", action="store_true")
    a = ap.parse_args()
    use = not a.bez_cache
    print("# silnik na długich nagraniach (dlugie2, 1605)…")
    L = compute_long(use)
    print("# obecność statyczna (sala1, lezaki2–5; sesja bez udanej kalibracji jest pomijana)…")
    S = compute_static(use)
    print("# wykresy:")
    fig_pipeline(L)
    fig_doppler(L)
    fig_profile(S)
    fig_features(L, "dlugie2", "04_cechy_dlugie2.png")
    dist = fig_distributions(L)
    st = fig_static_dist(S)
    fig_debounce(L)
    fig_entries(L)
    fig_accuracy(L)
    fig_flags_vs_truth(L, "dlugie2", "11_flagi_dlugie2.png")
    fig_flags_vs_truth(L, "1605", "12_flagi_1605.png")
    z = fig_zones()
    res = {"dlugie2": {"przesuniecie_s": L["dlugie2"]["off"], "ocena": L["dlugie2"]["score"]},
           "1605": {"przesuniecie_s": L["1605"]["off"], "ocena": L["1605"]["score"]},
           "rozdzielnosc": dist, "obecnosc_statyczna": st, "mapa_stref": z}
    with open(os.path.join(DOCS, "dane", "wyniki.json"), "w") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
