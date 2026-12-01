# `dsp.py`: przetwarzanie sygnału

Małe, bezstanowe funkcje numeryczne używane przez [`rt_engine`](rt_engine.md) i `docs/make_figures.py`.
Zależności: `numpy`, `scipy.signal`, `scipy.ndimage`.

| funkcja | wejście → wyjście | po co |
|---|---|---|
| `normalized_amp(csi)` | zespolone CSI `[N pakietów, S podnośnych]` → amplituda `/ RMS` każdego pakietu | usuwa skoki AGC odbiornika i mocy nadajnika; zostaje kształt widma ([wykres 1](../img/01_przetwarzanie_csi.png), panel 3) |
| `hampel(x, k=7, nsig=3.0)` | `[N, S]` (albo wektor) → `(x_filtrowane, maska_impulsów)` | filtr Hampela wzdłuż czasu: próbka odstająca od mediany okna `2k+1` o > `nsig` × 1,4826·MAD jest zastępowana medianą. Silnik używa `k=5` |
| `resample(t, x, fs, max_gap=0.25)` | nierówne czasy pakietów → `(tn, x_na_siatce, maska_luk)` | interpolacja liniowa na siatkę `1/fs` (silnik: 40 Hz); maska oznacza próbki w lukach > `max_gap` |
| `butter_filter(x, fs, lo=None, hi=None, order=4)` | `[N, …]` → przefiltrowane | Butterworth (górno-, dolno- albo pasmowoprzepustowy) w postaci SOS, `sosfiltfilt`, czyli bez przesunięcia fazy. Silnik: górnoprzepustowy 0,5 Hz, rząd 3 |
| `pca(x, k=None)` | `[N, S]` → `(składowe [N,k], wektory [S,k], udział_wariancji [S])` | SVD po odjęciu średniej; silnik bierze 3 składowe do spektrogramu Dopplera |

Przykład (to samo, co robi silnik dla Dopplera):

```python
a, _ = dsp.hampel(dsp.normalized_amp(csi), k=5)
tn, x, _ = dsp.resample(t, a, 40.0, max_gap=0.25)
x = dsp.butter_filter(x, 40.0, lo=0.5, order=3)
pcs, _, var = dsp.pca(x, 3)
```

Uwagi:

- `normalized_amp` dzieli przez `max(RMS, 1e-9)`, więc pakiet zerowy nie powoduje dzielenia przez zero.
- `hampel` używa `median_filter(mode="nearest")`, więc na brzegach okno jest uzupełniane skrajną próbką.
- `butter_filter` z `sosfiltfilt` potrzebuje odpowiednio długiego sygnału (> ~3 × rząd × 2 próbek). Silnik woła go tylko dla
  okien ≥ 3 s.
