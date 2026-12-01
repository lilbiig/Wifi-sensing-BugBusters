#!/usr/bin/env python3
"""Pełna analiza algorytmiczna nagrań CSI z esp_workshop/data.

    .venv/bin/python run_analysis.py              # wyniki -> output/
    .venv/bin/python run_analysis.py --data ../esp_workshop/data --out output
"""
import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyses as A  # noqa: E402
from csi_io import ACTIVITIES, COARSE_NAMES, DATA_DIR, LAMBDA, load_all  # noqa: E402


def table(rows, cols, headers=None):
    if not rows:
        return "_brak danych_\n"
    headers = headers or cols
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")
    return "\n".join(out) + "\n"


def conf_table(C):
    rows = []
    for i, row in enumerate(C):
        d = {"prawda \\ predykcja": COARSE_NAMES[i]}
        d.update({COARSE_NAMES[j]: v for j, v in enumerate(row)})
        rows.append(d)
    return table(rows, ["prawda \\ predykcja"] + COARSE_NAMES)


def fig(name):
    return f"![{name}](figures/{name})\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=DATA_DIR)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "output"))
    args = ap.parse_args()
    figdir = os.path.join(args.out, "figures")
    os.makedirs(figdir, exist_ok=True)

    t_start = time.time()
    recs, info = load_all(args.data)
    base = A.compute_baselines(recs)

    print("1/9 jakość danych");     Q = A.analyze_quality(recs, info, figdir)
    print("2/9 odcisk kanału");     F = A.analyze_fingerprint(recs, info, figdir)
    print("3/9 ruch");              M, series = A.analyze_motion(recs, info, base, figdir)
    print("4/9 obecność statyczna"); S = A.analyze_static(recs, base, figdir)
    print("5/9 oddech / tętno");    V = A.analyze_vitals(recs, M["rows"], figdir)
    print("6/9 Doppler");           D, _ = A.analyze_doppler(recs, figdir)
    print("7/9 liczba osób");       P = A.analyze_people(recs, M["rows"], D["rows"])
    print("8/9 zdarzenia");         E = A.analyze_events(recs, base, series, figdir)
    X = A.analyze_crosslink(recs, series)
    print("9/9 reguły");            C = A.analyze_classifier(recs, base, figdir)

    results = {"info": info, "recordings": [{"name": r.name, "session": r.session, "room": r.room,
                                             "activity": r.activity, "duration_s": round(r.duration, 2),
                                             "files": [os.path.relpath(f, args.data) for f in r.files],
                                             "packets": {k: v.n for k, v in r.streams.items()}} for r in recs],
               "quality": Q, "fingerprint": F, "motion": M, "static": S, "vitals": V, "doppler": D,
               "people": P, "events": E, "crosslink": X, "classifier": C}
    with open(os.path.join(args.out, "results.json"), "w") as f:
        json.dump(results, f, indent=1, ensure_ascii=False, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))

    # ------------------------------------------------------------------ raport
    L = []
    w = L.append
    w("# Analiza algorytmiczna CSI – ESP32, kanał 13 (2.472 GHz)\n")
    w(f"_Wygenerowane przez `algorythmic/run_analysis.py` ({time.strftime('%Y-%m-%d %H:%M')}). "
      f"Wszystkie liczby poniżej są liczone z surowych CSV; nic nie jest trenowane, poza jednym "
      f"jawnie opisanym strojeniem progów reguł między pomieszczeniami._\n")

    w("## 0. Dane i układ pomiarowy\n")
    w(f"* Nadajnik (STA): `{info['sta_mac']}` – ~50 pakietów/s.\n"
      f"* **rx2** = AP (HT40-, odbiera pakiety STA). **rx1** = sniffer pasywny 20 MHz; słyszy STA rzadziej, "
      f"a dodatkowo drugiego stałego nadawcę `{info['tx2_mac']}` (łącze `TX2→rx1`).\n"
      f"* Analizowane łącza: `STA→rx2` (główne), `STA→rx1`, `TX2→rx1`. Pozostali nadawcy na kanale są pomijani.\n"
      f"* Ważne podnośne: rx1 = {info['valid_subcarriers']['rx1']}, rx2 = {info['valid_subcarriers']['rx2']} "
      f"(LLTF 20 MHz; podnośne 0 i 1 w zapisie to śmieci firmware'u, a HT-LTF nie jest zapisywany mimo `len=384`).\n"
      f"* Długość fali λ = {LAMBDA * 100:.2f} cm; etykiety wzięte z nazw folderów (nazwy plików są ze starego planu).\n")
    w(table([{"nagranie": r["name"], "aktywność": ACTIVITIES.get(r["activity"], r["activity"]),
              "czas [s]": r["duration_s"], **{k: v for k, v in r["packets"].items()}} for r in results["recordings"]],
            ["nagranie", "aktywność", "czas [s]", "STA→rx2", "STA→rx1", "TX2→rx1"]))
    w("\nKalibracja: dla każdej sesji punktem odniesienia jest **pierwsza połowa** nagrania `pusty`; "
      "druga połowa jest traktowana jak dane testowe pustego pokoju.\n")

    w("## 1. Jakość danych\n")
    w(fig(Q["figures"][0]) + fig(Q["figures"][1]))
    w(table(Q["rows"], ["rec", "link", "n", "rate", "loss_pct", "iat_med_ms", "iat_p95_ms", "max_gap_s",
                        "rssi_mean", "rssi_std", "snr_db", "ht_share", "hampel_outlier_pct",
                        "clock_drift_ppm", "serial_jitter_ms"]))
    w(f"\n* `TX2→rx1`: mediana odstępu {Q['tx2']['iat_median_ms']} ms, "
      f"{100 * (Q['tx2']['share_iat_near_multiple_of_102_4ms'] or 0):.0f}% odstępów ≈ wielokrotność 102.4 ms "
      f"(interwał beaconu) → to beacony punktu dostępowego.\n")
    w(f"* Korelacja średnich profili ramek HT i legacy na `STA→rx2`: {Q['ht_vs_legacy_profile_corr']} "
      f"(≈1 → to ten sam kanał, można je łączyć).\n")
    w("* Te same pakiety STA odebrane przez oba odbiorniki (|Δt|<3 ms): "
      + ", ".join(f"{n}: {m}/{k}" for n, k, m in Q["same_packet_both_rx"]) + "\n")
    w("* Obcy nadawcy (pominięci): " + ", ".join(f"{q['rx']}:{q['mac']}={q['packets']}" for q in Q["foreign"]) + "\n")

    w("## 2. Odcisk kanału i pomieszczenia\n")
    for link in ["STA→rx2", "TX2→rx1"]:
        d = F[link]
        w(f"* `{link}`: średnia korelacja profili – ta sama sesja {d['corr_same_session']}, "
          f"to samo pomieszczenie/inna sesja {d['corr_same_room_other_session']}, inne pomieszczenie {d['corr_other_room']}.\n")
    w("* RMS delay spread (pusty pokój, `STA→rx2`): "
      + ", ".join(f"{k}: {v['rms_delay_spread_ns']} ns" for k, v in F["pdp"].items())
      + " (pasmo 20 MHz → rozdzielczość ~50 ns, wartości są górnym oszacowaniem).\n")
    w("".join(fig(f) for f in F["figures"]))

    w("## 3. Ruch (wariancja CSI)\n")
    w("Wskaźnik ruchu = średni po podnośnych współczynnik zmienności znormalizowanej (AGC-niezależnej) amplitudy "
      "w oknie 1 s; `motion_ratio` = mediana / mediana pustego pokoju tej samej sesji.\n\n")
    w(table([q for q in M["rows"] if q["link"] == "STA→rx2"],
            ["rec", "activity", "rate", "mi_median", "motion_ratio", "motion_ratio_p90", "phase_motion_median", "rssi_std"]))
    w("\nPozostałe łącza:\n\n")
    w(table([q for q in M["rows"] if q["link"] != "STA→rx2"],
            ["rec", "link", "rate", "motion_ratio", "motion_ratio_p90", "rssi_std"]))
    w("".join(fig(f) for f in M["figures"]))

    w("## 4. Obecność bez ruchu i postawa\n")
    w("`dev_ratio` = mediana (1 − korelacja profilu okna 2 s z profilem pustego pokoju) / p95 tej wielkości "
      "w samym pustym pokoju. >1 oznacza, że statyczny kształt kanału jest inny niż bez ludzi.\n\n")
    w(table(S["rows"], ["rec", "link", "activity", "dev_median", "dev_ratio", "profile_delta_db"]))
    w("\nOdmienność profili par aktywności statycznych (ta sama sesja, `STA→rx2`):\n\n")
    w(table(S["posture_pairs"], ["room", "session", "a", "b", "dissimilarity"]))
    w("".join(fig(f) for f in S["figures"]))

    w("## 5. Oddech i tętno\n")
    w("PCA na podnośnych o największej mocy w paśmie oddechowym, periodogram Lomba-Scargle'a na nierównych "
      "próbkach, druga miara z autokorelacji. Tętno: pasmo 0.8–2.2 Hz po odcięciu oddechu i jego harmonicznych. "
      "`breath_quality` = pik / mediana widma; `vs_empty` porównuje z tą samą miarą w pustym pokoju "
      "(pusty pokój też daje jakiś pik – to poziom szumu metody). Przy 10 s nagrania rozdzielczość to ~6–7 /min.\n\n")
    w(table(V["rows"], ["rec", "link", "activity", "breath_bpm", "breath_bpm_autocorr", "breath_quality",
                        "breath_quality_vs_empty", "heart_bpm", "heart_quality", "motion_ratio", "reliable"]))
    w("".join(fig(f) for f in V["figures"]))

    w("## 6. Doppler, prędkość i kadencja chodu\n")
    w(f"Spektrogram 3 pierwszych składowych PCA (filtr górnoprzepustowy 0.5 Hz, siatka 40 Hz). Częstotliwość f "
      f"odpowiada szybkości zmiany długości ścieżki odbitej v = f·λ ({LAMBDA * 100:.1f} cm/Hz); prędkość ciała "
      f"jest rzędu połowy tej wartości (zależnie od geometrii). `f85` = częstotliwość poniżej której jest 85% energii.\n\n")
    w(table(D["rows"], ["rec", "activity", "active_fraction", "energy_ratio", "f85_hz_active", "path_speed_mps",
                        "path_speed_p90_mps", "cadence_steps_per_min", "signal_subspace_dim", "pc1_share"]))
    w("".join(fig(f) for f in D["figures"]))

    w("## 7. Liczba osób\n")
    w("`moving_equiv_vs_1walker` = log(ruch) / log(ruch jednej chodzącej osoby w tym samym pomieszczeniu). "
      "`signal_subspace_dim` = liczba wartości własnych kowariancji CSI większych niż największa w pustym pokoju.\n\n")
    w(table(P["rows"], ["rec", "activity", "true_people", "true_moving", "motion_ratio", "active_fraction",
                        "f85_hz_active", "signal_subspace_dim", "moving_equiv_vs_1walker"]))
    w("\nKorelacja Spearmana cech z faktyczną liczbą poruszających się osób:\n\n")
    w(table([{"cecha": k, **v} for k, v in P["spearman_vs_true_moving"].items()], ["cecha", "spearman_rho", "p"]))

    w("## 8. Zdarzenia i segmentacja w czasie\n")
    w("Segmenty ruchu: histereza na wskaźniku ruchu (okno 0.5 s). Zdarzenia statyczne: piki krzywej "
      "1 − corr(profil 1.25 s przed, profil 1.25 s po) powyżej 3× p99 pustego pokoju – trwała zmiana kanału "
      "(np. drzwi, osoba zajmuje nowe miejsce).\n\n")
    w(table(E["rows"], ["rec", "activity", "n_motion_segments", "motion_segments", "active_share",
                        "static_change_events_s", "max_static_change_vs_empty_p99"]))
    w("".join(fig(f) for f in E["figures"]))

    w("## 9. Zgodność odbiorników\n")
    w("Korelacja szeregów wskaźnika ruchu między łączami (siatka 0.25 s, przesunięcie ±1 s).\n\n")
    w(table(X["rows"], ["rec", "activity", "pair", "corr_lag0", "corr_max", "lag_s"]))

    w("## 10. Klasyfikator regułowy (pusto / obecność statyczna / ruch)\n")
    p = C["default_params"]
    w(f"Reguła na oknach 2 s (`STA→rx2`): ruch jeśli `mr > {p['T_move']}`; obecność jeśli `mr > {p['T_presence']}` "
      f"lub `dr > {p['T_dev']}`; inaczej pusto. `mr`, `dr` – jak w sekcjach 3–4, względem pustego pokoju sesji. "
      f"Okien: {C['n_windows']}.\n\n")
    w(f"**Progi domyślne (bez strojenia):** zbalansowana trafność {C['default']['balanced_acc']}, "
      f"trafność obecny/nieobecny {C['default']['presence_acc']}.\n\n")
    w(conf_table(C["default"]["confusion"]))
    for k, v in C["cross_room"].items():
        w(f"\n**Progi strojone w pom. {k[0]}, test w pom. {k[-1]}:** progi {v['params']}, "
          f"trening {v['train_balanced_acc']}, test {v['test_balanced_acc']} (obecność {v['test_presence_acc']}).\n\n")
        w(conf_table(v["test_confusion"]))
    w("\nPredykcja per nagranie (większość okien, progi domyślne):\n\n")
    w(table(C["per_recording"], ["rec", "activity", "true", "pred", "windows", "mr_median", "dr_median"]))
    w("".join(fig(f) for f in C["figures"]))

    with open(os.path.join(args.out, "report.md"), "w") as f:
        f.write("\n".join(L))
    print(f"\nGotowe w {time.time() - t_start:.1f} s → {args.out}/report.md, results.json, figures/")


if __name__ == "__main__":
    main()
