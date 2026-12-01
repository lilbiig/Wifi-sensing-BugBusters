#!/usr/bin/env python3
"""Flagi opisowe dla każdego nagrania (pary plików rx1/rx2) – czysto algorytmicznie.

    .venv/bin/python flags.py                       # wszystkie sesje z ../esp_workshop/data
    .venv/bin/python flags.py --data <katalog>      # inne dane o tym samym układzie

Wynik: output/flags/flags.csv, flags.json, flags.md (+ porównanie z etykietami folderów).

Flagi:
  nikogo_nie_ma, ktos_jest, wiecej_niz_jedna_osoba, ktos_idzie, idzie_wiecej_niz_jedna,
  weszla_jedna_osoba, weszlo_wiecej_niz_jedna, oddech, puls (wysoki/standardowy/niski/brak/...),
  anomalie (lista).

Każda flaga ma pewność (wysoka/średnia/niska) i dowody liczbowe. Punktem odniesienia jest zawsze
pusty pokój: nagranie `pusty` z tej samej sesji (pierwsza połowa), a gdy go brak – najbardziej
podobny pusty pokój z innej sesji (wtedy pewność jest obniżana i zgłaszana anomalia).

Progi są stałymi poniżej. Zostały dobrane na 18 nagraniach z 2 pomieszczeń (patrz README) –
to mała próba, więc przy nowych danych warto je zweryfikować.
"""
import argparse
import csv
import json
import os
import sys

import numpy as np
from scipy import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyses as A  # noqa: E402
import dsp  # noqa: E402
from csi_io import DATA_DIR, LAMBDA, NOMINAL_RATE, load_all  # noqa: E402

PRIMARY = A.PRIMARY

# ----------------------------------------------------------------- progi
T_PRESENCE_DEV = 6.0      # zmiana profilu statycznego / p95 pustego pokoju  -> ktoś jest
T_PRESENCE_ENERGY = 1.6   # energia Dopplera / pusty                         -> ktoś jest (ruch)
T_PRESENCE_ACTIVE = 0.15  # udział aktywnych ramek Dopplera                   -> ktoś jest (ruch)
T_ACTIVE_E = 4.0          # ramka aktywna, gdy energia > 4 × mediana pustego pokoju
T_MOVING_ACTIVE = 0.30    # udział aktywnych ramek                            -> ktoś idzie
T_MULTI_DIM = 4           # wymiar podprzestrzeni sygnału                      -> > 1 źródło ruchu
T_MULTI_ENERGY = 5.2      # mediana energii Dopplera / pusty                  -> > 1 osoba w ruchu
ENTRY_QUIET_S = 1.5       # cisza przed wejściem (po odcięciu brzegów)
ENTRY_ACTIVE_S = 3.0      # ruch po wejściu
BIN_S = 0.5               # rozdzielczość osi czasu
EDGE_S = 0.6              # odcięcie brzegów (stany przejściowe filtrów)
BREATH_LOW, BREATH_HIGH = 10.0, 22.0    # oddechy/min
HEART_LOW, HEART_HIGH = 55.0, 100.0     # uderzenia/min
T_VITAL_Q = 1.3           # jakość piku względem pustego pokoju, poniżej -> niewykryty

EXPECTED = {   # czego spodziewamy się po etykiecie folderu (do oceny)
    "pusty":   dict(nikogo_nie_ma=1, ktos_jest=0, wiecej_niz_jedna_osoba=0, ktos_idzie=0, idzie_wiecej_niz_jedna=0, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=0, oddech="brak", puls="brak"),
    "stoi":    dict(nikogo_nie_ma=0, ktos_jest=1, wiecej_niz_jedna_osoba=0, ktos_idzie=0, idzie_wiecej_niz_jedna=0, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=0, oddech="standardowy", puls="standardowy"),
    "siedzi":  dict(nikogo_nie_ma=0, ktos_jest=1, wiecej_niz_jedna_osoba=0, ktos_idzie=0, idzie_wiecej_niz_jedna=0, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=0, oddech="standardowy", puls="standardowy"),
    "tetno":   dict(nikogo_nie_ma=0, ktos_jest=1, wiecej_niz_jedna_osoba=0, ktos_idzie=0, idzie_wiecej_niz_jedna=0, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=0, oddech="wysoki", puls="wysoki"),
    "chodzi":  dict(nikogo_nie_ma=0, ktos_jest=1, wiecej_niz_jedna_osoba=0, ktos_idzie=1, idzie_wiecej_niz_jedna=0, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=0),
    "dwie":    dict(nikogo_nie_ma=0, ktos_jest=1, wiecej_niz_jedna_osoba=1, ktos_idzie=1, idzie_wiecej_niz_jedna=1, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=0),
    "trzy":    dict(nikogo_nie_ma=0, ktos_jest=1, wiecej_niz_jedna_osoba=1, ktos_idzie=1, idzie_wiecej_niz_jedna=0, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=0),
    "wchodzi": dict(nikogo_nie_ma=0, ktos_jest=1, wiecej_niz_jedna_osoba=1, ktos_idzie=1, idzie_wiecej_niz_jedna=1, weszla_jedna_osoba=0, weszlo_wiecej_niz_jedna=1),
}
BOOL_FLAGS = ["nikogo_nie_ma", "ktos_jest", "wiecej_niz_jedna_osoba", "ktos_idzie", "idzie_wiecej_niz_jedna",
              "weszla_jedna_osoba", "weszlo_wiecej_niz_jedna"]


def _r(x, nd=2):
    return None if x is None or not np.isfinite(x) else round(float(x), nd)


# ================================================================= odniesienie
def pick_reference(rec, recs, base):
    """Pusty pokój tej samej sesji, inaczej najbardziej podobny profil z innej sesji."""
    if (rec.session, PRIMARY) in base:
        return rec.session, "ta sama sesja"
    s = rec.streams.get(PRIMARY)
    if s is None:
        return None, None
    prof = dsp.clean_amp(s)[0].mean(0)
    best, bc = None, -2
    for (sess, link), b in base.items():
        if link == PRIMARY:
            c = np.corrcoef(prof, b["profile"])[0, 1]
            if c > bc:
                best, bc = sess, c
    return best, f"inna sesja (korelacja profilu {bc:.2f})"


def hp_matrix(s, fs=40.0):
    a, _ = dsp.clean_amp(s)
    tn, x, _ = dsp.resample(s.t, a, fs, max_gap=0.2)
    return tn, dsp.butter_filter(x, fs, lo=0.5, order=3)


def subspace_dim(x, eig_ref):
    if len(x) < 20:
        return 0
    lam = np.linalg.svd(x - x.mean(0), compute_uv=False) ** 2 / len(x)
    return int((lam > 1.5 * eig_ref).sum())


def empty_reference(rec_empty):
    """Statystyki Dopplera pustego pokoju z PIERWSZEJ połowy nagrania."""
    s = rec_empty.streams[PRIMARY]
    d = A.doppler(s)
    tn, x = hp_matrix(s)
    half = s.t[0] + s.duration / 2
    m = (d["t"] < half) & (d["t"] > d["t"][0] + EDGE_S)
    xm = (tn < half) & (tn > tn[0] + EDGE_S)
    lam = np.linalg.svd(x[xm] - x[xm].mean(0), compute_uv=False) ** 2 / xm.sum()
    return {"E_med": float(np.median(d["E"][m])), "eig_max": float(lam.max()), "half": half,
            "rssi": float(s.meta["rssi"][s.t < half].mean())}


# ================================================================= cechy nagrania
def runs(mask):
    """Lista (start, koniec, wartość) ciągłych odcinków maski binarnej."""
    out, i = [], 0
    while i < len(mask):
        j = i
        while j + 1 < len(mask) and mask[j + 1] == mask[i]:
            j += 1
        out.append((i, j + 1, bool(mask[i])))
        i = j + 1
    return out


def detect_entry(timeline, t_bins, d_t, d_E, e_med, door_events):
    """Wejście = co najmniej ENTRY_QUIET_S ciszy, potem (opcjonalnie epizody '+') ruch trwający co najmniej
    ENTRY_ACTIVE_S (dziury jednoramkowe domykane). Liczba wchodzących: >1, gdy energia ruchu po wejściu
    przekracza poziom jednej osoby (T_MULTI_ENERGY) albo po wejściu są >= 2 skokowe zmiany kanału (drzwi)."""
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
        while i < n and not quiet[i] and not act[i]:      # epizody przejściowe '+'
            i += 1
        a0 = i
        while i < n and act[i]:
            i += 1
        if (q1 - q0) * BIN_S >= ENTRY_QUIET_S and (i - a0) * BIN_S >= ENTRY_ACTIVE_S:
            t0, t1 = t_bins[q1], t_bins[i - 1] + BIN_S
            m = (d_t >= t0) & (d_t <= t1)
            er = float(np.median(d_E[m]) / e_med)
            doors = [x for x in door_events if t0 <= x <= t1 + 0.5]
            entries.append({"t_start": _r(t0), "t_end": _r(t1), "energy_after": _r(er),
                            "door_events": doors, "multi": bool(er >= T_MULTI_ENERGY or len(doors) >= 2)})
    return entries


def vitals_consensus(rec, base, ref_sess, recs):
    """Oddech i tętno: łącze z najlepszym pikiem względem pustego pokoju (ta sama miara w pustym = szum)."""
    empty = next((r for r in recs if r.session == ref_sess and r.activity == "pusty"), None)
    best_b, best_h, per = None, None, []
    for link in A.LINKS:
        v = A.vital_signs(rec.streams.get(link))
        ve = A.vital_signs(empty.streams.get(link)) if empty is not None else None
        if v is None or ve is None:
            continue
        qb = v["breath_quality"] / max(ve["breath_quality"], 1e-6)
        qh = v["heart_quality"] / max(ve["heart_quality"], 1e-6)
        # zgodność dwóch niezależnych miar oddechu (widmo vs autokorelacja)
        agree = np.isfinite(v["breath_bpm_autocorr"]) and abs(v["breath_bpm"] - v["breath_bpm_autocorr"]) <= 3.5
        per.append({"link": link, "breath_bpm": _r(v["breath_bpm"], 1), "breath_autocorr": _r(v["breath_bpm_autocorr"], 1),
                    "breath_q_vs_empty": _r(qb), "heart_bpm": _r(v["heart_bpm"], 0), "heart_q_vs_empty": _r(qh),
                    "agree": bool(agree)})
        score = qb * (1.5 if agree else 1.0)
        if best_b is None or score > best_b[0]:
            best_b = (score, v["breath_bpm"], qb, agree, link)
        if best_h is None or qh > best_h[0]:
            best_h = (qh, v["heart_bpm"], link)
    return best_b, best_h, per


def recording_features(rec, recs, base, eref):
    s = rec.streams.get(PRIMARY)
    ref_sess, ref_kind = pick_reference(rec, recs, base)
    f = {"rec": rec.name, "session": rec.session, "room": rec.room, "activity": rec.activity,
         "reference": ref_sess, "reference_kind": ref_kind}
    if s is None or ref_sess is None:
        f["error"] = "brak łącza STA→rx2 lub pustego pokoju do odniesienia"
        return f
    b = base[(ref_sess, PRIMARY)]
    er = eref[ref_sess]
    is_cal = rec.activity == "pusty" and ref_sess == rec.session
    t_lo = (b["half"] if is_cal else s.t[0]) + EDGE_S * (0 if is_cal else 1)
    t_hi = s.t[-1] - EDGE_S

    # --- obecność statyczna (oba łącza z rx1/rx2, jeśli są)
    a, _ = dsp.clean_amp(s)
    m = (s.t >= t_lo) & (s.t <= t_hi)
    _, dev = dsp.static_deviation(s.t[m], a[m], b["profile"])
    f["dev_ratio"] = _r(np.median(dev) / max(b["dev_p95"], 1e-6))
    b2 = base.get((ref_sess, "TX2→rx1"))
    s2 = rec.streams.get("TX2→rx1")
    if b2 is not None and s2 is not None and s2.n > 20:
        a2, _ = dsp.clean_amp(s2)
        m2 = (s2.t >= t_lo) & (s2.t <= t_hi)
        _, dev2 = dsp.static_deviation(s2.t[m2], a2[m2], b2["profile"])
        f["dev_ratio_tx2"] = _r(np.median(dev2) / max(b2["dev_p95"], 1e-6)) if len(dev2) else None

    # --- Doppler: aktywność w czasie
    d = A.doppler(s)
    dm = (d["t"] >= t_lo) & (d["t"] <= t_hi)
    act = d["E"] > T_ACTIVE_E * er["E_med"]
    f["active_fraction"] = _r(act[dm].mean())
    f["energy_ratio"] = _r(np.median(d["E"][dm]) / er["E_med"])
    f["f85_hz"] = _r(np.median(d["f85"][dm & act]), 2) if (dm & act).sum() >= 3 else None
    f["path_speed_p90_mps"] = _r(np.percentile(d["f85"][dm & act], 90) * LAMBDA) if (dm & act).sum() >= 3 else None
    tn, x = hp_matrix(s)
    xm = (tn >= t_lo) & (tn <= t_hi)
    f["subspace_dim"] = subspace_dim(x[xm], er["eig_max"])
    t_bins = np.arange(t_lo, t_hi - BIN_S / 2, BIN_S)
    timeline = [float(act[(d["t"] >= tb) & (d["t"] < tb + BIN_S)].mean()) if ((d["t"] >= tb) & (d["t"] < tb + BIN_S)).any() else 0.0
                for tb in t_bins]
    f["timeline_t0"] = _r(t_lo)
    f["timeline"] = "".join("#" if v >= 0.5 else "+" if v >= T_PRESENCE_ACTIVE else "." for v in timeline)

    # --- zdarzenia statyczne (drzwi / zmiana ustawienia)
    cc, dd = A.static_change_curve(s.t[m], a[m])
    thr = 10 * b["sc_p99"]
    pk, _ = signal.find_peaks(dd, height=thr, distance=15) if len(dd) else ([], None)
    f["static_change_events_s"] = [_r(cc[i]) for i in pk]
    f["entries"] = detect_entry(timeline, t_bins, d["t"], d["E"], er["E_med"], f["static_change_events_s"])

    # --- ruch na pozostałych łączach (wariancja)
    for link in ["STA→rx1", "TX2→rx1"]:
        sl, bl = rec.streams.get(link), base.get((ref_sess, link))
        if sl is None or bl is None or sl.n < 30:
            continue
        al, _ = dsp.clean_amp(sl)
        c, mi = dsp.motion_index(sl.t, al)
        mm = (c >= t_lo) & (c <= t_hi)
        if mm.any():
            f[f"motion_ratio_{link}"] = _r(np.median(mi[mm]) / bl["mi_med"])

    # --- funkcje życiowe
    bb, bh, per = vitals_consensus(rec, base, ref_sess, recs)
    f["vitals_links"] = per
    if bb:
        f["breath_bpm"], f["breath_q"], f["breath_agree"], f["breath_link"] = _r(bb[1], 1), _r(bb[2]), bb[3], bb[4]
    if bh:
        f["heart_bpm"], f["heart_q"], f["heart_link"] = _r(bh[1], 0), _r(bh[0]), bh[2]

    # --- jakość
    f["rate"] = _r(s.n / max(s.duration, 1e-6), 1)
    f["max_gap_s"] = _r(np.diff(s.t).max())
    f["rssi_shift_db"] = _r(s.meta["rssi"][m].mean() - er["rssi"], 1)
    f["foreign_share"] = _r(sum(rec.foreign.values()) / max(sum(rec.raw_counts.values()), 1))
    stems = {os.path.basename(p).split("_")[0] for p in rec.files}
    f["file_labels"] = sorted(stems)
    return f


# ================================================================= decyzje
def flag(value, conf, why):
    return {"value": value, "confidence": conf, "evidence": why}


def decide(f):
    F = {}
    if "error" in f:
        return {"anomalie": [f["error"]]}
    lowref = f["reference_kind"] != "ta sama sesja"
    dev, af, er, dim = f["dev_ratio"] or 0, f["active_fraction"] or 0, f["energy_ratio"] or 0, f["subspace_dim"]

    # obecność
    votes = [dev > T_PRESENCE_DEV, af >= T_PRESENCE_ACTIVE, er >= T_PRESENCE_ENERGY]
    if f.get("dev_ratio_tx2") is not None:
        votes.append(f["dev_ratio_tx2"] > T_PRESENCE_DEV)
    present = votes[0] or votes[1] or votes[2]
    margin = max(dev / T_PRESENCE_DEV, af / T_PRESENCE_ACTIVE, er / T_PRESENCE_ENERGY)
    conf = "wysoka" if (margin > 2.5 or margin < 0.6) and not lowref else "średnia" if not lowref else "niska"
    why = f"zmiana profilu {dev}× (próg {T_PRESENCE_DEV}), aktywne ramki {af}, energia {er}×; głosy {sum(votes)}/{len(votes)}"
    F["ktos_jest"] = flag(int(present), conf, why)
    F["nikogo_nie_ma"] = flag(int(not present), conf, why)

    # ruch
    moving = present and af >= T_MOVING_ACTIVE
    speed = f.get("path_speed_p90_mps")
    F["ktos_idzie"] = flag(int(moving), "wysoka" if abs(af - T_MOVING_ACTIVE) > 0.25 else "średnia",
                           f"udział aktywnych ramek Dopplera {af} (próg {T_MOVING_ACTIVE}), prędkość ścieżki p90 {speed} m/s")
    multi = present and er >= T_MULTI_ENERGY
    mconf = "średnia" if abs(np.log(max(er, 1e-3) / T_MULTI_ENERGY)) > 0.3 else "niska"
    F["wiecej_niz_jedna_osoba"] = flag(int(multi), mconf,
                                       f"energia ruchu {er}× pustego (próg {T_MULTI_ENERGY}; 1 osoba w ruchu dawała 2–5×), "
                                       f"wymiar podprzestrzeni {dim}; osoby nieruchome obok idącej nie zawsze są widoczne")
    multi_mov = moving and multi
    F["idzie_wiecej_niz_jedna"] = flag(int(multi_mov), mconf if moving else "wysoka",
                                       f"ruch={int(moving)} i energia ruchu {er}× (próg {T_MULTI_ENERGY}); metoda nie "
                                       f"odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu")

    # wejścia
    ent = f["entries"]
    door = f["static_change_events_s"]
    ent_txt = "; ".join(f"cisza, potem trwały ruch od {e['t_start']} s (energia po {e['energy_after']}×, "
                        f"zmiany kanału {e['door_events']})" for e in ent) or "brak przejścia cisza→trwały ruch"
    ent_txt += f"; wszystkie skokowe zmiany kanału (drzwi?): {door} s"
    n_multi = any(e["multi"] for e in ent) or len(ent) >= 2
    F["weszlo_wiecej_niz_jedna"] = flag(int(n_multi), "średnia" if ent else "wysoka", ent_txt)
    F["weszla_jedna_osoba"] = flag(int(bool(ent) and not n_multi), "niska" if ent else "wysoka", ent_txt)

    # oddech / puls
    if not present:
        F["oddech"] = flag("brak", conf, "nikogo nie ma")
        F["puls"] = flag("brak", conf, "nikogo nie ma")
    elif moving:
        F["oddech"] = flag("nieoznaczalny (ruch)", "wysoka", "ruch zagłusza pasmo oddechowe")
        F["puls"] = flag("nieoznaczalny (ruch)", "wysoka", "ruch zagłusza pasmo tętna")
    else:
        bpm, q, agree = f.get("breath_bpm"), f.get("breath_q") or 0, f.get("breath_agree")
        if bpm is None or q < T_VITAL_Q:
            F["oddech"] = flag("brak (nie wykryto)", "niska", f"najlepszy pik oddechowy tylko {q}× poziomu pustego pokoju")
        else:
            cat = "niski" if bpm < BREATH_LOW else "wysoki" if bpm > BREATH_HIGH else "standardowy"
            F["oddech"] = flag(cat, "średnia" if (agree and q > 2) else "niska",
                               f"{bpm}/min z {f.get('breath_link')} (pik {q}× pustego, widmo/autokorelacja zgodne={agree}); "
                               f"rozdzielczość 10 s ≈ ±6/min")
        hb, hq = f.get("heart_bpm"), f.get("heart_q") or 0
        if hb is None or hq < T_VITAL_Q:
            F["puls"] = flag("brak (nie wykryto)", "niska", f"pik w paśmie tętna {hq}× pustego pokoju")
        else:
            cat = "niski" if hb < HEART_LOW else "wysoki" if hb > HEART_HIGH else "standardowy"
            F["puls"] = flag(cat, "niska", f"{hb}/min z {f.get('heart_link')} (pik {hq}× pustego); "
                                           f"tętno z CSI 2.4 GHz w 10 s jest na granicy wykrywalności")

    # anomalie
    an = []
    if lowref:
        an.append(f"brak pustego pokoju w tej sesji – odniesienie: {f['reference']} ({f['reference_kind']})")
    if f["rate"] < 0.8 * NOMINAL_RATE:
        an.append(f"utrata pakietów: {f['rate']}/s zamiast {NOMINAL_RATE:.0f}/s")
    if f["max_gap_s"] > 0.3:
        an.append(f"przerwa w odbiorze {f['max_gap_s']} s")
    if abs(f["rssi_shift_db"]) >= 3:
        an.append(f"RSSI zmienione o {f['rssi_shift_db']} dB względem pustego pokoju – zasłonięta linia widzenia "
                  f"albo ktoś/coś blisko anteny")
    if f["foreign_share"] > 0.3:
        an.append(f"{100 * f['foreign_share']:.0f}% pakietów od obcych nadawców na kanale 13 (zakłócenia)")
    if dev > 100 and not moving:
        an.append(f"bardzo duża trwała zmiana kanału ({dev}× poziomu pustego) bez ruchu – osoba tuż przy "
                  f"antenie lub przestawione urządzenie/meble")
    if not present and dev > 0.6 * T_PRESENCE_DEV:
        an.append(f"pusty pokój, ale profil kanału odbiega od odniesienia ({dev}×) – zmiana otoczenia")
    if speed and speed > 1.6 and not multi:
        an.append(f"bardzo szybki ruch (ścieżka p90 {speed} m/s) bez oznak kilku osób – intensywny ruch w miejscu "
                  f"(np. podskoki, ćwiczenia)")
    if present and not moving and 0.15 <= af < T_MOVING_ACTIVE:
        an.append(f"krótkie epizody ruchu ({af} czasu) u osoby nieruchomej")
    if len(door) >= 1 and not ent and not moving:
        an.append(f"skokowa zmiana kanału bez ruchu w {door} s (drzwi? przestawienie?)")
    mr_other = [v for k, v in f.items() if k.startswith("motion_ratio_") and v is not None]
    if mr_other and not moving and max(mr_other) > 2.0:
        an.append(f"rx1 widzi wyraźny ruch (×{max(mr_other)}), a rx2 nie – ruch poza strefą łącza głównego")
    if moving and mr_other and max(mr_other) < 1.1:
        an.append("rx2 widzi ruch, rx1 nie – ruch lokalny przy łączu STA→AP")
    act_label = f["activity"]
    if any(l != act_label for l in f["file_labels"]):
        an.append(f"metadane: nazwa pliku ({', '.join(f['file_labels'])}) ≠ nazwa folderu ({act_label})")
    F["anomalie"] = an
    return F


# ================================================================= ocena i zapis
def evaluate(results):
    rows, per_flag = [], {}
    for r in results:
        exp = EXPECTED.get(r["activity"], {})
        for k, v in exp.items():
            got = r["flags"].get(k, {}).get("value")
            if got is None:
                continue
            ok = (got == v) if k in BOOL_FLAGS else (str(got).startswith(v) if not str(got).startswith("nieoznaczalny") else None)
            if ok is None:
                continue
            per_flag.setdefault(k, []).append(ok)
            if not ok:
                rows.append({"rec": r["rec"], "flag": k, "expected": v, "got": got})
    summary = {k: {"ok": int(sum(v)), "n": len(v), "acc": round(sum(v) / len(v), 2)} for k, v in per_flag.items()}
    return summary, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=DATA_DIR)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "output", "flags"))
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    recs, info = load_all(args.data)
    base = A.compute_baselines(recs)
    eref = {r.session: empty_reference(r) for r in recs if r.activity == "pusty" and PRIMARY in r.streams}
    results = []
    for rec in recs:
        f = recording_features(rec, recs, base, eref)
        F = decide(f)
        results.append({"rec": rec.name, "session": rec.session, "activity": rec.activity,
                        "files": [os.path.relpath(p, args.data) for p in rec.files], "flags": F, "features": f})
        on = [k for k in BOOL_FLAGS if F.get(k, {}).get("value") == 1]
        print(f"{rec.name:20s} {', '.join(on):70s} oddech={F.get('oddech', {}).get('value')} "
              f"puls={F.get('puls', {}).get('value')} anomalie={len(F.get('anomalie', []))}")

    summary, errors = evaluate(results)
    with open(os.path.join(args.out, "flags.json"), "w") as fh:
        json.dump({"thresholds": {k: v for k, v in globals().items() if k.startswith(("T_", "ENTRY_", "BREATH_", "HEART_"))},
                   "results": results, "evaluation": summary, "mismatches": errors},
                  fh, indent=1, ensure_ascii=False, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))

    with open(os.path.join(args.out, "flags.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["nagranie", "pliki", "etykieta_folderu"] + BOOL_FLAGS + ["oddech", "puls", "anomalie"])
        for r in results:
            F = r["flags"]
            w.writerow([r["rec"], " ".join(r["files"]), r["activity"]] +
                       [F.get(k, {}).get("value", "") for k in BOOL_FLAGS] +
                       [F.get("oddech", {}).get("value", ""), F.get("puls", {}).get("value", ""),
                        " | ".join(F.get("anomalie", []))])

    L = ["# Flagi opisowe nagrań\n",
         "_Wygenerowane przez `algorythmic/flags.py`. ✔ = flaga ustawiona. W nawiasie pewność._\n",
         "| nagranie | etykieta | " + " | ".join(BOOL_FLAGS) + " | oddech | puls |",
         "|" + "---|" * (len(BOOL_FLAGS) + 4)]
    for r in results:
        F = r["flags"]
        cells = [("✔" if F[k]["value"] else "·") + f" ({F[k]['confidence'][0]})" if k in F else "" for k in BOOL_FLAGS]
        L.append(f"| {r['rec']} | {r['activity']} | " + " | ".join(cells) +
                 f" | {F.get('oddech', {}).get('value', '')} | {F.get('puls', {}).get('value', '')} |")
    L.append("\n## Zgodność z etykietami folderów\n")
    L.append("| flaga | trafne | z | trafność |\n|---|---|---|---|")
    for k, v in summary.items():
        L.append(f"| {k} | {v['ok']} | {v['n']} | {v['acc']} |")
    L.append("\nNiezgodności:\n")
    L += [f"* {e['rec']}: `{e['flag']}` oczekiwane **{e['expected']}**, wyszło **{e['got']}**" for e in errors]
    L.append("\n## Szczegóły\n")
    for r in results:
        F, f = r["flags"], r["features"]
        L.append(f"### {r['rec']} ({r['activity']})\n")
        L.append(f"Pliki: {', '.join('`' + p + '`' for p in r['files'])}  \n"
                 f"Oś aktywności (co {BIN_S} s od {f.get('timeline_t0')} s; # ruch, + epizod, . cisza): `{f.get('timeline', '')}`\n")
        for k in BOOL_FLAGS + ["oddech", "puls"]:
            if k in F:
                L.append(f"* **{k}** = {F[k]['value']} ({F[k]['confidence']}): {F[k]['evidence']}")
        L.append("* **anomalie**: " + ("; ".join(F.get("anomalie", [])) or "brak") + "\n")
    with open(os.path.join(args.out, "flags.md"), "w") as fh:
        fh.write("\n".join(L))
    print("\nZgodność z etykietami: " + ", ".join(f"{k} {v['ok']}/{v['n']}" for k, v in summary.items()))
    print(f"Zapisano {args.out}/flags.csv, flags.json, flags.md")


if __name__ == "__main__":
    main()
