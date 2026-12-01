"""Filtry CSI do porównywania + miary, czy filtr pomaga.

Kolejność potoku jest stała (jak w FILTERS); każdy filtr można włączyć/wyłączyć
i zmienić mu parametry. Wszystko działa na amplitudach jednego łącza [N, 64].

    cfg = default_config(); cfg["hampel"]["on"] = True
    S = load(...)                                  # surowe nagrania sesji (csi_dataset.load_session)
    out = process_session(S, cfg, fs=30)           # przefiltrowane nagrania (równa siatka czasu)
    m = session_metrics(S, out, fs=30)             # skoki, szum w pustym, AUC, trafność stref
"""
import copy
import os
import sys

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy import ndimage, signal
from scipy.stats import rankdata

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)
from csi_dataset import EMPTY, baseline, build_dataset, load_session  # noqa: E402
from csi_features import resample  # noqa: E402

# ---------------------------------------------------------------- definicje filtrów
# stage: "sub"    = wybór podnośnych (raz na sesję),
#        "packet" = na surowych pakietach (nierówny czas, przed przepróbkowaniem),
#        "time"   = na równej siatce czasu, osobno dla każdej podnośnej,
#        "cross"  = po wszystkich podnośnych naraz.
FILTERS = [
    {"key": "mask", "name": "Usuń puste podnośne", "stage": "sub",
     "help": "Wyrzuca podnośne bez sygnału (DC, pasma ochronne) i artefakt na podnośnej 0.",
     "params": {}},
    {"key": "drop", "name": "Odrzuć odstające pakiety", "stage": "packet",
     "help": "Usuwa całe pakiety, których średnia amplituda odstaje od mediany z otoczenia o > k·MAD.",
     "params": {"okno_s": 1.0, "k": 4.0}},
    {"key": "norm", "name": "Normalizacja pakietu", "stage": "packet",
     "help": "Dzieli każdy pakiet przez jego średnią amplitudę (usuwa skoki skali/wzmocnienia ESP32).",
     "params": {}},
    {"key": "hampel", "name": "Hampel", "stage": "time",
     "help": "Podmienia próbki odstające od mediany okna o > k·MAD na tę medianę.",
     "params": {"okno_s": 0.5, "k": 3.0}},
    {"key": "median", "name": "Filtr medianowy", "stage": "time",
     "help": "Mediana w przesuwnym oknie — wygładza, odporna na pojedyncze skoki.",
     "params": {"okno_s": 0.3}},
    {"key": "mavg", "name": "Średnia ruchoma", "stage": "time",
     "help": "Średnia w przesuwnym oknie — wygładza, ale rozmywa skoki zamiast je usuwać.",
     "params": {"okno_s": 0.3}},
    {"key": "savgol", "name": "Savitzky-Golay", "stage": "time",
     "help": "Dopasowanie wielomianu w oknie — wygładza, zachowując kształt szybkich zmian.",
     "params": {"okno_s": 0.5, "stopien": 2}},
    {"key": "lowpass", "name": "Dolnoprzepustowy (Butterworth)", "stage": "time",
     "help": "Wycina częstotliwości powyżej odcięcia (ruch człowieka głównie < 10 Hz).",
     "params": {"odciecie_hz": 8.0, "rzad": 4}},
    {"key": "pca", "name": "PCA (odszumianie)", "stage": "cross",
     "help": "Zostawia k najsilniejszych wspólnych wzorców podnośnych, resztę traktuje jak szum.",
     "params": {"k": 5}},
]
BY_KEY = {f["key"]: f for f in FILTERS}


def default_config():
    """Domyślnie: rozsądny zestaw startowy (maska + normalizacja + Hampel + dolnoprzepustowy)."""
    on = {"mask", "norm", "hampel", "lowpass"}
    return {f["key"]: {"on": f["key"] in on, **copy.deepcopy(f["params"])} for f in FILTERS}


def raw_config(cfg=None):
    """Wszystko wyłączone (tylko przepróbkowanie na równą siatkę), parametry jak w cfg."""
    c = copy.deepcopy(cfg or default_config())
    for k in c:
        c[k]["on"] = False
    return c


def only(cfg, key):
    """Kopia cfg z włączonym WYŁĄCZNIE filtrem `key`."""
    c = raw_config(cfg)
    c[key]["on"] = True
    return c


def describe(cfg):
    on = [BY_KEY[k]["name"] for k in BY_KEY if cfg[k]["on"]]
    return " + ".join(on) if on else "bez filtrów"


# ---------------------------------------------------------------- pomocnicze
def _odd(n, minimum=3):
    n = max(minimum, int(round(n)))
    return n if n % 2 else n + 1


def freq_order(idx):
    """Indeksy podnośnych ESP32 (0..31, -32..-1) posortowane wg częstotliwości (-32..31)."""
    return sorted(idx, key=lambda i: i if i < 32 else i - 64)


def session_mask(S, cfg):
    """Które z 64 podnośnych zostawić (per łącze), już w kolejności częstotliwości."""
    out = {}
    for l in S["links"]:
        if cfg["mask"]["on"]:
            mean = np.concatenate([r["links"][l]["amp"] for r in S["recs"]]).mean(axis=0)
            keep = [i for i in range(64) if mean[i] > 0.5 and i != 0]
        else:
            keep = list(range(64))
        out[l] = np.array(freq_order(keep))
    return out


# ---------------------------------------------------------------- filtry na pakietach
def drop_outliers(t, amp, okno_s, k):
    """Odrzuca pakiety, których średnia amplituda odstaje od lokalnej mediany."""
    if len(t) < 5:
        return t, amp
    m = amp.mean(axis=1)
    rate = (len(t) - 1) / max(t[-1] - t[0], 1e-6)
    w = _odd(okno_s * rate, 5)
    med = ndimage.median_filter(m, size=w, mode="nearest")
    dev = np.abs(m - med)
    sigma = 1.4826 * np.median(dev) + 1e-6
    keep = dev <= k * sigma
    return t[keep], amp[keep]


def normalize_packets(amp):
    """Każdy pakiet przez swoją średnią; wynik w skali mediany, żeby liczby były czytelne."""
    m = amp.mean(axis=1, keepdims=True)
    return amp / (m + 1e-6) * np.median(m)


# ---------------------------------------------------------------- filtry w czasie
def hampel(x, w, k):
    """x [N,S]; okno w próbek (nieparzyste)."""
    if len(x) < w:
        return x
    h = w // 2
    xp = np.pad(x, ((h, h), (0, 0)), mode="reflect")
    win = sliding_window_view(xp, w, axis=0)            # [N, S, w]
    med = np.median(win, axis=-1)
    mad = 1.4826 * np.median(np.abs(win - med[..., None]), axis=-1)
    out = x.copy()
    bad = np.abs(x - med) > k * (mad + 1e-6)
    out[bad] = med[bad]
    return out


def lowpass(x, fs, cutoff, order):
    nyq = fs / 2
    if cutoff >= nyq or len(x) < 3 * (order + 1) * 2:
        return x
    b, a = signal.butter(int(order), cutoff / nyq)
    return signal.filtfilt(b, a, x, axis=0).astype(np.float32)


def pca_denoise(x, k):
    k = int(max(1, min(k, x.shape[1])))
    mu = x.mean(axis=0)
    u, s, vt = np.linalg.svd(x - mu, full_matrices=False)
    return (u[:, :k] * s[:k]) @ vt[:k] + mu


# ---------------------------------------------------------------- potok
def process_link(t, amp, keep, cfg, fs):
    """Surowe (t, amp [N,64]) jednego łącza -> (siatka czasu, amp [M, len(keep)])."""
    amp = amp[:, keep].astype(np.float32)
    if cfg["drop"]["on"]:
        t, amp = drop_outliers(t, amp, cfg["drop"]["okno_s"], cfg["drop"]["k"])
    if cfg["norm"]["on"]:
        amp = normalize_packets(amp)
    if len(t) < 2:
        return t, amp
    grid = np.arange(t[0], t[-1], 1 / fs)
    x = resample(t, amp, grid)
    if cfg["hampel"]["on"]:
        x = hampel(x, _odd(cfg["hampel"]["okno_s"] * fs), cfg["hampel"]["k"])
    if cfg["median"]["on"]:
        x = ndimage.median_filter(x, size=(_odd(cfg["median"]["okno_s"] * fs), 1), mode="nearest")
    if cfg["mavg"]["on"]:
        x = ndimage.uniform_filter1d(x, size=_odd(cfg["mavg"]["okno_s"] * fs), axis=0, mode="nearest")
    if cfg["savgol"]["on"]:
        w = _odd(cfg["savgol"]["okno_s"] * fs, int(cfg["savgol"]["stopien"]) + 2)
        if len(x) > w:
            x = signal.savgol_filter(x, w, int(cfg["savgol"]["stopien"]), axis=0)
    if cfg["lowpass"]["on"]:
        x = lowpass(x, fs, cfg["lowpass"]["odciecie_hz"], cfg["lowpass"]["rzad"])
    if cfg["pca"]["on"]:
        x = pca_denoise(x, cfg["pca"]["k"])
    return grid, np.asarray(x, dtype=np.float32)


def process_session(S, cfg, fs=30):
    """Sesja z csi_dataset.load_session -> sesja w tym samym formacie, ale przefiltrowana.
    Wynik da się podać do csi_dataset.build_dataset (te same cechy co ./esp.sh train)."""
    keep = session_mask(S, cfg)
    recs = []
    for r in S["recs"]:
        links = {}
        for l in S["links"]:
            d = r["links"][l]
            g, x = process_link(d["t"], d["amp"], keep[l], cfg, fs)
            links[l] = {"t": g, "amp": x, "rssi": d["rssi"]}
        recs.append({**r, "links": links})
    out = {"dir": S["dir"], "recs": recs, "links": S["links"], "meta": S["meta"], "keep": keep,
           "masks": {l: np.ones(len(keep[l]), bool) for l in S["links"]}}
    return out


# ---------------------------------------------------------------- miary
def motion_series(x, fs, win_s=0.5):
    """Wskaźnik ruchu: względne odchylenie std w oknie (std / średnia), średnio po podnośnych.
    Względne, żeby filtry zmieniające skalę (normalizacja) dało się porównać uczciwie."""
    w = max(2, int(win_s * fs))
    live = np.abs(x.mean(axis=0)) > 0.5  # martwe podnośne (zera) zaniżałyby średnią
    if len(x) < w or not live.any():
        return np.zeros(len(x))
    x = x[:, live]
    m = ndimage.uniform_filter1d(x, w, axis=0, mode="nearest")
    m2 = ndimage.uniform_filter1d(x * x, w, axis=0, mode="nearest")
    sd = np.sqrt(np.clip(m2 - m * m, 0, None))
    return (sd / (np.abs(x.mean(axis=0)) + 1e-3)).mean(axis=1)


SPIKE_REL = 0.25  # skok = średnia zmiana podnośnych o > 25% ich typowej amplitudy


def spikes_per_min(x, fs, rel=SPIKE_REL):
    """Skoki na minutę: średnio po podnośnych |x_t - x_(t-1)| / mediana_podnośnej > rel.
    Każda podnośna względem siebie samej (martwe podnośne pominięte), więc wynik nie zależy od
    tego, czy maska usunęła puste/artefaktowe podnośne. Próg stały, żeby wygładzanie nie było karane."""
    if len(x) < 10:
        return 0.0
    med = np.median(x, axis=0)
    live = med > 0.5
    if not live.any():
        return 0.0
    jump = (np.abs(np.diff(x[:, live], axis=0)) / med[live]).mean(axis=1)
    return float(np.sum(jump > rel)) / (len(x) / fs / 60)


def _auc(pos, neg):
    """P(pozytyw > negatyw) — 0.5 = nie do odróżnienia, 1.0 = idealnie."""
    if len(pos) == 0 or len(neg) == 0:
        return None
    r = rankdata(np.concatenate([pos, neg]))
    return float((r[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def _window_means(series, fs, win_s=2.0, trim_s=2.0):
    a, b = int(trim_s * fs), len(series) - int(trim_s * fs)
    w = int(win_s * fs)
    return [float(series[i:i + w].mean()) for i in range(a, b - w + 1, w)]


def zone_accuracy(F, fs, window=2.0, step=0.5, trim=2.0, trees=100):
    """Trafność stref (RandomForest, walidacja: zostaw-jedno-powtórzenie), cechy jak w ./esp.sh train.
    None, gdy za mało danych (potrzeba >= 2 etykiet i >= 2 powtórzeń)."""
    labels = sorted({r["label"] for r in F["recs"]})
    reps = sorted({r["rep"] for r in F["recs"]})
    if len(labels) < 2 or len(reps) < 2:
        return None
    from sklearn.ensemble import RandomForestClassifier
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):  # baseline() ostrzega na stdout
        F = {**F, "base": baseline(F, fs=fs, window=window)}
    try:
        D = build_dataset(F, fs, window, step, trim)
    except SystemExit:
        return None
    X, y, rp = D["X"], D["y"], D["reps"]
    ok = tot = 0
    for f in sorted(set(rp)):
        te = rp == f
        if len(set(y[~te])) < len(set(y)):
            continue
        m = RandomForestClassifier(n_estimators=trees, min_samples_leaf=2, n_jobs=-1, random_state=0)
        m.fit(X[~te], y[~te])
        ok += int((m.predict(X[te]) == y[te]).sum()); tot += int(te.sum())
    return ok / tot if tot else None


def session_metrics(F, fs=30, with_accuracy=True):
    """F = wynik process_session. Średnie po łączach.
    auc_sep: jak dobrze wskaźnik ruchu odróżnia 'pusty' od nagrań z osobą (0.5 = wcale, 1 = idealnie),
    auc_dir: '+' gdy z osobą jest więcej ruchu (oczekiwane), '−' gdy w pustym więcej (podejrzane nagrania)."""
    spikes, noise, aucs = [], [], []
    for l in F["links"]:
        pos, neg = [], []
        for r in F["recs"]:
            x = r["links"][l]["amp"]
            if len(x) < 10:
                continue
            spikes.append(spikes_per_min(x, fs))
            ms = motion_series(x, fs)
            if r["label"] == EMPTY:
                noise.append(float(np.median(ms)))
                neg += _window_means(ms, fs)
            else:
                pos += _window_means(ms, fs)
        a = _auc(np.array(pos), np.array(neg))
        if a is not None:
            aucs.append(a)
    auc = float(np.mean(aucs)) if aucs else None
    return {
        "spikes_min": float(np.mean(spikes)) if spikes else None,
        "empty_noise": float(np.mean(noise)) * 100 if noise else None,
        "auc_sep": max(auc, 1 - auc) if auc is not None else None,
        "auc_dir": ("+" if auc >= 0.5 else "−") if auc is not None else "",
        "accuracy": zone_accuracy(F, fs) if with_accuracy else None,
    }


def comparison_rows(S, cfg, fs=30, with_accuracy=True, progress=None):
    """Tabela porównawcza: surowe, każdy włączony filtr osobno, cały zestaw."""
    plans = [("Surowe (bez filtrów)", raw_config(cfg))]
    plans += [(f"Tylko: {BY_KEY[k]['name']}", only(cfg, k)) for k in BY_KEY if cfg[k]["on"]]
    if sum(cfg[k]["on"] for k in cfg) > 1:
        plans.append((f"Zestaw: {describe(cfg)}", cfg))
    rows = []
    for i, (name, c) in enumerate(plans):
        if progress:
            progress(i, len(plans), name)
        rows.append({"name": name, **session_metrics(process_session(S, c, fs), fs, with_accuracy)})
    return rows


# ---------------------------------------------------------------- eksport
def export_name(sess_dir, cfg):
    """sala1 + {mask, norm} -> 'sala1__mask-norm' (bez filtrów: 'sala1__raw')."""
    keys = [k for k in BY_KEY if cfg[k]["on"]]
    return f"{os.path.basename(os.path.normpath(sess_dir))}__{'-'.join(keys) or 'raw'}"


def export_session(S, cfg, fs, dest_root, force=False):
    """Zapisuje przefiltrowaną sesję w formacie nagrań z ./esp.sh record, więc działa z
    ./esp.sh analyze / train i z Filter Lab. Amplituda po filtrach trafia do CSI_DATA jako
    część rzeczywista (urojona = 0), usunięte podnośne = 0, kolejność podnośnych jak w ESP32.
    Zwraca (folder, liczba plików). Istniejący folder -> FileExistsError (chyba że force)."""
    import json
    import shutil
    from csi_common import CSI_HEADER

    out_dir = os.path.join(dest_root, export_name(S["dir"], cfg))
    if os.path.exists(out_dir):
        if not force:
            raise FileExistsError(out_dir)
        shutil.rmtree(out_dir)
    keep = session_mask(S, cfg)
    fields = CSI_HEADER.split(",")
    header = "pc_time,label,person,rep,rx,link," + CSI_HEADER
    n_files = 0
    for rec in S["recs"]:
        rows = []
        for l in S["links"]:
            d = rec["links"][l]
            grid, x = process_link(d["t"], d["amp"], keep[l], cfg, fs)
            if len(grid) < 2:
                continue
            rssi = np.interp(grid, d["t"], d["rssi"])
            full = np.zeros((len(x), 64), dtype=np.float32)
            full[:, keep[l]] = np.clip(x, 0, None)  # amplituda nie może być ujemna (np. po dolnoprzepustowym)
            tx, rx = l.split(">", 1) if ">" in l else (l, "RX")
            for j in range(len(grid)):
                vals = dict.fromkeys(fields, "0")
                vals.update(type="CSI_DATA", role="FILTERED", mac=tx, rssi=str(int(round(rssi[j]))), len="128",
                            CSI_DATA="[" + " ".join(f"0 {v:.2f}" for v in full[j]) + " ]")
                rows.append((grid[j], f"{grid[j]:.6f},{rec['label']},{rec['person']},{rec['rep']},{rx},{l},"
                                      + ",".join(vals[f] for f in fields)))
        if not rows:
            continue
        rows.sort(key=lambda r: r[0])
        rel = os.path.relpath(rec["file"], S["dir"])
        path = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(header + "\n")
            f.writelines(r[1] + "\n" for r in rows)
        n_files += 1
    if n_files == 0:
        raise ValueError(f"{os.path.basename(S['dir'])}: nic do zapisania")
    for name in ("labels.csv",):
        src = os.path.join(S["dir"], name)
        if os.path.exists(src):
            shutil.copy(src, os.path.join(out_dir, name))
    meta = dict(S.get("meta") or {})
    meta["links"] = S["links"]
    meta["filtered"] = {"source": os.path.abspath(S["dir"]), "fs": fs, "description": describe(cfg),
                        "config": {k: v for k, v in cfg.items() if v["on"]}}
    with open(os.path.join(out_dir, "session.json"), "w") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    return out_dir, n_files


def load(sess_dir):
    """Surowe nagrania sesji (cisza na stdout, błąd -> ValueError z czytelnym opisem)."""
    import contextlib
    import io
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            return load_session(sess_dir, verbose=False)
    except SystemExit as e:
        raise ValueError(f"{os.path.basename(os.path.normpath(sess_dir))}: {e}") from None
