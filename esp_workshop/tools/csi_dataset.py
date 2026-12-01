#!/usr/bin/env python3
"""Wczytanie nagrań z ./esp.sh record -> amplitudy CSI, wykresy kontrolne, okna do ML.

    ./esp.sh analyze data/<sesja>                 # podsumowanie + wykresy + dataset.npz
    ./esp.sh analyze data/<sesja> -- --window 3 --step 1 --fs 50

Jako biblioteka (np. w notebooku):
    import sys; sys.path.insert(0, "tools")
    from csi_dataset import load_session, make_windows
    recs = load_session("data/20261201_1400")
    X, y, groups, meta = make_windows(recs, fs=50, window=2.0, step=0.5)

Format surowy ESP32-CSI-Tool (LLTF): 128 liczb = 64 podnośne × (urojona, rzeczywista).
Kolejność podnośnych: 0..31, -32..-1. Podnośne zerowe (DC i pasma ochronne) są
wykrywane automatycznie i odrzucane (maska `keep`).
"""
import argparse
import csv
import glob
import json
import os
import re
import sys

import numpy as np

ARR_RE = re.compile(r"\[([^\]]*)\]")


# ---------------------------------------------------------------- wczytywanie
def parse_csi_array(s, n_vals=128):
    m = ARR_RE.search(s)
    if not m:
        return None
    v = np.array(m.group(1).split(), dtype=np.int16)
    if len(v) < n_vals:
        return None
    return v[:n_vals]


def load_recording(path):
    """Zwraca dict: t [N], amp [N,64], phase [N,64], rssi [N], label, person, rep, file."""
    ts, raws, rssi, macs = [], [], [], []
    label = person = rep = None
    with open(path, newline="") as f:
        r = csv.reader(f)
        header = next(r)
        i_t, i_rssi, i_mac = header.index("pc_time"), header.index("rssi"), header.index("mac")
        i_lab, i_per, i_rep = header.index("label"), header.index("person"), header.index("rep")
        for row in r:
            if len(row) <= i_rssi:
                continue
            raw = parse_csi_array(row[-1])
            if raw is None:
                continue
            ts.append(float(row[i_t]))
            rssi.append(int(row[i_rssi]))
            macs.append(row[i_mac])
            raws.append(raw)
            label, person, rep = row[i_lab], row[i_per], int(row[i_rep])
    if not raws:
        return None
    raw = np.stack(raws).astype(np.float32)
    imag, real = raw[:, 0::2], raw[:, 1::2]
    return {
        "file": path, "label": label, "person": person, "rep": rep,
        "t": np.array(ts) - ts[0], "amp": np.hypot(imag, real), "phase": np.arctan2(imag, real),
        "rssi": np.array(rssi, dtype=np.float32), "mac": np.array(macs),
    }


def filter_mac(rec, mac):
    """Zostawia tylko pakiety od naszego nadajnika (inne urządzenia na kanale = szum)."""
    m = rec["mac"] == mac
    if m.all():
        return rec
    if m.sum() < 2:
        return None
    out = {k: (v[m] if isinstance(v, np.ndarray) and len(v) == len(m) else v) for k, v in rec.items()}
    out["t"] = out["t"] - out["t"][0]
    return out


def load_session(sess_dir, mac="auto", verbose=False):
    """mac="auto": zostaw tylko najczęstszy MAC w sesji (nasz nadajnik); None: bez filtra."""
    files = sorted(glob.glob(os.path.join(sess_dir, "*", "*.csv")))
    recs = [r for r in (load_recording(f) for f in files) if r is not None]
    if not recs:
        raise SystemExit(f"Brak nagrań w {sess_dir}")
    if mac:
        allm, cnt = np.unique(np.concatenate([r["mac"] for r in recs]), return_counts=True)
        if mac == "auto":
            mac = allm[cnt.argmax()]
        if verbose:
            print("Nadawcy w sesji: " + ", ".join(f"{m}={c}" for m, c in sorted(zip(allm, cnt), key=lambda x: -x[1])))
            print(f"Używam tylko: {mac}" + ("" if len(allm) == 1 else f"  (odrzucono {cnt.sum() - cnt[allm == mac].sum()} obcych pakietów)"))
        recs = [r for r in (filter_mac(r, mac) for r in recs) if r is not None]
    return recs


def active_subcarriers(recs, thresh=0.5):
    """Maska podnośnych z niezerową średnią amplitudą (odrzuca DC i guard)."""
    mean = np.concatenate([r["amp"] for r in recs]).mean(axis=0)
    return mean > thresh


# ---------------------------------------------------------------- przetwarzanie
def resample(rec, fs, keep):
    """Interpolacja do równego kroku 1/fs (pakiety przychodzą nierówno)."""
    t = rec["t"]
    tn = np.arange(0, t[-1], 1 / fs)
    a = rec["amp"][:, keep]
    out = np.empty((len(tn), a.shape[1]), dtype=np.float32)
    for j in range(a.shape[1]):
        out[:, j] = np.interp(tn, t, a[:, j])
    return tn, out


def motion_signal(amp, fs, win_s=0.5):
    """Prosty wskaźnik ruchu: odchylenie std amplitudy w przesuwnym oknie, uśrednione po podnośnych."""
    w = max(2, int(win_s * fs))
    if len(amp) < w:
        return np.zeros(len(amp))
    c = np.cumsum(np.vstack([np.zeros((1, amp.shape[1])), amp]), axis=0)
    c2 = np.cumsum(np.vstack([np.zeros((1, amp.shape[1])), amp ** 2]), axis=0)
    m = (c[w:] - c[:-w]) / w
    v = (c2[w:] - c2[:-w]) / w - m ** 2
    s = np.sqrt(np.clip(v, 0, None)).mean(axis=1)
    return np.concatenate([np.full(w - 1, s[0]), s])


def make_windows(recs, fs=50, window=2.0, step=0.5, trim=1.0, keep=None):
    """Tnie każde nagranie na okna. Zwraca X [n, window*fs, n_sub], y [n] (str),
    groups [n] (indeks nagrania — do podziału train/test bez przecieków), meta (list dict)."""
    keep = active_subcarriers(recs) if keep is None else keep
    W, S = int(window * fs), int(step * fs)
    X, y, groups, meta = [], [], [], []
    for gi, rec in enumerate(recs):
        _, a = resample(rec, fs, keep)
        a = a[int(trim * fs): len(a) - int(trim * fs)]  # obetnij wejście/wyjście z aktywności
        for s in range(0, len(a) - W + 1, S):
            X.append(a[s:s + W]); y.append(rec["label"]); groups.append(gi)
        meta.append({"file": rec["file"], "label": rec["label"], "person": rec["person"], "rep": rec["rep"]})
    if not X:
        raise SystemExit("Za krótkie nagrania na zadane okno — zmniejsz --window/--trim")
    return np.stack(X), np.array(y), np.array(groups), meta


# ---------------------------------------------------------------- raport
def summarize(recs, keep):
    labels = sorted({r["label"] for r in recs})
    print(f"\nNagrań: {len(recs)}   aktywne podnośne: {keep.sum()}/{len(keep)}")
    print(f"{'aktywność':<14}{'nagr.':>6}{'sek.':>8}{'pkt/s':>8}{'RSSI':>8}{'ruch':>8}")
    for lab in labels:
        rs = [r for r in recs if r["label"] == lab]
        dur = sum(r["t"][-1] for r in rs)
        rate = np.mean([len(r["t"]) / max(r["t"][-1], 1e-6) for r in rs])
        rssi = np.mean([r["rssi"].mean() for r in rs])
        mot = np.mean([np.std(r["amp"][:, keep], axis=0).mean() for r in rs])
        print(f"{lab:<14}{len(rs):>6}{dur:>8.1f}{rate:>8.1f}{rssi:>8.1f}{mot:>8.2f}")
    low = [r for r in recs if len(r["t"]) / max(r["t"][-1], 1e-6) < 10]
    if low:
        print(f"\n! {len(low)} nagrań ma < 10 pkt/s — rozważ powtórzenie: "
              + ", ".join(os.path.basename(r['file']) for r in low))


def plot(recs, keep, out_dir, fs):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    os.makedirs(out_dir, exist_ok=True)
    labels = sorted({r["label"] for r in recs})

    # 1) przegląd: heatmapa amplitudy (pierwsze nagranie każdej aktywności) + wskaźnik ruchu
    fig, axes = plt.subplots(len(labels), 1, figsize=(12, 2.2 * len(labels)), squeeze=False)
    vmax = np.percentile(np.concatenate([r["amp"][:, keep] for r in recs]), 99)
    for ax, lab in zip(axes[:, 0], labels):
        rec = next(r for r in recs if r["label"] == lab)
        tn, a = resample(rec, fs, keep)
        ax.imshow(a.T, aspect="auto", origin="lower", cmap="viridis", vmin=0, vmax=vmax,
                  extent=[0, tn[-1] if len(tn) else 1, 0, a.shape[1]])
        ax2 = ax.twinx()
        ax2.plot(tn, motion_signal(a, fs), color="white", lw=1)
        ax2.set_yticks([])
        ax.set_ylabel(lab, rotation=0, ha="right", va="center", fontsize=11)
        ax.set_yticks([])
    axes[-1, 0].set_xlabel("czas [s]  (kolor: amplituda na podnośnych, biała linia: ruch)")
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "overview.png"), dpi=110)
    plt.close(fig)

    # 2) rozkład wskaźnika ruchu per aktywność
    fig, ax = plt.subplots(figsize=(max(6, len(labels) * 1.1), 4))
    data = []
    for lab in labels:
        vals = []
        for r in recs:
            if r["label"] == lab:
                _, a = resample(r, fs, keep)
                vals.append(motion_signal(a, fs))
        data.append(np.concatenate(vals))
    ax.boxplot(data, showfliers=False)
    ax.set_xticks(range(1, len(labels) + 1), labels, rotation=30)
    ax.set_ylabel("wskaźnik ruchu")
    ax.set_title("Czy aktywności się różnią? (im bardziej rozdzielone pudełka, tym lepiej)")
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "motion_by_activity.png"), dpi=110)
    plt.close(fig)

    # 3) każde nagranie osobno
    per = os.path.join(out_dir, "recordings")
    os.makedirs(per, exist_ok=True)
    for r in recs:
        tn, a = resample(r, fs, keep)
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 4), sharex=True, height_ratios=[3, 1])
        ax1.imshow(a.T, aspect="auto", origin="lower", cmap="viridis", vmin=0, vmax=vmax,
                   extent=[0, tn[-1] if len(tn) else 1, 0, a.shape[1]])
        ax1.set_ylabel("podnośna")
        ax1.set_title(os.path.basename(r["file"]))
        ax2.plot(tn, motion_signal(a, fs))
        ax2.set_ylabel("ruch"); ax2.set_xlabel("czas [s]")
        fig.tight_layout()
        fig.savefig(os.path.join(per, os.path.basename(r["file"]).replace(".csv", ".png")), dpi=90)
        plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session", help="katalog sesji, np. data/20261201_1400")
    ap.add_argument("--fs", type=float, default=50, help="częstotliwość po resamplingu [Hz]")
    ap.add_argument("--window", type=float, default=2.0, help="długość okna [s]")
    ap.add_argument("--step", type=float, default=0.5, help="krok okna [s]")
    ap.add_argument("--trim", type=float, default=1.0, help="odcięcie początku/końca nagrania [s]")
    ap.add_argument("--mac", default="auto", help="MAC nadajnika (domyślnie: najczęstszy); 'all' = bez filtra")
    ap.add_argument("--no-plots", action="store_true")
    args = ap.parse_args()

    recs = load_session(args.session, mac=None if args.mac == "all" else args.mac, verbose=True)
    keep = active_subcarriers(recs)
    summarize(recs, keep)

    X, y, groups, meta = make_windows(recs, args.fs, args.window, args.step, args.trim, keep)
    out = os.path.join(args.session, "dataset.npz")
    np.savez_compressed(out, X=X, y=y, groups=groups, keep=keep, fs=args.fs,
                        window=args.window, step=args.step,
                        persons=np.array([meta[g]["person"] for g in groups]))
    json.dump(meta, open(os.path.join(args.session, "dataset_files.json"), "w"), indent=2)
    print(f"\nOkna: X={X.shape} (okna × próbki × podnośne), klasy: "
          + ", ".join(f"{l}={n}" for l, n in zip(*np.unique(y, return_counts=True))))
    print(f"Zapisano {out}")

    if not args.no_plots:
        pdir = os.path.join(args.session, "plots")
        plot(recs, keep, pdir, args.fs)
        print(f"Wykresy: {pdir}/overview.png, motion_by_activity.png, recordings/*.png")


if __name__ == "__main__":
    main()
