"""Analizy algorytmiczne (bez uczenia maszynowego) nagrań CSI.

Każda funkcja `analyze_*` zwraca słownik wyników (trafia do results.json i raportu)
i zapisuje swoje wykresy do katalogu `out`.
"""
import os
from collections import Counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import signal

import dsp
from csi_io import (ACT_ORDER, ACTIVITIES, COARSE, COARSE_NAMES, LAMBDA, N_MOVING, N_PEOPLE,
                    NOMINAL_RATE)

PRIMARY = "STA→rx2"
LINKS = ["STA→rx2", "STA→rx1", "TX2→rx1"]
COLORS = {a: plt.cm.tab10(i) for i, a in enumerate(ACT_ORDER)}
MIN_RATE_SPECTRAL = 15.0   # pkt/s – poniżej nie liczymy widm (oddech, Doppler)


def _mad_sigma(x):
    x = np.asarray(x)
    return float(1.4826 * np.median(np.abs(x - np.median(x)))) if len(x) else np.nan


def _rate(s):
    return s.n / max(s.duration, 1e-6)


def _save(fig, out, name):
    fig.tight_layout()
    path = os.path.join(out, name)
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return name


def _f(x, nd=3):
    """float -> json (NaN -> None)."""
    if x is None:
        return None
    x = float(x)
    return None if not np.isfinite(x) else round(x, nd)


# ====================================================================== baseline (pusty pokój)
def compute_baselines(recs):
    """Kalibracja na PIERWSZEJ połowie nagrania 'pusty' z tej samej sesji.
    Druga połowa pustego pokoju służy jako uczciwy test (nie była użyta do kalibracji)."""
    base = {}
    for r in recs:
        if r.activity != "pusty":
            continue
        for link, s in r.streams.items():
            if s.n < 20:
                continue
            a, _ = dsp.clean_amp(s)
            half = s.t[0] + s.duration / 2
            cal = s.t < half
            if cal.sum() < 10:
                continue
            prof = a[cal].mean(axis=0)
            _, mi = dsp.motion_index(s.t[cal], a[cal], win=1.0, step=0.25)
            _, mi2 = dsp.motion_index(s.t[cal], a[cal], win=2.0, step=0.5)
            _, dev = dsp.static_deviation(s.t[cal], a[cal], prof, win=2.0, step=0.25)
            _, sd = static_change_curve(s.t[cal], a[cal])
            if len(mi) == 0:
                continue
            base[(r.session, link)] = {
                "profile": prof, "half": half,
                "mi_med": float(np.median(mi)), "mi_sigma": max(_mad_sigma(mi), 0.05 * float(np.median(mi))),
                "mi_p95": float(np.percentile(mi, 95)),
                "mi2_med": float(np.median(mi2)) if len(mi2) else float(np.median(mi)),
                "dev_med": float(np.median(dev)) if len(dev) else np.nan,
                "dev_p95": float(np.percentile(dev, 95)) if len(dev) else np.nan,
                "sc_p99": float(np.percentile(sd, 99)) if len(sd) else np.nan,
                "rate": _rate(s),
            }
    return base


def eval_range(rec, s, base, trim=0.5):
    """Zakres czasu użyty do oceny: dla 'pusty' tylko druga (niekalibracyjna) połowa."""
    b = base.get((rec.session, s.link))
    t0 = s.t[0] + trim
    if rec.activity == "pusty" and b is not None:
        t0 = max(t0, b["half"])
    return t0, s.t[-1] - trim


# ====================================================================== 1. jakość danych
def analyze_quality(recs, info, out):
    rows = []
    for r in recs:
        for link in LINKS:
            s = r.streams.get(link)
            if s is None:
                rows.append({"rec": r.name, "link": link, "n": 0})
                continue
            iat = np.diff(s.t)
            rssi, nf = s.meta["rssi"], s.meta["noise_floor"]
            # dryf zegara ESP względem PC: local_timestamp [µs] ~ a * pc_time + b
            lt = s.meta["local_timestamp"].astype(np.float64) * 1e-6
            ok = np.r_[True, np.diff(lt) > 0]
            drift = jitter = np.nan
            if ok.sum() > 10:
                A = np.vstack([s.t[ok], np.ones(ok.sum())]).T
                coef, *_ = np.linalg.lstsq(A, lt[ok], rcond=None)
                drift = (coef[0] - 1) * 1e6
                res = lt[ok] - A @ coef
                jitter = np.std(res) * 1e3
            _, bad = dsp.clean_amp(s)
            row = {
                "rec": r.name, "session": r.session, "activity": r.activity, "link": link, "n": s.n,
                "rate": _f(_rate(s), 1),
                "loss_pct": _f(100 * (1 - _rate(s) / NOMINAL_RATE), 1) if link.startswith("STA") else None,
                "iat_med_ms": _f(np.median(iat) * 1e3, 1), "iat_p95_ms": _f(np.percentile(iat, 95) * 1e3, 1),
                "max_gap_s": _f(iat.max(), 2),
                "rssi_mean": _f(rssi.mean(), 1), "rssi_std": _f(rssi.std(), 2),
                "noise_floor": _f(nf.mean(), 1), "snr_db": _f((rssi - nf).mean(), 1),
                "ht_share": _f((s.meta["sig_mode"] == 1).mean(), 2),
                "hampel_outlier_pct": _f(100 * bad.mean(), 2),
                "clock_drift_ppm": _f(drift, 1), "serial_jitter_ms": _f(jitter, 2),
            }
            rows.append(row)

    # nadawca TX2: czy to beacony (interwał 102.4 ms)?
    iats = np.concatenate([np.diff(r.streams["TX2→rx1"].t) for r in recs if "TX2→rx1" in r.streams])
    beacon_ms = 102.4
    mult = iats * 1e3 / beacon_ms
    near = np.abs(mult - np.round(mult)) < 0.12
    tx2 = {"iat_median_ms": _f(np.median(iats) * 1e3, 1),
           "share_iat_near_multiple_of_102_4ms": _f(near[np.round(mult) >= 1].mean(), 3),
           "share_iat_below_50ms": _f((iats < 0.05).mean(), 3)}

    # HT vs legacy na STA→rx2: czy to ten sam kanał?
    ht_corr = []
    for r in recs:
        s = r.streams.get(PRIMARY)
        if s is None:
            continue
        a = dsp.normalized_amp(s.csi)
        m1 = s.meta["sig_mode"] == 1
        if m1.sum() > 10 and (~m1).sum() > 10:
            ht_corr.append(np.corrcoef(a[m1].mean(0), a[~m1].mean(0))[0, 1])

    # te same pakiety STA w obu odbiornikach (dopasowanie po czasie PC, |dt| < 3 ms)
    matched = []
    for r in recs:
        s1, s2 = r.streams.get("STA→rx1"), r.streams.get(PRIMARY)
        if s1 is None or s2 is None:
            continue
        idx = np.clip(np.searchsorted(s2.t, s1.t), 1, s2.n - 1)
        dt = np.minimum(np.abs(s2.t[idx] - s1.t), np.abs(s2.t[idx - 1] - s1.t))
        matched.append((r.name, s1.n, int((dt < 0.003).sum())))

    foreign = Counter()
    for r in recs:
        for (rx, mac), n in r.foreign.items():
            foreign[(rx, mac)] += n

    # wykresy
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.5))
    names = [r.name for r in recs]
    x = np.arange(len(recs))
    for i, link in enumerate(LINKS):
        rates = [next((q["rate"] or 0 for q in rows if q["rec"] == n and q["link"] == link), 0) for n in names]
        axes[0].bar(x + (i - 1) * 0.27, rates, 0.27, label=link)
        rs = [next((q.get("rssi_mean") or np.nan for q in rows if q["rec"] == n and q["link"] == link), np.nan)
              for n in names]
        axes[1].plot(x, rs, "o-", label=link)
    axes[0].axhline(NOMINAL_RATE, color="k", ls="--", lw=1, label="nominalnie 50/s")
    axes[0].set_ylabel("pakiety / s")
    axes[1].set_ylabel("RSSI [dBm]")
    for ax in axes:
        ax.set_xticks(x, names, rotation=60, ha="right", fontsize=8)
        ax.legend(fontsize=8)
    axes[0].set_title("Częstość pakietów per łącze")
    axes[1].set_title("Średnie RSSI per łącze")
    f1 = _save(fig, out, "01_quality_rates_rssi.png")

    fig, axes = plt.subplots(1, 3, figsize=(14, 3.6))
    for ax, link in zip(axes, LINKS):
        d = np.concatenate([np.diff(r.streams[link].t) for r in recs if link in r.streams]) * 1e3
        ax.hist(np.clip(d, 0, 400), bins=200, color="C0")
        ax.set_yscale("log")
        ax.set_title(f"{link}: odstęp między pakietami")
        ax.set_xlabel("ms (obcięte do 400)")
        if link == "TX2→rx1":
            for k in range(1, 4):
                ax.axvline(k * beacon_ms, color="r", ls=":", lw=1)
        else:
            ax.axvline(20, color="r", ls=":", lw=1)
    f2 = _save(fig, out, "02_quality_interarrival.png")

    return {"rows": rows, "tx2": tx2,
            "ht_vs_legacy_profile_corr": _f(np.mean(ht_corr), 4) if ht_corr else None,
            "same_packet_both_rx": matched,
            "foreign": [{"rx": k[0], "mac": k[1], "packets": v} for k, v in foreign.most_common()],
            "figures": [f1, f2]}


# ====================================================================== 2. odcisk kanału / pomieszczenia
def analyze_fingerprint(recs, info, out):
    res = {"figures": []}
    for link in ["STA→rx2", "TX2→rx1"]:
        items = [(r, r.streams[link]) for r in recs if link in r.streams and r.streams[link].n >= 20]
        profs = np.array([dsp.clean_amp(s)[0].mean(axis=0) for _, s in items])
        C = np.corrcoef(profs)
        labels = [r.name for r, _ in items]
        same_sess, same_room, diff_room = [], [], []
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                ri, rj = items[i][0], items[j][0]
                (same_sess if ri.session == rj.session else same_room if ri.room == rj.room else diff_room).append(C[i, j])
        fade = [float(20 * np.log10(np.abs(s.csi).mean(0).max() / max(np.abs(s.csi).mean(0).min(), 1e-6)))
                for _, s in items]
        res[link] = {"corr_same_session": _f(np.mean(same_sess), 4) if same_sess else None,
                     "corr_same_room_other_session": _f(np.mean(same_room), 4) if same_room else None,
                     "corr_other_room": _f(np.mean(diff_room), 4) if diff_room else None,
                     "fading_depth_db": {labels[i]: _f(v, 1) for i, v in enumerate(fade)}}
        fig, ax = plt.subplots(figsize=(8, 7))
        im = ax.imshow(C, vmin=min(0.5, C.min()), vmax=1, cmap="magma")
        ax.set_xticks(range(len(labels)), labels, rotation=90, fontsize=7)
        ax.set_yticks(range(len(labels)), labels, fontsize=7)
        fig.colorbar(im, ax=ax, label="korelacja profili amplitudy")
        ax.set_title(f"{link}: podobieństwo średnich profili CSI")
        res["figures"].append(_save(fig, out, f"03_fingerprint_corr_{link.replace('→', '_')}.png"))

    # profile + PDP dla pustego pokoju
    fig, axes = plt.subplots(1, 2, figsize=(13, 4))
    pdp = {}
    for r in recs:
        s = r.streams.get(PRIMARY)
        if r.activity != "pusty" or s is None:
            continue
        a = dsp.clean_amp(s)[0]
        axes[0].plot(s.sc, a.mean(0), label=r.name)
        tau, p = dsp.power_delay_profile(s.csi, s.sc)
        axes[1].plot(tau * 1e9, 10 * np.log10(p), label=r.name)
        pdp[r.name] = {"rms_delay_spread_ns": _f(dsp.rms_delay_spread(tau, p) * 1e9, 1)}
    axes[0].set_xlabel("podnośna")
    axes[0].set_ylabel("amplituda znorm.")
    axes[0].set_title("Profil częstotliwościowy kanału – pusty pokój (STA→rx2)")
    axes[1].set_xlim(-150, 600)
    axes[1].set_ylim(-30, 1)
    axes[1].set_xlabel("opóźnienie względem piku [ns]  (rozdzielczość ~50 ns)")
    axes[1].set_ylabel("dB")
    axes[1].set_title("Profil mocy w funkcji opóźnienia (IFFT CSI)")
    for ax in axes:
        ax.legend(fontsize=8)
    res["figures"].append(_save(fig, out, "04_empty_profiles_pdp.png"))
    res["pdp"] = pdp
    return res


# ====================================================================== 3. ruch
def analyze_motion(recs, info, base, out):
    rows, series = [], {}
    for r in recs:
        for link in LINKS:
            s = r.streams.get(link)
            if s is None or s.n < 20:
                continue
            a, _ = dsp.clean_amp(s)
            c, mi = dsp.motion_index(s.t, a)
            ph = dsp.sanitize_phase(s.csi, s.sc)
            cp, pm = dsp.phase_motion(s.t, ph)
            rssi = s.meta["rssi"].astype(float)
            cr, rs = dsp.motion_index(s.t, (rssi - rssi.min() + 1)[:, None])   # CV RSSI w oknie
            series[(r.name, link)] = (c, mi)
            b = base.get((r.session, link))
            t0, t1 = eval_range(r, s, base)
            m = (c >= t0) & (c <= t1)
            if m.sum() == 0:
                continue
            row = {"rec": r.name, "session": r.session, "room": r.room, "activity": r.activity, "link": link,
                   "rate": _f(_rate(s), 1),
                   "mi_median": _f(np.median(mi[m]), 4), "mi_p90": _f(np.percentile(mi[m], 90), 4),
                   "phase_motion_median": _f(np.median(pm[(cp >= t0) & (cp <= t1)]), 4) if len(pm) else None,
                   "rssi_std": _f(np.std(rssi[(s.t >= t0) & (s.t <= t1)]), 3)}
            if b:
                row["motion_ratio"] = _f(np.median(mi[m]) / b["mi_med"], 3)
                row["motion_ratio_p90"] = _f(np.percentile(mi[m], 90) / b["mi_med"], 3)
            rows.append(row)

    figs = []
    rooms = sorted({r.room for r in recs})
    fig, axes = plt.subplots(len(rooms), 1, figsize=(12, 3.6 * len(rooms)), squeeze=False)
    for ax, room in zip(axes[:, 0], rooms):
        for r in recs:
            if r.room != room or (r.name, PRIMARY) not in series:
                continue
            c, mi = series[(r.name, PRIMARY)]
            b = base.get((r.session, PRIMARY))
            ls = "--" if r.activity == "pusty" else "-"
            ax.plot(c, mi / (b["mi_med"] if b else 1), ls, color=COLORS[r.activity], label=r.name, lw=1.4)
        ax.axhline(1, color="k", lw=0.8)
        ax.set_yscale("log")
        ax.set_ylabel("wskaźnik ruchu / pusty")
        ax.set_title(f"Pomieszczenie {room}: wskaźnik ruchu w czasie ({PRIMARY}, okno 1 s)")
        ax.legend(fontsize=7, ncol=4)
    axes[-1, 0].set_xlabel("czas [s]")
    figs.append(_save(fig, out, "05_motion_timeseries.png"))

    fig, axes = plt.subplots(1, len(LINKS), figsize=(15, 4.2))
    for ax, link in zip(axes, LINKS):
        sel = [q for q in rows if q["link"] == link and q.get("motion_ratio")]
        sel.sort(key=lambda q: (q["room"], ACT_ORDER.index(q["activity"])))
        ax.bar(range(len(sel)), [q["motion_ratio"] for q in sel], color=[COLORS[q["activity"]] for q in sel])
        ax.set_xticks(range(len(sel)), [q["rec"] for q in sel], rotation=70, ha="right", fontsize=7)
        ax.axhline(1, color="k", lw=0.8)
        ax.set_yscale("log")
        ax.set_title(f"{link}: mediana ruchu / pusty pokój")
    figs.append(_save(fig, out, "06_motion_ratio_bars.png"))
    return {"rows": rows, "figures": figs}, series


# ====================================================================== 4. obecność statyczna / postawa
def analyze_static(recs, base, out):
    rows, figs = [], []
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2))
    for r in recs:
        for link in ["STA→rx2", "TX2→rx1"]:
            s = r.streams.get(link)
            b = base.get((r.session, link))
            if s is None or b is None or s.n < 20:
                continue
            a, _ = dsp.clean_amp(s)
            t0, t1 = eval_range(r, s, base)
            m = (s.t >= t0) & (s.t <= t1)
            c, dev = dsp.static_deviation(s.t[m], a[m], b["profile"])
            if not len(dev):
                continue
            rows.append({"rec": r.name, "room": r.room, "activity": r.activity, "link": link,
                         "dev_median": _f(np.median(dev), 5),
                         "dev_ratio": _f(np.median(dev) / max(b["dev_p95"], 1e-6), 2),
                         "profile_delta_db": _f(20 * np.log10(np.abs(a[m].mean(0) / b["profile"])).std(), 3)})
            if link == PRIMARY:
                ax = axes[0] if r.room == "A" else axes[1]
                ax.plot(s.sc, 20 * np.log10(a[m].mean(0) / b["profile"]), color=COLORS[r.activity],
                        label=r.name, lw=1.2, ls="--" if r.activity == "pusty" else "-")
    for ax, room in zip(axes, ["A", "B"]):
        ax.set_title(f"Pom. {room}: zmiana profilu CSI względem pustego pokoju ({PRIMARY})")
        ax.set_xlabel("podnośna")
        ax.set_ylabel("dB")
        ax.axhline(0, color="k", lw=0.8)
        ax.legend(fontsize=7, ncol=2)
    figs.append(_save(fig, out, "07_static_profile_change.png"))

    # stoi vs siedzi – odległość między profilami
    posture = []
    for room in sorted({r.room for r in recs}):
        sts = {(r.session, r.activity): dsp.clean_amp(r.streams[PRIMARY])[0].mean(0)
               for r in recs if r.room == room and PRIMARY in r.streams}
        for (s1, a1), p1 in sts.items():
            for (s2, a2), p2 in sts.items():
                if s1 == s2 and ACT_ORDER.index(a1) < ACT_ORDER.index(a2) and {a1, a2} <= {"pusty", "stoi", "siedzi", "tetno"}:
                    posture.append({"room": room, "session": s1, "a": a1, "b": a2,
                                    "dissimilarity": _f(1 - np.corrcoef(p1, p2)[0, 1], 5)})
    return {"rows": rows, "posture_pairs": posture, "figures": figs}


# ====================================================================== 5. oddech i tętno
def vital_signs(s, trim=0.5):
    if s is None or _rate(s) < MIN_RATE_SPECTRAL or s.n < 100:
        return None
    a, _ = dsp.clean_amp(s)
    m = (s.t > s.t[0] + trim) & (s.t < s.t[-1] - trim)
    t, a = s.t[m], a[m]
    a = dsp.detrend_cols(t, a)
    T = t[-1] - t[0]
    f_all = np.linspace(0.08, 5.0, 1200)
    f_sc = np.linspace(0.08, 5.0, 250)          # zgrubna siatka do wyboru podnośnych
    score = []
    for j in range(a.shape[1]):
        p = dsp.lomb(t, a[:, j], f_sc)
        score.append(p[(f_sc >= 0.1) & (f_sc <= 0.7)].max() / max(np.median(p), 1e-12))
    sel = np.argsort(score)[-max(5, int(0.4 * a.shape[1])):]
    pcs, _, var = dsp.pca(a[:, sel], 3)
    best = None
    for k in range(pcs.shape[1]):
        p = dsp.lomb(t, pcs[:, k], f_all)
        fb, qb = dsp.peak_interp(f_all, p, 0.1, 0.7)
        if best is None or qb > best[1]:
            best = (fb, qb, k, p)
    fb, qb, kb, pb = best

    # autokorelacja na równej siatce – druga, niezależna miara okresu oddechu
    tn, x, _ = dsp.resample(t, pcs[:, kb], 20.0)
    x = dsp.butter_filter(x - x.mean(), 20.0, lo=0.08, hi=0.8, order=2)
    ac = np.correlate(x, x, "full")[len(x) - 1:]
    ac /= max(ac[0], 1e-12)
    lo_l, hi_l = int(1.3 * 20), min(len(ac) - 1, int(0.75 * len(x)))
    fb_ac = np.nan
    if hi_l > lo_l:
        pk, _ = signal.find_peaks(ac[lo_l:hi_l])
        if len(pk):
            fb_ac = 20.0 / (pk[np.argmax(ac[lo_l:hi_l][pk])] + lo_l)

    # tętno: pasmo 0.8–2.2 Hz po odfiltrowaniu oddechu, z wykluczeniem harmonicznych oddechu
    tn, xa, _ = dsp.resample(t, a, 20.0)
    xh = dsp.butter_filter(xa, 20.0, lo=0.8, hi=2.5, order=3)
    f_h = np.linspace(0.7, 2.6, 800)
    sc_h = []
    for j in range(xh.shape[1]):
        f, p = signal.periodogram(xh[:, j], 20.0, nfft=4096)
        mm = (f >= 0.8) & (f <= 2.2)
        sc_h.append(p[mm].max() / max(np.median(p[mm]), 1e-12))
    selh = np.argsort(sc_h)[-max(5, int(0.4 * xh.shape[1])):]
    pch, _, _ = dsp.pca(xh[:, selh], 2)
    f, p = signal.periodogram(pch[:, 0], 20.0, nfft=4096)
    p = np.interp(f_h, f, p)
    excl = np.zeros_like(f_h, bool)
    if np.isfinite(fb):
        for h in (2, 3, 4):
            excl |= np.abs(f_h - h * fb) < 0.06
    p_ex = np.where(excl, 0, p)
    fh, qh = dsp.peak_interp(f_h, p_ex, 0.8, 2.2)
    return {"breath_hz": fb, "breath_bpm": fb * 60, "breath_quality": qb, "breath_pc": kb,
            "breath_bpm_autocorr": fb_ac * 60 if np.isfinite(fb_ac) else np.nan,
            "heart_bpm": fh * 60, "heart_quality": qh, "duration": T,
            "resolution_bpm": 60 / T, "f": f_all, "p": pb, "f_h": f_h, "p_h": p_ex,
            "pc": pcs[:, kb], "t": t}


def analyze_vitals(recs, motion_rows, out):
    rows, vs = [], {}
    mot = {(q["rec"], q["link"]): q.get("motion_ratio") for q in motion_rows}
    empty_q = {}
    for r in recs:
        for link in LINKS:
            v = vital_signs(r.streams.get(link))
            if v is None:
                continue
            vs[(r.name, link)] = v
            if r.activity == "pusty":
                empty_q[(r.session, link)] = v["breath_quality"]
    for (name, link), v in vs.items():
        r = next(x for x in recs if x.name == name)
        mr = mot.get((name, link))
        eq = empty_q.get((r.session, link))
        rows.append({"rec": name, "room": r.room, "activity": r.activity, "link": link,
                     "breath_bpm": _f(v["breath_bpm"], 1), "breath_bpm_autocorr": _f(v["breath_bpm_autocorr"], 1),
                     "breath_quality": _f(v["breath_quality"], 1),
                     "breath_quality_vs_empty": _f(v["breath_quality"] / eq, 2) if eq else None,
                     "heart_bpm": _f(v["heart_bpm"], 0), "heart_quality": _f(v["heart_quality"], 1),
                     "resolution_bpm": _f(v["resolution_bpm"], 1), "motion_ratio": mr,
                     "reliable": bool(r.activity in ("stoi", "siedzi", "tetno") and (mr is None or mr < 3))})

    static = [r for r in recs if r.activity in ("pusty", "stoi", "siedzi", "tetno") and (r.name, PRIMARY) in vs]
    fig, axes = plt.subplots(len(static), 3, figsize=(15, 2.2 * len(static)), squeeze=False)
    for i, r in enumerate(static):
        v = vs[(r.name, PRIMARY)]
        axes[i, 0].plot(v["t"], v["pc"], color=COLORS[r.activity])
        axes[i, 0].set_ylabel(r.name, fontsize=8)
        axes[i, 1].plot(v["f"] * 60, v["p"], color=COLORS[r.activity])
        axes[i, 1].axvline(v["breath_bpm"], color="r", ls=":")
        axes[i, 1].set_xlim(4, 60)
        axes[i, 1].text(0.98, 0.85, f"{v['breath_bpm']:.1f}/min  Q={v['breath_quality']:.0f}",
                        transform=axes[i, 1].transAxes, ha="right", fontsize=8)
        axes[i, 2].plot(v["f_h"] * 60, v["p_h"], color=COLORS[r.activity])
        axes[i, 2].axvline(v["heart_bpm"], color="r", ls=":")
        axes[i, 2].text(0.98, 0.85, f"{v['heart_bpm']:.0f}/min  Q={v['heart_quality']:.0f}",
                        transform=axes[i, 2].transAxes, ha="right", fontsize=8)
    axes[0, 0].set_title("składowa PCA z najsilniejszym oddechem")
    axes[0, 1].set_title("widmo Lomba-Scargle'a – oddech [/min]")
    axes[0, 2].set_title("widmo 0.8–2.2 Hz – tętno [/min] (bez harmonicznych oddechu)")
    axes[-1, 0].set_xlabel("czas [s]")
    axes[-1, 1].set_xlabel("oddechy / min")
    axes[-1, 2].set_xlabel("uderzenia / min")
    fig_name = _save(fig, out, "08_vital_signs.png")
    return {"rows": rows, "figures": [fig_name]}


# ====================================================================== 6. Doppler / chodzenie
def doppler(s, fs=40.0, nperseg=32, noverlap=28):
    if s is None or _rate(s) < 30 or s.n < 200:
        return None
    a, _ = dsp.clean_amp(s)
    tn, x, gap = dsp.resample(s.t, a, fs, max_gap=0.2)
    x = dsp.butter_filter(x, fs, lo=0.5, order=3)
    pcs, vec, var = dsp.pca(x, 4)
    lam = np.linalg.svd(x - x.mean(0), compute_uv=False) ** 2 / len(x)
    S = None
    for k in range(3):
        f, tt, Sk = signal.spectrogram(pcs[:, k], fs, nperseg=nperseg, noverlap=noverlap, mode="psd")
        S = Sk if S is None else S + Sk
    band = (f >= 1.0) & (f <= fs / 2)
    E = S[band].sum(axis=0)
    cum = np.cumsum(S[band], axis=0) / np.maximum(S[band].sum(axis=0), 1e-18)
    f85 = f[band][np.argmax(cum >= 0.85, axis=0)]
    fmean = (S[band] * f[band][:, None]).sum(0) / np.maximum(S[band].sum(0), 1e-18)
    return {"f": f, "t": tt + tn[0], "S": S, "E": E, "f85": f85, "fmean": fmean, "eig": lam,
            "var": var, "frame_rate": fs / (nperseg - noverlap)}


def analyze_doppler(recs, out):
    D = {r.name: doppler(r.streams.get(PRIMARY)) for r in recs}
    empty = {r.session: D[r.name] for r in recs if r.activity == "pusty" and D[r.name] is not None}
    rows = []
    for r in recs:
        d = D[r.name]
        e = empty.get(r.session)
        if d is None or e is None:
            continue
        thr = 4 * np.median(e["E"])
        act = d["E"] > thr
        if r.activity == "pusty":
            act = act & (d["t"] >= d["t"][0] + (d["t"][-1] - d["t"][0]) / 2)
        cad = np.nan
        if act.mean() > 0.2:
            env = np.log(d["E"] + 1e-18)
            fr = np.linspace(0.6, 3.0, 500)
            p = dsp.lomb(d["t"], dsp.detrend_cols(d["t"], env[:, None])[:, 0], fr)
            cad, cq = dsp.peak_interp(fr, p, 0.6, 3.0)
        n_sig = int((d["eig"] > 1.5 * e["eig"].max()).sum())
        rows.append({
            "rec": r.name, "room": r.room, "activity": r.activity,
            "active_fraction": _f(act.mean(), 2),
            "energy_ratio": _f(np.median(d["E"]) / np.median(e["E"]), 2),
            "f85_hz_active": _f(np.median(d["f85"][act]), 2) if act.any() else None,
            "fmean_hz_active": _f(np.median(d["fmean"][act]), 2) if act.any() else None,
            "path_speed_mps": _f(np.median(d["f85"][act]) * LAMBDA, 2) if act.any() else None,
            "path_speed_p90_mps": _f(np.percentile(d["f85"][act], 90) * LAMBDA, 2) if act.any() else None,
            "cadence_steps_per_min": _f(cad * 60, 0) if np.isfinite(cad) else None,
            "signal_subspace_dim": n_sig, "pc1_share": _f(d["var"][0], 3),
        })

    figs = []
    rooms = sorted({r.room for r in recs})
    for room in rooms:
        rr = [r for r in recs if r.room == room and D[r.name] is not None]
        fig, axes = plt.subplots(len(rr), 1, figsize=(11, 1.9 * len(rr)), squeeze=False, sharex=True)
        for ax, r in zip(axes[:, 0], rr):
            d = D[r.name]
            ax.pcolormesh(d["t"], d["f"], 10 * np.log10(d["S"] + 1e-18), shading="auto", cmap="inferno",
                          vmin=np.percentile(10 * np.log10(empty[r.session]["S"] + 1e-18), 50) if r.session in empty else None)
            ax.set_ylim(0, 20)
            ax.set_ylabel(f"{r.name}\nHz", fontsize=7)
            sec = ax.secondary_yaxis("right", functions=(lambda f: f * LAMBDA, lambda v: v / LAMBDA))
            sec.set_ylabel("m/s ścieżki", fontsize=7)
        axes[0, 0].set_title(f"Pom. {room}: spektrogram (PCA 1–3, górnoprzepustowy 0.5 Hz) – {PRIMARY}")
        axes[-1, 0].set_xlabel("czas [s]")
        figs.append(_save(fig, out, f"09_doppler_room{room}.png"))
    return {"rows": rows, "figures": figs}, D


# ====================================================================== 7. liczba osób
def analyze_people(recs, motion_rows, doppler_rows):
    mot = {q["rec"]: q for q in motion_rows if q["link"] == PRIMARY}
    dop = {q["rec"]: q for q in doppler_rows}
    rows = []
    for room in sorted({r.room for r in recs}):
        walk = next((mot[r.name]["motion_ratio"] for r in recs
                     if r.room == room and r.activity == "chodzi" and r.name in mot), None)
        for r in recs:
            if r.room != room or r.name not in mot:
                continue
            m, d = mot[r.name], dop.get(r.name, {})
            mr = m.get("motion_ratio")
            # liczba przemieszczających się osób ~ energia ruchu względem 1 chodzącej osoby (log-skala)
            n_est = None
            if walk and mr and mr > 1 and walk > 1:
                n_est = _f(np.log(mr) / np.log(walk), 2)
            rows.append({"rec": r.name, "room": room, "activity": r.activity,
                         "true_people": N_PEOPLE.get(r.activity), "true_moving": N_MOVING.get(r.activity),
                         "motion_ratio": mr, "active_fraction": d.get("active_fraction"),
                         "f85_hz_active": d.get("f85_hz_active"),
                         "signal_subspace_dim": d.get("signal_subspace_dim"),
                         "moving_equiv_vs_1walker": n_est})
    # korelacja rang (Spearman) między liczbą poruszających się osób a cechami
    from scipy.stats import spearmanr
    corr = {}
    for feat in ["motion_ratio", "active_fraction", "f85_hz_active", "signal_subspace_dim"]:
        x = [(q["true_moving"], q[feat]) for q in rows if q[feat] is not None]
        if len(x) > 3:
            rho, p = spearmanr([a for a, _ in x], [b for _, b in x])
            corr[feat] = {"spearman_rho": _f(rho, 3), "p": _f(p, 4)}
    return {"rows": rows, "spearman_vs_true_moving": corr}


# ====================================================================== 8. zdarzenia / segmentacja
def static_change_curve(t, a, half=1.25, guard=0.2, step=0.1):
    """d(t) = 1 - corr(profil przed t, profil po t). Pik = nagła trwała zmiana kanału (np. drzwi)."""
    cs, vals = [], []
    c = t[0] + half + guard
    while c <= t[-1] - half - guard:
        i0, i1, i2, i3 = np.searchsorted(t, [c - half - guard, c - guard, c + guard, c + half + guard])
        if i1 - i0 >= 5 and i3 - i2 >= 5:
            vals.append(1 - np.corrcoef(a[i0:i1].mean(0), a[i2:i3].mean(0))[0, 1])
            cs.append(c)
        c += step
    return np.array(cs), np.array(vals)


def segments_from(c, x, on, off, min_len=0.5, merge_gap=0.5):
    segs, active, start = [], False, None
    for ci, xi in zip(c, x):
        if not active and xi > on:
            active, start = True, ci
        elif active and xi < off:
            segs.append([start, ci])
            active = False
    if active:
        segs.append([start, c[-1]])
    merged = []
    for s in segs:
        if merged and s[0] - merged[-1][1] < merge_gap:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    return [s for s in merged if s[1] - s[0] >= min_len]


def analyze_events(recs, base, series, out):
    rows, figs = [], []
    dyn = [r for r in recs if PRIMARY in r.streams and (r.session, PRIMARY) in base]
    fig, axes = plt.subplots(len(dyn), 1, figsize=(12, 1.7 * len(dyn)), squeeze=False, sharex=True)
    for ax, r in zip(axes[:, 0], dyn):
        s = r.streams[PRIMARY]
        b = base[(r.session, PRIMARY)]
        c, mi = series[(r.name, PRIMARY)]
        a, _ = dsp.clean_amp(s)
        c_s, mi_s = dsp.motion_index(s.t, a, win=0.5, step=0.1)
        mi_s = np.convolve(mi_s, np.ones(3) / 3, mode="same")
        on = max(b["mi_med"] * 2.0, b["mi_med"] + 6 * b["mi_sigma"])
        off = max(b["mi_med"] * 1.5, b["mi_med"] + 3 * b["mi_sigma"])
        segs = segments_from(c_s, mi_s, on, off)
        cc, dd = static_change_curve(s.t, a)
        thr = max(3 * b["sc_p99"], 1e-4) if np.isfinite(b["sc_p99"]) else np.inf
        pk, _ = signal.find_peaks(dd, height=thr, distance=10) if len(dd) else ([], None)
        ev = [_f(cc[i], 2) for i in pk]
        tot = r.duration
        rows.append({"rec": r.name, "activity": r.activity,
                     "motion_segments": [[_f(x0, 2), _f(x1, 2)] for x0, x1 in segs],
                     "n_motion_segments": len(segs),
                     "active_time_s": _f(sum(x1 - x0 for x0, x1 in segs), 2),
                     "active_share": _f(sum(x1 - x0 for x0, x1 in segs) / max(tot, 1e-6), 2),
                     "static_change_events_s": ev,
                     "max_static_change_vs_empty_p99": _f(dd.max() / b["sc_p99"], 1) if len(dd) else None})
        ax.plot(c_s, mi_s / b["mi_med"], color=COLORS[r.activity], lw=1)
        ax.axhline(on / b["mi_med"], color="r", ls=":", lw=0.8)
        for x0, x1 in segs:
            ax.axvspan(x0, x1, color=COLORS[r.activity], alpha=0.15)
        ax.set_yscale("log")
        ax.set_ylabel(r.name, fontsize=7)
        ax2 = ax.twinx()
        if len(dd):
            ax2.plot(cc, dd, color="k", lw=0.8, alpha=0.6)
            for i in pk:
                ax2.axvline(cc[i], color="k", ls="--", lw=1)
        ax2.set_yticks([])
    axes[0, 0].set_title("Segmenty ruchu (tło), wskaźnik ruchu/pusty (kolor) i zmiana profilu statycznego (czarna)")
    axes[-1, 0].set_xlabel("czas [s]")
    figs.append(_save(fig, out, "10_events_segments.png"))
    return {"rows": rows, "figures": figs}


# ====================================================================== 9. zgodność łączy
def analyze_crosslink(recs, series):
    rows = []
    grid = np.arange(0.5, 10.0, 0.25)
    for r in recs:
        ts = {}
        for link in LINKS:
            if (r.name, link) in series:
                c, mi = series[(r.name, link)]
                if len(c) > 10:
                    ts[link] = np.interp(grid, c, mi, left=np.nan, right=np.nan)
        for i, l1 in enumerate(LINKS):
            for l2 in LINKS[i + 1:]:
                if l1 in ts and l2 in ts:
                    x, y = ts[l1], ts[l2]
                    m = np.isfinite(x) & np.isfinite(y)
                    if m.sum() < 10:
                        continue
                    x, y = (x[m] - x[m].mean()) / (x[m].std() + 1e-12), (y[m] - y[m].mean()) / (y[m].std() + 1e-12)
                    lags = range(-4, 5)
                    cc = [np.mean(x[max(0, -k):len(x) - max(0, k)] * y[max(0, k):len(y) - max(0, -k)]) for k in lags]
                    k = int(np.argmax(cc))
                    rows.append({"rec": r.name, "activity": r.activity, "pair": f"{l1} ~ {l2}",
                                 "corr_lag0": _f(cc[4], 3), "corr_max": _f(cc[k], 3),
                                 "lag_s": _f(list(lags)[k] * 0.25, 2)})
    return {"rows": rows}


# ====================================================================== 10. klasyfikator regułowy
def window_features(recs, base, win=2.0, step=0.5):
    X = []
    for r in recs:
        s = r.streams.get(PRIMARY)
        b = base.get((r.session, PRIMARY))
        if s is None or b is None:
            continue
        a, _ = dsp.clean_amp(s)
        t0, t1 = eval_range(r, s, base)
        b2 = base.get((r.session, "TX2→rx1"))
        s2 = r.streams.get("TX2→rx1")
        a2 = dsp.clean_amp(s2)[0] if s2 is not None else None
        for c, sl in dsp.window_iter(s.t, win, step, t0, t1, min_pts=20):
            seg = a[sl]
            mi = float((seg.std(0) / seg.mean(0)).mean())
            dev = dsp.profile_dissimilarity(seg, b["profile"])
            f = {"rec": r.name, "room": r.room, "activity": r.activity, "y": COARSE[r.activity], "t": c,
                 "mr": mi / b["mi2_med"], "dr": dev / max(b["dev_p95"], 1e-6)}
            if a2 is not None and b2 is not None:
                i0, i1 = np.searchsorted(s2.t, [c - win / 2, c + win / 2])
                if i1 - i0 >= 6:
                    seg2 = a2[i0:i1]
                    f["dr2"] = dsp.profile_dissimilarity(seg2, b2["profile"]) / max(b2["dev_p95"], 1e-6)
            X.append(f)
    return X


def rule_predict(f, Tm, Tp, Td):
    if f["mr"] > Tm:
        return 2
    if f["mr"] > Tp or f["dr"] > Td:
        return 1
    return 0


def _confusion(X, params):
    C = np.zeros((3, 3), int)
    for f in X:
        C[f["y"], rule_predict(f, *params)] += 1
    return C


def _bal_acc(C):
    rec = [C[i, i] / C[i].sum() for i in range(3) if C[i].sum()]
    return float(np.mean(rec)) if rec else np.nan


def analyze_classifier(recs, base, out):
    X = window_features(recs, base)
    default = (2.5, 1.3, 2.0)
    grid = [(tm, tp, td) for tm in np.geomspace(1.3, 8, 25) for tp in np.geomspace(1.02, 3, 20)
            for td in np.geomspace(1, 30, 20) if tp < tm]
    res = {"n_windows": len(X), "default_params": {"T_move": default[0], "T_presence": default[1], "T_dev": default[2]}}
    C = _confusion(X, default)
    res["default"] = {"confusion": C.tolist(), "balanced_acc": _f(_bal_acc(C), 3),
                      "presence_acc": _f(_presence_acc(C), 3)}
    cross = {}
    for train, test in [("A", "B"), ("B", "A")]:
        Xtr = [f for f in X if f["room"] == train]
        Xte = [f for f in X if f["room"] == test]
        best = max(grid, key=lambda p: _bal_acc(_confusion(Xtr, p)))
        Ctr, Cte = _confusion(Xtr, best), _confusion(Xte, best)
        cross[f"{train}->{test}"] = {"params": [_f(v, 3) for v in best],
                                     "train_balanced_acc": _f(_bal_acc(Ctr), 3),
                                     "test_balanced_acc": _f(_bal_acc(Cte), 3),
                                     "test_presence_acc": _f(_presence_acc(Cte), 3),
                                     "test_confusion": Cte.tolist()}
    res["cross_room"] = cross
    # predykcja per nagranie (większość okien, parametry domyślne)
    per = []
    for name in dict.fromkeys(f["rec"] for f in X):
        ws = [f for f in X if f["rec"] == name]
        pred = Counter(rule_predict(f, *default) for f in ws).most_common(1)[0][0]
        per.append({"rec": name, "activity": ws[0]["activity"], "true": COARSE_NAMES[ws[0]["y"]],
                    "pred": COARSE_NAMES[pred], "windows": len(ws),
                    "mr_median": _f(np.median([f["mr"] for f in ws]), 2),
                    "dr_median": _f(np.median([f["dr"] for f in ws]), 2)})
    res["per_recording"] = per

    fig, ax = plt.subplots(figsize=(8, 6))
    for f in X:
        ax.scatter(f["mr"], max(f["dr"], 1e-2), s=10, color=COLORS[f["activity"]],
                   marker="o" if f["room"] == "A" else "^", alpha=0.6)
    for a in ACT_ORDER:
        ax.scatter([], [], color=COLORS[a], label=a)
    ax.axvline(default[0], color="k", ls="--", lw=0.8)
    ax.axvline(default[1], color="k", ls=":", lw=0.8)
    ax.axhline(default[2], color="k", ls=":", lw=0.8)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("wskaźnik ruchu / pusty (okno 2 s)")
    ax.set_ylabel("zmiana profilu statycznego / p95 pustego")
    ax.set_title("Okna 2 s w przestrzeni cech reguł (○ pom. A, △ pom. B)")
    ax.legend(fontsize=8)
    res["figures"] = [_save(fig, out, "11_rule_feature_space.png")]
    return res


def _presence_acc(C):
    tot = C.sum()
    ok = C[0, 0] + C[1:, 1:].sum()
    return ok / tot if tot else np.nan
