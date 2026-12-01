"""Przetwarzanie sygnału CSI: czyszczenie, normalizacja, okna, widma, PCA."""
import numpy as np
from scipy import signal
from scipy.ndimage import median_filter


# ---------------------------------------------------------------- czyszczenie
def normalized_amp(csi):
    """Amplituda podzielona przez RMS po podnośnych w każdym pakiecie.

    Usuwa skoki wzmocnienia AGC i zmiany mocy nadajnika – zostaje kształt profilu
    częstotliwościowego, który zmienia się przez ruch w pomieszczeniu."""
    a = np.abs(csi).astype(np.float64)
    rms = np.sqrt((a ** 2).mean(axis=1, keepdims=True))
    return a / np.maximum(rms, 1e-9)


def hampel(x, k=7, nsig=3.0):
    """Filtr Hampela wzdłuż osi czasu (kolumny = podnośne). Zastępuje impulsy medianą."""
    x = np.asarray(x, dtype=np.float64)
    size = (2 * k + 1, 1) if x.ndim == 2 else 2 * k + 1
    med = median_filter(x, size=size, mode="nearest")
    mad = median_filter(np.abs(x - med), size=size, mode="nearest") * 1.4826
    out = x.copy()
    bad = np.abs(x - med) > nsig * np.maximum(mad, 1e-12)
    out[bad] = med[bad]
    return out, bad


def sanitize_phase(csi, sc):
    """Faza po rozwinięciu wzdłuż podnośnych z usuniętym trendem liniowym (STO/SFO) i offsetem (CFO)."""
    ph = np.unwrap(np.angle(csi), axis=1)
    A = np.vstack([sc, np.ones_like(sc)]).T.astype(np.float64)
    coef, *_ = np.linalg.lstsq(A, ph.T, rcond=None)
    return ph - (A @ coef).T


def clean_amp(stream, k=7):
    a = normalized_amp(stream.csi)
    a, bad = hampel(a, k=k)
    return a, bad


# ---------------------------------------------------------------- okna na nierównych próbkach
def window_iter(t, win, step, t_start=None, t_end=None, min_pts=4):
    t_start = t[0] if t_start is None else t_start
    t_end = t[-1] if t_end is None else t_end
    c = t_start + win / 2
    while c <= t_end - win / 2 + 1e-9:
        i0, i1 = np.searchsorted(t, [c - win / 2, c + win / 2])
        if i1 - i0 >= min_pts:
            yield c, slice(i0, i1)
        c += step


def motion_index(t, a, win=1.0, step=0.25, t_start=None, t_end=None):
    """Średni po podnośnych współczynnik zmienności amplitudy w oknie [win] s.
    Działa bez interpolacji – na pakietach, które faktycznie przyszły w oknie."""
    cs, vals = [], []
    for c, sl in window_iter(t, win, step, t_start, t_end):
        seg = a[sl]
        vals.append(float((seg.std(axis=0) / np.maximum(seg.mean(axis=0), 1e-9)).mean()))
        cs.append(c)
    return np.array(cs), np.array(vals)


def phase_motion(t, ph, win=1.0, step=0.25):
    cs, vals = [], []
    for c, sl in window_iter(t, win, step):
        seg = ph[sl]
        # odchylenie kołowe po czasie dla każdej podnośnej
        R = np.abs(np.exp(1j * seg).mean(axis=0))
        vals.append(float(np.sqrt(-2 * np.log(np.clip(R, 1e-9, 1))).mean()))
        cs.append(c)
    return np.array(cs), np.array(vals)


def profile_dissimilarity(a, ref):
    """1 - korelacja Pearsona profilu (średniej amplitudy po podnośnych) z profilem odniesienia."""
    p = a.mean(axis=0) if a.ndim == 2 else a
    return float(1 - np.corrcoef(p, ref)[0, 1])


def static_deviation(t, a, ref, win=2.0, step=0.5):
    cs, vals = [], []
    for c, sl in window_iter(t, win, step, min_pts=6):
        cs.append(c)
        vals.append(profile_dissimilarity(a[sl], ref))
    return np.array(cs), np.array(vals)


# ---------------------------------------------------------------- równy krok
def resample(t, x, fs, max_gap=0.25):
    """Interpolacja liniowa na siatkę 1/fs. Zwraca też maskę próbek leżących w lukach > max_gap."""
    tn = np.arange(t[0], t[-1], 1 / fs)
    x2 = x if x.ndim == 2 else x[:, None]
    out = np.empty((len(tn), x2.shape[1]))
    for j in range(x2.shape[1]):
        out[:, j] = np.interp(tn, t, x2[:, j])
    idx = np.clip(np.searchsorted(t, tn), 1, len(t) - 1)
    gap = (t[idx] - t[idx - 1]) > max_gap
    return tn, (out if x.ndim == 2 else out[:, 0]), gap


def butter_filter(x, fs, lo=None, hi=None, order=4):
    if lo and hi:
        sos = signal.butter(order, [lo, hi], btype="band", fs=fs, output="sos")
    elif lo:
        sos = signal.butter(order, lo, btype="high", fs=fs, output="sos")
    else:
        sos = signal.butter(order, hi, btype="low", fs=fs, output="sos")
    return signal.sosfiltfilt(sos, x, axis=0)


# ---------------------------------------------------------------- widma i PCA
def lomb(t, x, freqs):
    """Periodogram Lomba-Scargle'a (nierówne próbkowanie), znormalizowany do wariancji."""
    x = np.asarray(x, dtype=np.float64)
    x = x - x.mean()
    p = signal.lombscargle(t, x, 2 * np.pi * freqs, precenter=False)
    return p / max(x.var() * len(x) / 2, 1e-12)


def detrend_cols(t, x):
    A = np.vstack([t - t.mean(), np.ones_like(t)]).T
    coef, *_ = np.linalg.lstsq(A, x, rcond=None)
    return x - A @ coef


def pca(x, k=None):
    """Zwraca (składowe w czasie [N,k], wektory [S,k], udział wariancji [S])."""
    xc = x - x.mean(axis=0)
    u, s, vt = np.linalg.svd(xc, full_matrices=False)
    var = s ** 2 / max((s ** 2).sum(), 1e-12)
    k = len(s) if k is None else min(k, len(s))
    return u[:, :k] * s[:k], vt[:k].T, var


def effective_rank(var):
    p = var[var > 0]
    return float(np.exp(-(p * np.log(p)).sum()))


def peak_interp(freqs, p, lo, hi):
    """Maksimum w paśmie [lo,hi] + jakość: stosunek piku do mediany widma w paśmie."""
    m = (freqs >= lo) & (freqs <= hi)
    if m.sum() < 3:
        return np.nan, 0.0
    f, pp = freqs[m], p[m]
    i = int(np.argmax(pp))
    return float(f[i]), float(pp[i] / max(np.median(pp), 1e-12))


def power_delay_profile(csi, sc, n_fft=64, n_up=4):
    """|IFFT|^2 CSI z zerami w pustych podnośnych, wyrównany do piku. Rozdzielczość 1/20 MHz = 50 ns."""
    H = np.zeros((csi.shape[0], n_fft), dtype=complex)
    H[:, (sc % n_fft)] = csi
    h = np.fft.ifft(H, n=n_fft * n_up, axis=1)
    p = np.abs(h) ** 2
    p = np.array([np.roll(r, -np.argmax(r) + n_fft * n_up // 4) for r in p])  # pik na 1/4 okna
    p = p.mean(axis=0)
    dt = 1 / (n_fft * 312.5e3) / n_up
    tau = (np.arange(len(p)) - n_fft * n_up // 4) * dt
    return tau, p / p.max()


def rms_delay_spread(tau, p, floor_db=-15):
    m = p >= 10 ** (floor_db / 10)
    # ogranicz do ciągłego otoczenia piku
    pk = int(np.argmax(p))
    lo = pk
    while lo > 0 and m[lo - 1]:
        lo -= 1
    hi = pk
    while hi < len(p) - 1 and m[hi + 1]:
        hi += 1
    tt, pp = tau[lo:hi + 1], p[lo:hi + 1]
    mean = (tt * pp).sum() / pp.sum()
    return float(np.sqrt(((tt - mean) ** 2 * pp).sum() / pp.sum()))
