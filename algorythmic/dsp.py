"""Przetwarzanie CSI używane przez silnik czasu rzeczywistego."""
import numpy as np
from scipy import signal
from scipy.ndimage import median_filter


def normalized_amp(csi):
    """Amplituda podzielona przez RMS po podnośnych w każdym pakiecie (usuwa skoki AGC i mocy nadajnika)."""
    a = np.abs(csi).astype(np.float64)
    rms = np.sqrt((a ** 2).mean(axis=1, keepdims=True))
    return a / np.maximum(rms, 1e-9)


def hampel(x, k=7, nsig=3.0):
    """Filtr Hampela wzdłuż osi czasu (kolumny = podnośne): impulsy zastępowane medianą."""
    x = np.asarray(x, dtype=np.float64)
    size = (2 * k + 1, 1) if x.ndim == 2 else 2 * k + 1
    med = median_filter(x, size=size, mode="nearest")
    mad = median_filter(np.abs(x - med), size=size, mode="nearest") * 1.4826
    out = x.copy()
    bad = np.abs(x - med) > nsig * np.maximum(mad, 1e-12)
    out[bad] = med[bad]
    return out, bad


def resample(t, x, fs, max_gap=0.25):
    """Interpolacja liniowa na siatkę 1/fs. Zwraca też maskę próbek w lukach > max_gap."""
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


def pca(x, k=None):
    """Zwraca (składowe w czasie [N,k], wektory [S,k], udział wariancji [S])."""
    xc = x - x.mean(axis=0)
    u, s, vt = np.linalg.svd(xc, full_matrices=False)
    var = s ** 2 / max((s ** 2).sum(), 1e-12)
    k = len(s) if k is None else min(k, len(s))
    return u[:, :k] * s[:k], vt[:k].T, var
