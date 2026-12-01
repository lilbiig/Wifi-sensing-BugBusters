#!/usr/bin/env python3
"""Trening modelu lokalizacji (strefa / pusty) na cechach ze WSZYSTKICH łączy naraz (fuzja wczesna).

    ./esp.sh train data/<sesja>                    # walidacja: zostaw-jedno-powtórzenie
    ./esp.sh train data/<sesja> -- --by person     # walidacja: zostaw-jedną-osobę (trudniejsza, uczciwsza)
    ./esp.sh train data/s1 -- --extra data/s2      # dołóż nagrania z innej sesji (ten sam układ!)

Zapisuje data/<sesja>/model.joblib — używany przez ./esp.sh live.
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csi_dataset import baseline, build_dataset, load_session  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("--extra", action="append", default=[], help="dodatkowe sesje z tym samym układem")
    ap.add_argument("--holdout", action="append", default=[], metavar="SESJA:REP",
                    help="przejście wyłączone z treningu, tylko do testu końcowego (np. data/lezaki2:5)")
    ap.add_argument("--out", default=None, help="ścieżka modelu (domyślnie <sesja>/model.joblib)")
    ap.add_argument("--by", choices=["rep", "person", "recording"], default="rep",
                    help="po czym dzielić walidację (nigdy losowo po oknach!)")
    ap.add_argument("--fs", type=float, default=30)
    ap.add_argument("--window", type=float, default=2.0)
    ap.add_argument("--step", type=float, default=0.5)
    ap.add_argument("--trim", type=float, default=2.0)
    ap.add_argument("--trees", type=int, default=300)
    args = ap.parse_args()

    try:
        import joblib
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.metrics import accuracy_score, confusion_matrix
    except ImportError:
        sys.exit("Brak scikit-learn: .venv/bin/pip install scikit-learn joblib")

    S = load_session(args.session, verbose=True)
    D = build_dataset(S, args.fs, args.window, args.step, args.trim)
    X, y, groups, reps, persons = D["X"], D["y"], D["groups"], D["reps"], D["persons"]
    sess = np.array([os.path.normpath(args.session)] * len(y))
    raw_reps = D["reps"].copy()
    for i, extra in enumerate(args.extra, 1):
        # te same łącza i maska podnośnych, ale WŁASNA baza pustego pokoju tej sesji:
        # model uczy się zmian względem pustego pokoju, a nie bezwzględnego poziomu sygnału
        S2 = load_session(extra, links=S["links"], verbose=True)
        S2["masks"] = S["masks"]
        S2["base"] = baseline(S2)
        D2 = build_dataset(S2, args.fs, args.window, args.step, args.trim)
        X = np.vstack([X, D2["X"]]); y = np.concatenate([y, D2["y"]])
        groups = np.concatenate([groups, D2["groups"] + groups.max() + 1])
        reps = np.concatenate([reps, D2["reps"] + 100 * i])
        raw_reps = np.concatenate([raw_reps, D2["reps"]])
        persons = np.concatenate([persons, D2["persons"]])
        sess = np.concatenate([sess, [os.path.normpath(extra)] * len(D2["y"])])

    # przejścia odłożone do testu końcowego — nie biorą udziału w treningu ani walidacji
    hold = np.zeros(len(y), bool)
    for h in args.holdout:
        hs, hr = h.rsplit(":", 1)
        m = (sess == os.path.normpath(hs)) & (raw_reps == int(hr))
        if not m.any():
            sys.exit(f"--holdout {h}: brak takich nagrań")
        hold |= m
    Xh, yh = X[hold], y[hold]
    X, y, groups, reps, persons = X[~hold], y[~hold], groups[~hold], reps[~hold], persons[~hold]
    if hold.any():
        print(f"Odłożone do testu końcowego: {', '.join(args.holdout)} ({hold.sum()} okien)")

    labels = sorted(set(y))
    split = {"rep": reps, "person": persons, "recording": groups}[args.by]
    folds = sorted(set(split))
    print(f"\nOkna: {len(y)}, cechy: {X.shape[1]}, klasy: {len(labels)}, walidacja po: {args.by} ({len(folds)} części)")
    if len(folds) < 2:
        print(f"! Za mało różnych wartości '{args.by}' do walidacji — nagraj więcej powtórzeń/osób. Trenuję bez oceny.")
    else:
        y_true, y_pred = [], []
        for f in folds:
            te = split == f
            missing = sorted(str(c) for c in set(labels) - set(y[~te]))
            if len(set(y[~te])) < 2:
                continue
            if missing:
                print(f"  (część '{f}': w danych treningowych brak klas {missing} — model ich nie przewidzi)")
            m = RandomForestClassifier(n_estimators=args.trees, min_samples_leaf=2, n_jobs=-1, random_state=0)
            m.fit(X[~te], y[~te])
            y_true += list(y[te]); y_pred += list(m.predict(X[te]))
        if not y_true:
            print("! Nie udało się przeprowadzić walidacji — za mało danych.")
        if y_true:
            acc = accuracy_score(y_true, y_pred)
            print(f"\nTrafność na niewidzianych danych: {acc * 100:.1f}%   (losowe zgadywanie: {100 / len(labels):.1f}%)")
            cm = confusion_matrix(y_true, y_pred, labels=labels)
            w = max(6, max(len(l) for l in labels) + 1)
            print("\nMacierz pomyłek (wiersz = prawda, kolumna = przewidziane):")
            print(" " * w + "".join(f"{l:>{w}}" for l in labels))
            for l, row in zip(labels, cm):
                print(f"{l:<{w}}" + "".join(f"{v:>{w}}" for v in row))
            per = cm.diagonal() / np.maximum(cm.sum(axis=1), 1)
            weak = [f"{l} ({p * 100:.0f}%)" for l, p in zip(labels, per) if p < 0.6]
            if weak:
                print("\nSłabe klasy: " + ", ".join(weak) + " — więcej nagrań albo większe strefy / inne ustawienie płytek.")

    model = RandomForestClassifier(n_estimators=args.trees, min_samples_leaf=2, n_jobs=-1, random_state=0).fit(X, y)
    imp = model.feature_importances_.reshape(len(S["links"]), -1).sum(axis=1)
    print("\nUdział łączy w decyzjach: " + ", ".join(f"{l}={v * 100:.0f}%" for l, v in zip(S["links"], imp)))
    # poziom zaburzenia "jedna osoba" — odniesienie dla alarmu zgromadzenia w ./esp.sh live
    from csi_dataset import link_scores_by_label
    sc = link_scores_by_label(S, args.fs, args.window)
    # odniesienie = NAJSILNIEJ zaburzająca strefa dla 1 osoby (osoba przy linii łącza zaburza je
    # kilka razy mocniej niż daleko od łączy — mediana dawała fałszywe alarmy przy 1 osobie)
    one = [sum(v.values()) for lab, v in sc.items() if lab != "pusty"]
    ref_one = float(np.max(one)) if one else None
    if ref_one:
        print(f"Poziom zaburzenia dla 1 osoby (suma łączy): {ref_one:.1f}")
    if len(yh):
        pred = model.predict(Xh)
        labs_h = sorted(set(yh) | set(pred))
        cm = confusion_matrix(yh, pred, labels=labs_h)
        print(f"\n=== TEST KOŃCOWY na odłożonych przejściach: trafność {accuracy_score(yh, pred) * 100:.1f}% ===")
        w = max(6, max(len(l) for l in labs_h) + 1)
        print(" " * w + "".join(f"{l:>{w}}" for l in labs_h))
        for l, row in zip(labs_h, cm):
            print(f"{l:<{w}}" + "".join(f"{v:>{w}}" for v in row))
        # 'jest ktoś / pusto' — najważniejsze dla zastosowania ewakuacyjnego
        occ_t, occ_p = yh != "pusty", pred != "pusty"
        print(f"Wykrywanie obecności (ktoś jest / pusto): {np.mean(occ_t == occ_p) * 100:.1f}%")
    out = args.out or os.path.join(args.session, "model.joblib")
    joblib.dump({"model": model, "links": S["links"], "masks": S["masks"], "base": S["base"],
                 "ref_one_person": ref_one, "sessions": [args.session] + args.extra, "holdout": args.holdout,
                 "fs": args.fs, "window": args.window, "labels": labels,
                 "layout": S["meta"].get("layout")}, out)
    print(f"Zapisano model: {out}   →  ./esp.sh live -- --model {out}")


if __name__ == "__main__":
    main()
