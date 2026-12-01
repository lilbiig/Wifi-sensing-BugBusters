"""Cechy CSI liczone IDENTYCZNIE przy treningu (csi_dataset/train_zones) i na żywo (live_map).

Dla każdego łącza i okna czasowego (np. 2 s):
  rel   = amplituda / amplituda_bazowa (pusty pokój)  -> człowiek zmienia rozkład po podnośnych
  shift = średnie |rel - 1|                           -> "ktoś stoi w pobliżu łącza" (też nieruchomo)
  motion= średnie odchylenie std w czasie             -> "ktoś się rusza w pobliżu łącza"
Cechy do modelu: średnia i std `rel` w 13 grupach podnośnych + shift + motion (= 28 na łącze).
Wynik łącza do mapy (RTI): z-score shift/motion względem pustego pokoju.
"""
import numpy as np

GROUP = 4  # uśrednianie sąsiednich podnośnych (mniej cech = lepsza generalizacja przy małej ilości danych)


MIN_PKT_RATE = 6.0  # pkt/s na łącze; okna z mniejszą liczbą pakietów są pomijane


def min_packets(window):
    """Minimalna liczba prawdziwych pakietów łącza w oknie. Poniżej tego interpolacja
    'wymyśla' gładki sygnał, który udaje brak ruchu — takie okno lepiej pominąć."""
    return max(5, int(MIN_PKT_RATE * window))


def resample(t, amp, grid):
    """Interpolacja amplitud [N,S] z nierównych czasów t na siatkę grid."""
    out = np.empty((len(grid), amp.shape[1]), dtype=np.float32)
    for j in range(amp.shape[1]):
        out[:, j] = np.interp(grid, t, amp[:, j])
    return out


def active_mask(amp_all, thresh=0.5):
    return amp_all.mean(axis=0) > thresh


def _groups(x):
    """[..., S] -> [..., ceil(S/GROUP)] średnie grup podnośnych."""
    S = x.shape[-1]
    pad = (-S) % GROUP
    if pad:
        x = np.concatenate([x, np.repeat(x[..., -1:], pad, axis=-1)], axis=-1)
    return x.reshape(*x.shape[:-1], -1, GROUP).mean(axis=-1)


def link_metrics(win, base_mean):
    """win [W,S] (już z maską aktywnych podnośnych), base_mean [S] -> (rel [W,S], shift, motion)."""
    rel = win / (base_mean + 1e-3)
    shift = float(np.mean(np.abs(rel.mean(axis=0) - 1.0)))
    motion = float(np.mean(rel.std(axis=0)))
    return rel, shift, motion


def link_features(win, base_mean):
    rel, shift, motion = link_metrics(win, base_mean)
    return np.concatenate([_groups(rel.mean(axis=0)), _groups(rel.std(axis=0)), [shift, motion]]).astype(np.float32)


def window_features(wins, links, base):
    """wins {link: [W,S]}, base {link: {"mean": [S]}} -> wektor cech (łącza w stałej kolejności)."""
    return np.concatenate([link_features(wins[l], base[l]["mean"]) for l in links])


def calib_stats(metric_list):
    """[(shift, motion), ...] z pustego pokoju -> średnie i odchylenia do z-score."""
    a = np.array(metric_list, dtype=np.float64)
    mu, sd = a.mean(axis=0), a.std(axis=0)
    sd = np.maximum(sd, 1e-3 + 0.05 * np.abs(mu))  # zabezpieczenie przed dzieleniem przez ~0
    return {"shift_mu": mu[0], "shift_sd": sd[0], "motion_mu": mu[1], "motion_sd": sd[1]}


def link_score(shift, motion, cal):
    """Jak bardzo łącze jest zaburzone względem pustego pokoju (0 = jak pusto)."""
    zs = (shift - cal["shift_mu"]) / cal["shift_sd"]
    zm = (motion - cal["motion_mu"]) / cal["motion_sd"]
    return max(0.0, zs) + max(0.0, zm)


# ------------------------------------------------------------------ geometria (RTI)
def link_weight_map(tx, rx, X, Y, width):
    """Waga piksela dla łącza: elipsa wokół linii TX–RX (nadmiar drogi < ~width)."""
    d_link = np.hypot(tx[0] - rx[0], tx[1] - rx[1])
    excess = np.hypot(X - tx[0], Y - tx[1]) + np.hypot(X - rx[0], Y - rx[1]) - d_link
    return np.exp(-(excess / width) ** 2)


def rti_image(scores, geoms, X, Y, width, eps=0.1):
    """Mapa zaburzeń: wyniki łączy rozłożone na ich elipsy, NORMALIZOWANE sumą wag —
    inaczej miejsca, gdzie elipsy się nakładają (np. wspólny odbiornik), zawsze by wygrywały.
    scores {link: float}, geoms {link: ((tx_x,tx_y),(rx_x,rx_y))}."""
    num = np.zeros_like(X, dtype=np.float64)
    den = np.full_like(X, eps, dtype=np.float64)
    for l, s in scores.items():
        if l in geoms:
            w = link_weight_map(*geoms[l], X, Y, width)
            num += s * w
            den += w
    return num / den
