# Analiza algorytmiczna CSI – ESP32, kanał 13 (2.472 GHz)

_Wygenerowane przez `algorythmic/run_analysis.py` (2026-12-01 15:03). Wszystkie liczby poniżej są liczone z surowych CSV; nic nie jest trenowane, poza jednym jawnie opisanym strojeniem progów reguł między pomieszczeniami._

## 0. Dane i układ pomiarowy

* Nadajnik (STA): `20:50:0D:8C:24:B8` – ~50 pakietów/s.
* **rx2** = AP (HT40-, odbiera pakiety STA). **rx1** = sniffer pasywny 20 MHz; słyszy STA rzadziej, a dodatkowo drugiego stałego nadawcę `B0:3F:D3:70:23:9D` (łącze `TX2→rx1`).
* Analizowane łącza: `STA→rx2` (główne), `STA→rx1`, `TX2→rx1`. Pozostali nadawcy na kanale są pomijani.
* Ważne podnośne: rx1 = 51, rx2 = 52 (LLTF 20 MHz; podnośne 0 i 1 w zapisie to śmieci firmware'u, a HT-LTF nie jest zapisywany mimo `len=384`).
* Długość fali λ = 12.13 cm; etykiety wzięte z nazw folderów (nazwy plików są ze starego planu).

| nagranie | aktywność | czas [s] | STA→rx2 | STA→rx1 | TX2→rx1 |
|---|---|---|---|---|---|
| A:1305/pusty | pusty pokój | 9.97 | 500 | 5 | 123 |
| A:1305/stoi | 1 osoba stoi | 9.97 | 500 | 16 | 168 |
| A:1305/siedzi | 1 osoba siedzi | 9.97 | 500 | 12 | 145 |
| A:1305/chodzi | 1 osoba chodzi | 9.98 | 499 | 15 | 177 |
| A:1305/tetno | 1 osoba, podwyższone tętno i oddech | 9.97 | 430 | 187 | 157 |
| A:1305/dwie | 2 osoby idą | 9.98 | 487 | 111 | 136 |
| A:1305/trzy | 3 osoby: siedzi + stoi + chodzi | 9.96 | 483 | 127 | 181 |
| A:1314/pusty | pusty pokój | 9.97 | 476 | 76 | 63 |
| B:1318/pusty | pusty pokój | 9.94 | 451 | 273 | 178 |
| B:1318/stoi | 1 osoba stoi | 9.98 | 446 | 250 | 168 |
| B:1318/siedzi | 1 osoba siedzi | 9.98 | 340 | 214 | 182 |
| B:1318/chodzi | 1 osoba chodzi | 9.96 | 453 | 202 | 144 |
| B:1318/tetno | 1 osoba, podwyższone tętno i oddech | 9.98 | 451 | 211 | 179 |
| B:1318/dwie | 2 osoby idą | 9.98 | 456 | 225 | 148 |
| B:1318/trzy | 3 osoby: siedzi + stoi + chodzi | 9.94 | 441 | 203 | 175 |
| B:1318/wchodzi | 1 stoi, 2 kolejne wchodzą (drzwi otw./zamk. pomiędzy) | 9.96 | 451 | 158 | 145 |
| B:1341/pusty | pusty pokój | 9.98 | 495 | 155 | 196 |
| B:1341/siedzi | 1 osoba siedzi | 9.95 | 493 | 94 | 126 |


Kalibracja: dla każdej sesji punktem odniesienia jest **pierwsza połowa** nagrania `pusty`; druga połowa jest traktowana jak dane testowe pustego pokoju.

## 1. Jakość danych

![01_quality_rates_rssi.png](figures/01_quality_rates_rssi.png)
![02_quality_interarrival.png](figures/02_quality_interarrival.png)

| rec | link | n | rate | loss_pct | iat_med_ms | iat_p95_ms | max_gap_s | rssi_mean | rssi_std | snr_db | ht_share | hampel_outlier_pct | clock_drift_ppm | serial_jitter_ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A:1305/pusty | STA→rx2 | 500 | 50.2 | -0.3 | 19.9 | 26.7 | 0.04 | -76.8 | 0.6 | 19.2 | 0.99 | 4.25 | 51.1 | 1.58 |
| A:1305/pusty | STA→rx1 | 5 | 0.7 | 98.7 | 1711.8 | 3828.8 | 4.12 | -73.0 | 0.0 | 23.0 | 0.0 | 51.76 |  |  |
| A:1305/pusty | TX2→rx1 | 123 | 12.5 |  | 57.2 | 238.5 | 0.49 | -66.5 | 0.5 | 29.5 | 0.0 | 5.64 | -111.3 | 2.98 |
| A:1305/stoi | STA→rx2 | 500 | 50.2 | -0.3 | 19.9 | 29.1 | 0.05 | -76.2 | 1.6 | 19.8 | 0.89 | 4.98 | 10.9 | 2.99 |
| A:1305/stoi | STA→rx1 | 16 | 1.9 | 96.2 | 380.1 | 1619.0 | 2.08 | -76.7 | 0.58 | 19.3 | 0.0 | 20.83 | 186.3 | 1.99 |
| A:1305/stoi | TX2→rx1 | 168 | 17.1 |  | 41.7 | 180.4 | 0.3 | -67.3 | 0.47 | 28.7 | 0.0 | 4.97 | 60.8 | 9.12 |
| A:1305/siedzi | STA→rx2 | 500 | 50.1 | -0.3 | 20.1 | 27.2 | 0.05 | -76.6 | 1.57 | 19.4 | 0.89 | 4.33 | -13.0 | 2.01 |
| A:1305/siedzi | STA→rx1 | 12 | 1.3 | 97.4 | 536.4 | 2540.6 | 3.93 | -73.0 | 0.41 | 23.0 | 0.0 | 27.78 | -30.4 | 1.81 |
| A:1305/siedzi | TX2→rx1 | 145 | 14.9 |  | 50.5 | 176.6 | 0.5 | -66.8 | 0.41 | 29.2 | 0.0 | 4.57 | 172.4 | 8.12 |
| A:1305/chodzi | STA→rx2 | 499 | 50.1 | -0.1 | 20.0 | 31.5 | 0.05 | -76.2 | 1.55 | 19.8 | 0.93 | 4.22 | 49.7 | 3.12 |
| A:1305/chodzi | STA→rx1 | 15 | 1.8 | 96.3 | 439.2 | 1879.4 | 3.27 | -75.8 | 1.51 | 20.2 | 0.0 | 24.84 | -52.5 | 2.45 |
| A:1305/chodzi | TX2→rx1 | 177 | 17.8 |  | 45.2 | 153.6 | 0.22 | -67.0 | 0.64 | 29.0 | 0.0 | 4.93 | 30.0 | 2.71 |
| A:1305/tetno | STA→rx2 | 430 | 43.1 | 13.8 | 20.6 | 44.0 | 0.1 | -82.1 | 2.38 | 13.9 | 0.74 | 4.11 | 76.2 | 3.17 |
| A:1305/tetno | STA→rx1 | 187 | 18.8 | 62.4 | 36.1 | 173.4 | 0.29 | -76.1 | 0.68 | 19.9 | 0.0 | 5.04 | -65.3 | 3.23 |
| A:1305/tetno | TX2→rx1 | 157 | 15.8 |  | 43.5 | 183.8 | 0.31 | -67.7 | 0.54 | 28.3 | 0.0 | 5.2 | 73.8 | 4.39 |
| A:1305/dwie | STA→rx2 | 487 | 48.8 | 2.4 | 19.9 | 34.5 | 0.06 | -79.5 | 2.62 | 16.5 | 0.76 | 3.85 | 37.9 | 2.66 |
| A:1305/dwie | STA→rx1 | 111 | 11.8 | 76.4 | 55.3 | 234.7 | 0.62 | -74.9 | 2.52 | 21.1 | 0.0 | 6.78 | -9.4 | 2.61 |
| A:1305/dwie | TX2→rx1 | 136 | 14.1 |  | 54.7 | 215.4 | 0.42 | -67.2 | 0.8 | 28.8 | 0.0 | 5.05 | 117.6 | 3.2 |
| A:1305/trzy | STA→rx2 | 483 | 48.5 | 3.0 | 20.0 | 34.2 | 0.08 | -80.5 | 2.88 | 15.5 | 0.68 | 3.63 | -7.7 | 3.14 |
| A:1305/trzy | STA→rx1 | 127 | 13.1 | 73.9 | 54.5 | 251.7 | 0.33 | -73.2 | 1.62 | 22.8 | 0.0 | 6.28 | -13.7 | 2.04 |
| A:1305/trzy | TX2→rx1 | 181 | 18.2 |  | 40.2 | 151.6 | 0.31 | -67.6 | 0.68 | 28.4 | 0.0 | 5.19 | -29.9 | 5.04 |
| A:1314/pusty | STA→rx2 | 476 | 47.8 | 4.4 | 20.2 | 35.8 | 0.05 | -73.0 | 1.94 | 23.0 | 0.87 | 4.5 | 59.7 | 1.76 |
| A:1314/pusty | STA→rx1 | 76 | 8.0 | 84.1 | 95.7 | 376.1 | 0.81 | -70.1 | 0.64 | 25.9 | 0.0 | 12.1 | -339.2 | 4.89 |
| A:1314/pusty | TX2→rx1 | 63 | 6.5 |  | 108.7 | 455.7 | 0.66 | -56.1 | 0.38 | 39.9 | 0.0 | 8.31 | -82.5 | 2.1 |
| B:1318/pusty | STA→rx2 | 451 | 45.4 | 9.2 | 17.5 | 55.2 | 0.2 | -80.5 | 2.33 | 15.5 | 0.59 | 4.62 | 172.6 | 3.61 |
| B:1318/pusty | STA→rx1 | 273 | 27.5 | 45.0 | 21.4 | 103.6 | 0.32 | -71.0 | 0.55 | 25.0 | 0.0 | 5.29 | -119.8 | 3.23 |
| B:1318/pusty | TX2→rx1 | 178 | 18.3 |  | 39.1 | 163.8 | 0.35 | -83.6 | 0.63 | 12.4 | 0.0 | 4.88 | -86.6 | 4.44 |
| B:1318/stoi | STA→rx2 | 446 | 44.8 | 10.4 | 18.1 | 62.4 | 0.12 | -81.0 | 1.5 | 15.0 | 0.68 | 4.42 | -190.3 | 7.06 |
| B:1318/stoi | STA→rx1 | 250 | 25.6 | 48.8 | 22.7 | 132.9 | 0.2 | -71.5 | 0.68 | 24.5 | 0.0 | 5.07 | -116.6 | 3.71 |
| B:1318/stoi | TX2→rx1 | 168 | 16.9 |  | 45.7 | 175.6 | 0.29 | -84.8 | 1.87 | 11.2 | 0.0 | 5.12 | -56.9 | 3.04 |
| B:1318/siedzi | STA→rx2 | 340 | 34.1 | 31.8 | 14.0 | 96.5 | 0.41 | -84.3 | 2.31 | 11.7 | 0.57 | 4.36 | 442.8 | 9.25 |
| B:1318/siedzi | STA→rx1 | 214 | 21.5 | 57.1 | 21.8 | 171.7 | 0.43 | -72.8 | 0.48 | 23.2 | 0.0 | 4.96 | 146.5 | 4.26 |
| B:1318/siedzi | TX2→rx1 | 182 | 18.4 |  | 31.8 | 167.8 | 0.44 | -85.7 | 0.65 | 10.3 | 0.0 | 4.75 | 109.7 | 3.55 |
| B:1318/chodzi | STA→rx2 | 453 | 45.6 | 8.8 | 16.2 | 63.6 | 0.21 | -81.3 | 2.18 | 14.7 | 0.75 | 3.93 | -282.9 | 5.11 |
| B:1318/chodzi | STA→rx1 | 202 | 20.3 | 59.4 | 27.5 | 156.9 | 0.4 | -73.2 | 1.29 | 22.8 | 0.0 | 4.31 | 50.2 | 3.24 |
| B:1318/chodzi | TX2→rx1 | 144 | 14.5 |  | 38.3 | 205.8 | 0.74 | -85.6 | 1.33 | 10.4 | 0.0 | 5.23 | 141.1 | 3.58 |
| B:1318/tetno | STA→rx2 | 451 | 45.2 | 9.6 | 18.8 | 55.7 | 0.1 | -81.3 | 1.78 | 14.7 | 0.72 | 4.52 | 139.6 | 2.74 |
| B:1318/tetno | STA→rx1 | 211 | 21.2 | 57.7 | 33.2 | 142.1 | 0.29 | -73.3 | 0.81 | 22.7 | 0.0 | 5.32 | 123.6 | 4.82 |
| B:1318/tetno | TX2→rx1 | 179 | 18.0 |  | 34.4 | 173.5 | 0.38 | -83.2 | 2.26 | 12.8 | 0.0 | 5.63 | 94.2 | 3.63 |
| B:1318/dwie | STA→rx2 | 456 | 45.7 | 8.6 | 19.0 | 59.4 | 0.3 | -81.2 | 2.0 | 14.8 | 0.77 | 4.15 | -612.7 | 6.41 |
| B:1318/dwie | STA→rx1 | 225 | 22.6 | 54.9 | 25.9 | 149.6 | 0.25 | -74.0 | 1.78 | 22.0 | 0.0 | 4.89 | -58.0 | 5.01 |
| B:1318/dwie | TX2→rx1 | 148 | 14.9 |  | 40.0 | 214.5 | 0.4 | -83.4 | 2.06 | 12.6 | 0.0 | 5.88 | -94.3 | 9.61 |
| B:1318/trzy | STA→rx2 | 441 | 44.7 | 10.5 | 15.8 | 74.4 | 0.2 | -82.9 | 2.51 | 13.1 | 0.74 | 3.97 | 214.6 | 7.4 |
| B:1318/trzy | STA→rx1 | 203 | 20.7 | 58.6 | 26.6 | 172.7 | 0.33 | -74.2 | 1.26 | 21.8 | 0.0 | 5.34 | 162.4 | 3.61 |
| B:1318/trzy | TX2→rx1 | 175 | 17.8 |  | 31.5 | 186.1 | 0.48 | -82.9 | 2.08 | 13.1 | 0.0 | 4.75 | 37.6 | 17.79 |
| B:1318/wchodzi | STA→rx2 | 451 | 45.3 | 9.5 | 19.9 | 51.2 | 0.12 | -80.2 | 2.09 | 15.8 | 0.82 | 4.4 | 108.6 | 3.68 |
| B:1318/wchodzi | STA→rx1 | 158 | 15.9 | 68.2 | 40.3 | 193.0 | 0.39 | -72.0 | 0.7 | 24.0 | 0.0 | 5.92 | 11.3 | 3.43 |
| B:1318/wchodzi | TX2→rx1 | 145 | 15.0 |  | 43.1 | 192.4 | 0.53 | -81.0 | 1.74 | 15.0 | 0.0 | 4.94 | 106.6 | 2.02 |
| B:1341/pusty | STA→rx2 | 495 | 49.7 | 0.7 | 18.9 | 42.2 | 0.11 | -79.1 | 1.44 | 16.9 | 0.78 | 4.06 | 31.8 | 2.42 |
| B:1341/pusty | STA→rx1 | 155 | 15.6 | 68.8 | 45.6 | 194.1 | 0.34 | -74.8 | 0.41 | 21.2 | 0.0 | 6.68 | -104.1 | 2.43 |
| B:1341/pusty | TX2→rx1 | 196 | 19.8 |  | 32.8 | 155.3 | 0.33 | -70.0 | 0.46 | 26.0 | 0.0 | 6.2 | 165.0 | 2.51 |
| B:1341/siedzi | STA→rx2 | 493 | 49.6 | 0.9 | 19.4 | 41.5 | 0.1 | -78.7 | 1.21 | 17.3 | 0.86 | 4.12 | 130.4 | 3.2 |
| B:1341/siedzi | STA→rx1 | 94 | 9.5 | 81.0 | 74.8 | 302.0 | 0.6 | -74.8 | 0.49 | 21.2 | 0.0 | 6.93 | 22.0 | 2.68 |
| B:1341/siedzi | TX2→rx1 | 126 | 13.1 |  | 50.9 | 248.5 | 0.31 | -71.0 | 0.66 | 25.0 | 0.0 | 7.95 | -419.6 | 8.31 |


* `TX2→rx1`: mediana odstępu 41.8 ms, 25% odstępów ≈ wielokrotność 102.4 ms (interwał beaconu) → to beacony punktu dostępowego.

* Korelacja średnich profili ramek HT i legacy na `STA→rx2`: 0.9898 (≈1 → to ten sam kanał, można je łączyć).

* Te same pakiety STA odebrane przez oba odbiorniki (|Δt|<3 ms): A:1305/pusty: 4/5, A:1305/stoi: 12/16, A:1305/siedzi: 8/12, A:1305/chodzi: 9/15, A:1305/tetno: 122/187, A:1305/dwie: 83/111, A:1305/trzy: 103/127, A:1314/pusty: 61/76, B:1318/pusty: 219/273, B:1318/stoi: 183/250, B:1318/siedzi: 166/214, B:1318/chodzi: 154/202, B:1318/tetno: 165/211, B:1318/dwie: 160/225, B:1318/trzy: 159/203, B:1318/wchodzi: 113/158, B:1341/pusty: 124/155, B:1341/siedzi: 75/94

* Obcy nadawcy (pominięci): rx1:1C:8F:57:3B:5F:B8=664, rx1:B0:3F:D3:70:AD:41=310, rx1:C0:35:32:90:26:C9=6, rx2:F4:4E:B4:D9:CD:33=3, rx2:C0:35:32:90:26:C9=2

## 2. Odcisk kanału i pomieszczenia

* `STA→rx2`: średnia korelacja profili – ta sama sesja 0.9622, to samo pomieszczenie/inna sesja 0.5637, inne pomieszczenie -0.7034.

* `TX2→rx1`: średnia korelacja profili – ta sama sesja 0.795, to samo pomieszczenie/inna sesja 0.3106, inne pomieszczenie 0.3585.

* RMS delay spread (pusty pokój, `STA→rx2`): A:1305/pusty: 43.9 ns, A:1314/pusty: 28.4 ns, B:1318/pusty: 46.9 ns, B:1341/pusty: 14.1 ns (pasmo 20 MHz → rozdzielczość ~50 ns, wartości są górnym oszacowaniem).

![03_fingerprint_corr_STA_rx2.png](figures/03_fingerprint_corr_STA_rx2.png)
![03_fingerprint_corr_TX2_rx1.png](figures/03_fingerprint_corr_TX2_rx1.png)
![04_empty_profiles_pdp.png](figures/04_empty_profiles_pdp.png)

## 3. Ruch (wariancja CSI)

Wskaźnik ruchu = średni po podnośnych współczynnik zmienności znormalizowanej (AGC-niezależnej) amplitudy w oknie 1 s; `motion_ratio` = mediana / mediana pustego pokoju tej samej sesji.


| rec | activity | rate | mi_median | motion_ratio | motion_ratio_p90 | phase_motion_median | rssi_std |
|---|---|---|---|---|---|---|---|
| A:1305/pusty | pusty | 50.2 | 0.0816 | 0.994 | 1.12 | 0.1218 | 0.68 |
| A:1305/stoi | stoi | 50.2 | 0.084 | 1.024 | 1.117 | 0.1933 | 1.594 |
| A:1305/siedzi | siedzi | 50.1 | 0.0745 | 0.908 | 1.01 | 0.1018 | 1.527 |
| A:1305/chodzi | chodzi | 50.1 | 0.0849 | 1.035 | 1.2 | 0.1122 | 1.508 |
| A:1305/tetno | tetno | 43.1 | 0.1533 | 1.869 | 2.737 | 0.248 | 2.413 |
| A:1305/dwie | dwie | 48.8 | 0.1738 | 2.118 | 2.676 | 0.2712 | 2.586 |
| A:1305/trzy | trzy | 48.5 | 0.191 | 2.328 | 2.833 | 0.3103 | 2.897 |
| A:1314/pusty | pusty | 47.8 | 0.0498 | 1.003 | 1.054 | 0.0726 | 1.687 |
| B:1318/pusty | pusty | 45.4 | 0.1435 | 1.001 | 1.074 | 0.3289 | 2.266 |
| B:1318/stoi | stoi | 44.8 | 0.143 | 0.997 | 1.05 | 0.213 | 1.491 |
| B:1318/siedzi | siedzi | 34.1 | 0.175 | 1.22 | 1.29 | 0.2656 | 2.346 |
| B:1318/chodzi | chodzi | 45.6 | 0.1843 | 1.285 | 1.525 | 0.2865 | 2.208 |
| B:1318/tetno | tetno | 45.2 | 0.1304 | 0.909 | 1.176 | 0.1732 | 1.788 |
| B:1318/dwie | dwie | 45.7 | 0.1883 | 1.313 | 1.563 | 0.2319 | 2.008 |
| B:1318/trzy | trzy | 44.7 | 0.2127 | 1.483 | 1.695 | 0.3642 | 2.588 |
| B:1318/wchodzi | wchodzi | 45.3 | 0.1475 | 1.028 | 1.433 | 0.2204 | 2.12 |
| B:1341/pusty | pusty | 49.7 | 0.083 | 0.968 | 0.993 | 0.1053 | 1.469 |
| B:1341/siedzi | siedzi | 49.6 | 0.0866 | 1.01 | 1.046 | 0.1107 | 1.215 |


Pozostałe łącza:


| rec | link | rate | motion_ratio | motion_ratio_p90 | rssi_std |
|---|---|---|---|---|---|
| A:1305/pusty | TX2→rx1 | 12.5 | 0.934 | 1.021 | 0.499 |
| A:1305/stoi | TX2→rx1 | 17.1 | 1.154 | 1.266 | 0.47 |
| A:1305/siedzi | TX2→rx1 | 14.9 | 1.086 | 1.209 | 0.406 |
| A:1305/chodzi | TX2→rx1 | 17.8 | 1.45 | 1.627 | 0.632 |
| A:1305/tetno | STA→rx1 | 18.8 |  |  | 0.687 |
| A:1305/tetno | TX2→rx1 | 15.8 | 1.183 | 1.376 | 0.542 |
| A:1305/dwie | STA→rx1 | 11.8 |  |  | 2.351 |
| A:1305/dwie | TX2→rx1 | 14.1 | 1.71 | 2.203 | 0.792 |
| A:1305/trzy | STA→rx1 | 13.1 |  |  | 1.374 |
| A:1305/trzy | TX2→rx1 | 18.2 | 1.516 | 1.73 | 0.671 |
| A:1314/pusty | STA→rx1 | 8.0 | 0.855 | 0.901 | 0.577 |
| A:1314/pusty | TX2→rx1 | 6.5 | 1.08 | 1.192 | 0.287 |
| B:1318/pusty | STA→rx1 | 27.5 | 0.979 | 1.038 | 0.58 |
| B:1318/pusty | TX2→rx1 | 18.3 | 0.89 | 0.961 | 0.627 |
| B:1318/stoi | STA→rx1 | 25.6 | 1.053 | 1.186 | 0.694 |
| B:1318/stoi | TX2→rx1 | 16.9 | 1.418 | 1.648 | 1.815 |
| B:1318/siedzi | STA→rx1 | 21.5 | 1.117 | 1.149 | 0.459 |
| B:1318/siedzi | TX2→rx1 | 18.4 | 1.259 | 1.358 | 0.664 |
| B:1318/chodzi | STA→rx1 | 20.3 | 2.252 | 2.875 | 1.311 |
| B:1318/chodzi | TX2→rx1 | 14.5 | 1.4 | 1.719 | 1.278 |
| B:1318/tetno | STA→rx1 | 21.2 | 1.338 | 1.944 | 0.795 |
| B:1318/tetno | TX2→rx1 | 18.0 | 1.468 | 2.375 | 2.225 |
| B:1318/dwie | STA→rx1 | 22.6 | 3.131 | 4.312 | 1.797 |
| B:1318/dwie | TX2→rx1 | 14.9 | 1.751 | 2.556 | 2.086 |
| B:1318/trzy | STA→rx1 | 20.7 | 1.96 | 3.101 | 1.329 |
| B:1318/trzy | TX2→rx1 | 17.8 | 1.401 | 1.823 | 1.765 |
| B:1318/wchodzi | STA→rx1 | 15.9 | 1.47 | 1.62 | 0.696 |
| B:1318/wchodzi | TX2→rx1 | 15.0 | 1.515 | 1.988 | 1.71 |
| B:1341/pusty | STA→rx1 | 15.6 | 0.902 | 1.132 | 0.401 |
| B:1341/pusty | TX2→rx1 | 19.8 | 1.052 | 1.185 | 0.281 |
| B:1341/siedzi | STA→rx1 | 9.5 | 0.837 | 0.953 | 0.455 |
| B:1341/siedzi | TX2→rx1 | 13.1 | 1.02 | 1.441 | 0.702 |

![05_motion_timeseries.png](figures/05_motion_timeseries.png)
![06_motion_ratio_bars.png](figures/06_motion_ratio_bars.png)

## 4. Obecność bez ruchu i postawa

`dev_ratio` = mediana (1 − korelacja profilu okna 2 s z profilem pustego pokoju) / p95 tej wielkości w samym pustym pokoju. >1 oznacza, że statyczny kształt kanału jest inny niż bez ludzi.


| rec | link | activity | dev_median | dev_ratio | profile_delta_db |
|---|---|---|---|---|---|
| A:1305/pusty | STA→rx2 | pusty | 0.00069 | 2.49 | 0.121 |
| A:1305/pusty | TX2→rx1 | pusty | 0.00311 | 1.52 | 0.058 |
| A:1305/stoi | STA→rx2 | stoi | 0.0132 | 47.37 | 0.58 |
| A:1305/stoi | TX2→rx1 | stoi | 0.08455 | 41.27 | 0.342 |
| A:1305/siedzi | STA→rx2 | siedzi | 0.00993 | 35.61 | 0.917 |
| A:1305/siedzi | TX2→rx1 | siedzi | 0.007 | 3.42 | 0.126 |
| A:1305/chodzi | STA→rx2 | chodzi | 0.00589 | 21.12 | 0.605 |
| A:1305/chodzi | TX2→rx1 | chodzi | 0.02065 | 10.08 | 0.261 |
| A:1305/tetno | STA→rx2 | tetno | 0.03798 | 136.25 | 1.37 |
| A:1305/tetno | TX2→rx1 | tetno | 0.06149 | 30.02 | 0.432 |
| A:1305/dwie | STA→rx2 | dwie | 0.00283 | 10.14 | 0.94 |
| A:1305/dwie | TX2→rx1 | dwie | 0.04299 | 20.98 | 0.303 |
| A:1305/trzy | STA→rx2 | trzy | 0.00699 | 25.09 | 1.348 |
| A:1305/trzy | TX2→rx1 | trzy | 0.07861 | 38.37 | 0.359 |
| A:1314/pusty | STA→rx2 | pusty | 0.00267 | 3.24 | 0.116 |
| A:1314/pusty | TX2→rx1 | pusty | 0.00655 | 2.37 | 0.064 |
| B:1318/pusty | STA→rx2 | pusty | 0.00066 | 1.98 | 0.302 |
| B:1318/pusty | TX2→rx1 | pusty | 0.01312 | 7.12 | 0.485 |
| B:1318/stoi | STA→rx2 | stoi | 0.01596 | 48.09 | 1.461 |
| B:1318/stoi | TX2→rx1 | stoi | 0.48242 | 261.81 | 2.506 |
| B:1318/siedzi | STA→rx2 | siedzi | 0.06469 | 194.86 | 2.29 |
| B:1318/siedzi | TX2→rx1 | siedzi | 0.14417 | 78.24 | 1.785 |
| B:1318/chodzi | STA→rx2 | chodzi | 0.0228 | 68.69 | 2.227 |
| B:1318/chodzi | TX2→rx1 | chodzi | 0.06066 | 32.92 | 1.115 |
| B:1318/tetno | STA→rx2 | tetno | 0.07772 | 234.11 | 2.714 |
| B:1318/tetno | TX2→rx1 | tetno | 0.36323 | 197.12 | 1.938 |
| B:1318/dwie | STA→rx2 | dwie | 0.04068 | 122.54 | 3.012 |
| B:1318/dwie | TX2→rx1 | dwie | 0.03591 | 19.49 | 0.71 |
| B:1318/trzy | STA→rx2 | trzy | 0.04859 | 146.37 | 2.827 |
| B:1318/trzy | TX2→rx1 | trzy | 0.26176 | 142.06 | 2.711 |
| B:1318/wchodzi | STA→rx2 | wchodzi | 0.03276 | 98.68 | 2.436 |
| B:1318/wchodzi | TX2→rx1 | wchodzi | 0.384 | 208.4 | 1.938 |
| B:1341/pusty | STA→rx2 | pusty | 0.02248 | 1.56 | 0.132 |
| B:1341/pusty | TX2→rx1 | pusty | 0.00641 | 1.39 | 0.08 |
| B:1341/siedzi | STA→rx2 | siedzi | 0.60389 | 41.83 | 1.45 |
| B:1341/siedzi | TX2→rx1 | siedzi | 0.08002 | 17.28 | 0.51 |


Odmienność profili par aktywności statycznych (ta sama sesja, `STA→rx2`):


| room | session | a | b | dissimilarity |
|---|---|---|---|---|
| A | 20261201_1305 | pusty | stoi | 0.01101 |
| A | 20261201_1305 | pusty | siedzi | 0.00799 |
| A | 20261201_1305 | pusty | tetno | 0.02178 |
| A | 20261201_1305 | stoi | siedzi | 0.006 |
| A | 20261201_1305 | stoi | tetno | 0.06014 |
| A | 20261201_1305 | siedzi | tetno | 0.04059 |
| B | 20261201_1318 | pusty | stoi | 0.01459 |
| B | 20261201_1318 | pusty | siedzi | 0.0581 |
| B | 20261201_1318 | pusty | tetno | 0.06423 |
| B | 20261201_1318 | stoi | siedzi | 0.02989 |
| B | 20261201_1318 | stoi | tetno | 0.04774 |
| B | 20261201_1318 | siedzi | tetno | 0.04851 |
| B | 20261201_1341 | pusty | siedzi | 0.5681 |

![07_static_profile_change.png](figures/07_static_profile_change.png)

## 5. Oddech i tętno

PCA na podnośnych o największej mocy w paśmie oddechowym, periodogram Lomba-Scargle'a na nierównych próbkach, druga miara z autokorelacji. Tętno: pasmo 0.8–2.2 Hz po odcięciu oddechu i jego harmonicznych. `breath_quality` = pik / mediana widma; `vs_empty` porównuje z tą samą miarą w pustym pokoju (pusty pokój też daje jakiś pik – to poziom szumu metody). Przy 10 s nagrania rozdzielczość to ~6–7 /min.


| rec | link | activity | breath_bpm | breath_bpm_autocorr | breath_quality | breath_quality_vs_empty | heart_bpm | heart_quality | motion_ratio | reliable |
|---|---|---|---|---|---|---|---|---|---|---|
| A:1305/pusty | STA→rx2 | pusty | 6.3 | 10.3 | 10.6 | 1.0 | 77.0 | 6.0 | 0.994 | False |
| A:1305/stoi | STA→rx2 | stoi | 28.2 | 14.1 | 14.7 | 1.39 | 64.0 | 13.7 | 1.024 | True |
| A:1305/stoi | TX2→rx1 | stoi | 39.0 | 18.5 | 3.6 |  | 73.0 | 8.4 | 1.154 | True |
| A:1305/siedzi | STA→rx2 | siedzi | 10.5 | 11.5 | 27.9 | 2.63 | 60.0 | 5.5 | 0.908 | True |
| A:1305/chodzi | STA→rx2 | chodzi | 29.4 | 32.4 | 3.5 | 0.33 | 65.0 | 21.1 | 1.035 | False |
| A:1305/chodzi | TX2→rx1 | chodzi | 7.5 | 10.6 | 9.7 |  | 77.0 | 7.0 | 1.45 | False |
| A:1305/tetno | STA→rx2 | tetno | 9.0 |  | 23.3 | 2.2 | 74.0 | 3.8 | 1.869 | True |
| A:1305/tetno | STA→rx1 | tetno | 14.6 | 9.8 | 9.5 |  | 68.0 | 9.3 |  | True |
| A:1305/tetno | TX2→rx1 | tetno | 10.0 | 10.2 | 4.3 |  | 81.0 | 20.6 | 1.183 | True |
| A:1305/dwie | STA→rx2 | dwie | 40.7 | 9.8 | 5.0 | 0.47 | 68.0 | 7.0 | 2.118 | False |
| A:1305/trzy | STA→rx2 | trzy | 26.2 | 27.9 | 4.8 | 0.46 | 63.0 | 24.2 | 2.328 | False |
| A:1305/trzy | TX2→rx1 | trzy | 36.6 | 37.5 | 5.5 |  | 78.0 | 5.9 | 1.516 | False |
| A:1314/pusty | STA→rx2 | pusty | 8.7 | 18.8 | 4.1 | 1.0 | 72.0 | 5.9 | 1.003 | False |
| B:1318/pusty | STA→rx2 | pusty | 24.0 | 26.1 | 10.8 | 1.0 | 68.0 | 12.9 | 1.001 | False |
| B:1318/pusty | STA→rx1 | pusty | 23.5 | 25.5 | 5.7 | 1.0 | 77.0 | 5.2 | 0.979 | False |
| B:1318/pusty | TX2→rx1 | pusty | 21.3 | 23.1 | 5.2 | 1.0 | 80.0 | 14.9 | 0.89 | False |
| B:1318/stoi | STA→rx2 | stoi | 13.4 | 15.4 | 5.2 | 0.48 | 60.0 | 7.0 | 0.997 | True |
| B:1318/stoi | STA→rx1 | stoi | 10.0 | 10.4 | 16.4 | 2.89 | 63.0 | 7.8 | 1.053 | True |
| B:1318/stoi | TX2→rx1 | stoi | 11.2 | 9.6 | 4.7 | 0.9 | 76.0 | 11.4 | 1.418 | True |
| B:1318/siedzi | STA→rx2 | siedzi | 15.4 | 30.0 | 4.6 | 0.43 | 73.0 | 11.4 | 1.22 | True |
| B:1318/siedzi | STA→rx1 | siedzi | 19.3 | 19.7 | 14.3 | 2.52 | 68.0 | 18.1 | 1.117 | True |
| B:1318/siedzi | TX2→rx1 | siedzi | 20.3 | 20.3 | 12.6 | 2.44 | 74.0 | 6.5 | 1.259 | True |
| B:1318/chodzi | STA→rx2 | chodzi | 18.1 | 18.8 | 8.2 | 0.75 | 68.0 | 13.9 | 1.285 | False |
| B:1318/chodzi | STA→rx1 | chodzi | 10.0 | 10.5 | 9.5 | 1.67 | 67.0 | 11.6 | 2.252 | False |
| B:1318/tetno | STA→rx2 | tetno | 18.1 | 17.6 | 11.0 | 1.01 | 76.0 | 3.8 | 0.909 | True |
| B:1318/tetno | STA→rx1 | tetno | 8.7 | 16.9 | 6.3 | 1.11 | 84.0 | 3.9 | 1.338 | True |
| B:1318/tetno | TX2→rx1 | tetno | 6.3 | 17.9 | 12.2 | 2.36 | 54.0 | 9.6 | 1.468 | True |
| B:1318/dwie | STA→rx2 | dwie | 7.3 | 12.0 | 5.2 | 0.48 | 81.0 | 16.9 | 1.313 | False |
| B:1318/dwie | STA→rx1 | dwie | 10.2 | 9.4 | 9.5 | 1.67 | 52.0 | 30.4 | 3.131 | False |
| B:1318/trzy | STA→rx2 | trzy | 13.2 | 12.4 | 7.4 | 0.68 | 105.0 | 8.9 | 1.483 | False |
| B:1318/trzy | STA→rx1 | trzy | 23.8 | 24.0 | 3.3 | 0.58 | 62.0 | 9.7 | 1.96 | False |
| B:1318/trzy | TX2→rx1 | trzy | 8.5 |  | 9.9 | 1.92 | 84.0 | 6.1 | 1.401 | False |
| B:1318/wchodzi | STA→rx2 | wchodzi | 11.0 | 12.5 | 5.0 | 0.46 | 59.0 | 7.8 | 1.028 | False |
| B:1318/wchodzi | STA→rx1 | wchodzi | 15.4 | 19.4 | 10.1 | 1.77 | 82.0 | 11.0 | 1.47 | False |
| B:1341/pusty | STA→rx2 | pusty | 15.6 | 9.6 | 11.5 | 1.0 | 116.0 | 14.8 | 0.968 | False |
| B:1341/pusty | STA→rx1 | pusty | 10.5 | 12.1 | 7.5 | 1.0 | 65.0 | 5.3 | 0.902 | False |
| B:1341/pusty | TX2→rx1 | pusty | 27.9 | 14.0 | 3.5 | 1.0 | 108.0 | 4.8 | 1.052 | False |
| B:1341/siedzi | STA→rx2 | siedzi | 20.1 | 20.3 | 11.0 | 0.96 | 70.0 | 8.5 | 1.01 | True |

![08_vital_signs.png](figures/08_vital_signs.png)

## 6. Doppler, prędkość i kadencja chodu

Spektrogram 3 pierwszych składowych PCA (filtr górnoprzepustowy 0.5 Hz, siatka 40 Hz). Częstotliwość f odpowiada szybkości zmiany długości ścieżki odbitej v = f·λ (12.1 cm/Hz); prędkość ciała jest rzędu połowy tej wartości (zależnie od geometrii). `f85` = częstotliwość poniżej której jest 85% energii.


| rec | activity | active_fraction | energy_ratio | f85_hz_active | path_speed_mps | path_speed_p90_mps | cadence_steps_per_min | signal_subspace_dim | pc1_share |
|---|---|---|---|---|---|---|---|---|---|
| A:1305/pusty | pusty | 0.0 | 1.0 |  |  |  |  | 0 | 0.085 |
| A:1305/stoi | stoi | 0.02 | 1.13 | 5.62 | 0.68 | 0.74 |  | 1 | 0.158 |
| A:1305/siedzi | siedzi | 0.02 | 1.13 | 3.75 | 0.45 | 0.58 |  | 1 | 0.167 |
| A:1305/chodzi | chodzi | 0.05 | 2.46 | 5.0 | 0.61 | 0.88 |  | 1 | 0.222 |
| A:1305/tetno | tetno | 0.67 | 4.38 | 15.0 | 1.82 | 2.12 | 47.0 | 3 | 0.135 |
| A:1305/dwie | dwie | 0.92 | 7.19 | 11.25 | 1.36 | 1.74 | 37.0 | 4 | 0.333 |
| A:1305/trzy | trzy | 0.96 | 10.14 | 11.25 | 1.36 | 1.82 | 49.0 | 3 | 0.26 |
| A:1314/pusty | pusty | 0.0 | 1.0 |  |  |  |  | 0 | 0.244 |
| B:1318/pusty | pusty | 0.0 | 1.0 |  |  |  |  | 0 | 0.081 |
| B:1318/stoi | stoi | 0.02 | 1.77 | 11.25 | 1.36 | 1.49 |  | 1 | 0.152 |
| B:1318/siedzi | siedzi | 0.05 | 2.17 | 8.75 | 1.06 | 1.15 |  | 2 | 0.112 |
| B:1318/chodzi | chodzi | 0.65 | 4.77 | 7.5 | 0.91 | 1.52 | 53.0 | 3 | 0.278 |
| B:1318/tetno | tetno | 0.15 | 1.88 | 5.0 | 0.61 | 1.23 |  | 2 | 0.148 |
| B:1318/dwie | dwie | 0.99 | 9.87 | 8.75 | 1.06 | 1.52 | 45.0 | 5 | 0.425 |
| B:1318/trzy | trzy | 0.79 | 7.32 | 6.25 | 0.76 | 1.21 | 42.0 | 5 | 0.31 |
| B:1318/wchodzi | wchodzi | 0.74 | 5.57 | 7.5 | 0.91 | 1.21 | 68.0 | 4 | 0.284 |
| B:1341/pusty | pusty | 0.0 | 1.0 |  |  |  |  | 0 | 0.233 |
| B:1341/siedzi | siedzi | 0.0 | 0.89 |  |  |  |  | 0 | 0.229 |

![09_doppler_roomA.png](figures/09_doppler_roomA.png)
![09_doppler_roomB.png](figures/09_doppler_roomB.png)

## 7. Liczba osób

`moving_equiv_vs_1walker` = log(ruch) / log(ruch jednej chodzącej osoby w tym samym pomieszczeniu). `signal_subspace_dim` = liczba wartości własnych kowariancji CSI większych niż największa w pustym pokoju.


| rec | activity | true_people | true_moving | motion_ratio | active_fraction | f85_hz_active | signal_subspace_dim | moving_equiv_vs_1walker |
|---|---|---|---|---|---|---|---|---|
| A:1305/pusty | pusty | 0 | 0 | 0.994 | 0.0 |  | 0 |  |
| A:1305/stoi | stoi | 1 | 0 | 1.024 | 0.02 | 5.62 | 1 | 0.69 |
| A:1305/siedzi | siedzi | 1 | 0 | 0.908 | 0.02 | 3.75 | 1 |  |
| A:1305/chodzi | chodzi | 1 | 1 | 1.035 | 0.05 | 5.0 | 1 | 1.0 |
| A:1305/tetno | tetno | 1 | 0 | 1.869 | 0.67 | 15.0 | 3 | 18.18 |
| A:1305/dwie | dwie | 2 | 2 | 2.118 | 0.92 | 11.25 | 4 | 21.82 |
| A:1305/trzy | trzy | 3 | 1 | 2.328 | 0.96 | 11.25 | 3 | 24.56 |
| A:1314/pusty | pusty | 0 | 0 | 1.003 | 0.0 |  | 0 | 0.09 |
| B:1318/pusty | pusty | 0 | 0 | 1.001 | 0.0 |  | 0 | 0.0 |
| B:1318/stoi | stoi | 1 | 0 | 0.997 | 0.02 | 11.25 | 1 |  |
| B:1318/siedzi | siedzi | 1 | 0 | 1.22 | 0.05 | 8.75 | 2 | 0.79 |
| B:1318/chodzi | chodzi | 1 | 1 | 1.285 | 0.65 | 7.5 | 3 | 1.0 |
| B:1318/tetno | tetno | 1 | 0 | 0.909 | 0.15 | 5.0 | 2 |  |
| B:1318/dwie | dwie | 2 | 2 | 1.313 | 0.99 | 8.75 | 5 | 1.09 |
| B:1318/trzy | trzy | 3 | 1 | 1.483 | 0.79 | 6.25 | 5 | 1.57 |
| B:1318/wchodzi | wchodzi | 3 | 2 | 1.028 | 0.74 | 7.5 | 4 | 0.11 |
| B:1341/pusty | pusty | 0 | 0 | 0.968 | 0.0 |  | 0 |  |
| B:1341/siedzi | siedzi | 1 | 0 | 1.01 | 0.0 |  | 0 | 0.04 |


Korelacja Spearmana cech z faktyczną liczbą poruszających się osób:


| cecha | spearman_rho | p |
|---|---|---|
| motion_ratio | 0.664 | 0.0027 |
| active_fraction | 0.794 | 0.0001 |
| f85_hz_active | 0.164 | 0.5924 |
| signal_subspace_dim | 0.767 | 0.0002 |

## 8. Zdarzenia i segmentacja w czasie

Segmenty ruchu: histereza na wskaźniku ruchu (okno 0.5 s). Zdarzenia statyczne: piki krzywej 1 − corr(profil 1.25 s przed, profil 1.25 s po) powyżej 3× p99 pustego pokoju – trwała zmiana kanału (np. drzwi, osoba zajmuje nowe miejsce).


| rec | activity | n_motion_segments | motion_segments | active_share | static_change_events_s | max_static_change_vs_empty_p99 |
|---|---|---|---|---|---|---|
| A:1305/pusty | pusty | 0 | [] | 0.0 | [] | 1.0 |
| A:1305/stoi | stoi | 0 | [] | 0.0 | [] | 1.2 |
| A:1305/siedzi | siedzi | 0 | [] | 0.0 | [] | 2.6 |
| A:1305/chodzi | chodzi | 0 | [] | 0.0 | [] | 2.9 |
| A:1305/tetno | tetno | 1 | [[0.35, 8.25]] | 0.79 | [3.35, 7.75] | 35.1 |
| A:1305/dwie | dwie | 2 | [[0.35, 2.75], [3.45, 9.65]] | 0.86 | [6.95] | 227.1 |
| A:1305/trzy | trzy | 1 | [[0.35, 9.65]] | 0.93 | [1.95, 5.75, 7.25] | 6.0 |
| A:1314/pusty | pusty | 0 | [] | 0.0 | [] | 1.5 |
| B:1318/pusty | pusty | 0 | [] | 0.0 | [] | 1.0 |
| B:1318/stoi | stoi | 0 | [] | 0.0 | [1.76, 7.56] | 3.7 |
| B:1318/siedzi | siedzi | 0 | [] | 0.0 | [1.76, 8.26] | 5.8 |
| B:1318/chodzi | chodzi | 0 | [] | 0.0 | [1.55, 2.85, 4.45, 6.35, 7.75] | 42.7 |
| B:1318/tetno | tetno | 0 | [] | 0.0 | [1.65, 2.85, 4.35, 5.35, 8.25] | 31.1 |
| B:1318/dwie | dwie | 0 | [] | 0.0 | [2.45, 4.45, 6.05, 8.05] | 177.6 |
| B:1318/trzy | trzy | 0 | [] | 0.0 | [1.85, 3.35, 5.85, 7.75] | 65.1 |
| B:1318/wchodzi | wchodzi | 0 | [] | 0.0 | [2.95, 4.65, 6.85, 8.35] | 70.3 |
| B:1341/pusty | pusty | 0 | [] | 0.0 | [] | 1.0 |
| B:1341/siedzi | siedzi | 0 | [] | 0.0 | [] | 0.2 |

![10_events_segments.png](figures/10_events_segments.png)

## 9. Zgodność odbiorników

Korelacja szeregów wskaźnika ruchu między łączami (siatka 0.25 s, przesunięcie ±1 s).


| rec | activity | pair | corr_lag0 | corr_max | lag_s |
|---|---|---|---|---|---|
| A:1305/pusty | pusty | STA→rx2 ~ TX2→rx1 | 0.081 | 0.299 | 0.5 |
| A:1305/stoi | stoi | STA→rx2 ~ TX2→rx1 | -0.125 | 0.351 | -1.0 |
| A:1305/siedzi | siedzi | STA→rx2 ~ TX2→rx1 | 0.406 | 0.418 | -0.25 |
| A:1305/chodzi | chodzi | STA→rx2 ~ TX2→rx1 | 0.524 | 0.731 | 0.25 |
| A:1305/tetno | tetno | STA→rx2 ~ STA→rx1 | -0.582 | -0.404 | 0.75 |
| A:1305/tetno | tetno | STA→rx2 ~ TX2→rx1 | -0.404 | -0.297 | 0.75 |
| A:1305/tetno | tetno | STA→rx1 ~ TX2→rx1 | 0.492 | 0.492 | 0.0 |
| A:1305/dwie | dwie | STA→rx2 ~ STA→rx1 | 0.435 | 0.44 | 0.25 |
| A:1305/dwie | dwie | STA→rx2 ~ TX2→rx1 | -0.064 | 0.195 | -1.0 |
| A:1305/dwie | dwie | STA→rx1 ~ TX2→rx1 | 0.3 | 0.396 | 0.75 |
| A:1305/trzy | trzy | STA→rx2 ~ STA→rx1 | 0.352 | 0.38 | 0.25 |
| A:1305/trzy | trzy | STA→rx2 ~ TX2→rx1 | -0.171 | -0.086 | 1.0 |
| A:1305/trzy | trzy | STA→rx1 ~ TX2→rx1 | -0.224 | -0.175 | -0.5 |
| A:1314/pusty | pusty | STA→rx2 ~ STA→rx1 | 0.8 | 0.8 | 0.0 |
| A:1314/pusty | pusty | STA→rx2 ~ TX2→rx1 | 0.707 | 0.707 | 0.0 |
| A:1314/pusty | pusty | STA→rx1 ~ TX2→rx1 | 0.708 | 0.708 | 0.0 |
| B:1318/pusty | pusty | STA→rx2 ~ STA→rx1 | -0.135 | 0.383 | -1.0 |
| B:1318/pusty | pusty | STA→rx2 ~ TX2→rx1 | 0.177 | 0.27 | -0.25 |
| B:1318/pusty | pusty | STA→rx1 ~ TX2→rx1 | 0.053 | 0.461 | -1.0 |
| B:1318/stoi | stoi | STA→rx2 ~ STA→rx1 | 0.398 | 0.487 | -0.25 |
| B:1318/stoi | stoi | STA→rx2 ~ TX2→rx1 | 0.574 | 0.584 | -0.25 |
| B:1318/stoi | stoi | STA→rx1 ~ TX2→rx1 | 0.076 | 0.245 | 1.0 |
| B:1318/siedzi | siedzi | STA→rx2 ~ STA→rx1 | -0.077 | 0.395 | -0.75 |
| B:1318/siedzi | siedzi | STA→rx2 ~ TX2→rx1 | 0.174 | 0.174 | 0.0 |
| B:1318/siedzi | siedzi | STA→rx1 ~ TX2→rx1 | -0.149 | -0.019 | 0.75 |
| B:1318/chodzi | chodzi | STA→rx2 ~ STA→rx1 | -0.006 | 0.403 | -1.0 |
| B:1318/chodzi | chodzi | STA→rx2 ~ TX2→rx1 | -0.436 | 0.124 | 1.0 |
| B:1318/chodzi | chodzi | STA→rx1 ~ TX2→rx1 | -0.448 | -0.049 | -1.0 |
| B:1318/tetno | tetno | STA→rx2 ~ STA→rx1 | 0.173 | 0.83 | -1.0 |
| B:1318/tetno | tetno | STA→rx2 ~ TX2→rx1 | -0.118 | 0.64 | -1.0 |
| B:1318/tetno | tetno | STA→rx1 ~ TX2→rx1 | 0.613 | 0.627 | 0.25 |
| B:1318/dwie | dwie | STA→rx2 ~ STA→rx1 | 0.011 | 0.193 | -1.0 |
| B:1318/dwie | dwie | STA→rx2 ~ TX2→rx1 | -0.322 | -0.282 | -0.75 |
| B:1318/dwie | dwie | STA→rx1 ~ TX2→rx1 | 0.0 | 0.428 | 1.0 |
| B:1318/trzy | trzy | STA→rx2 ~ STA→rx1 | 0.346 | 0.356 | -0.25 |
| B:1318/trzy | trzy | STA→rx2 ~ TX2→rx1 | 0.018 | 0.133 | 1.0 |
| B:1318/trzy | trzy | STA→rx1 ~ TX2→rx1 | -0.169 | -0.169 | 0.0 |
| B:1318/wchodzi | wchodzi | STA→rx2 ~ STA→rx1 | 0.371 | 0.392 | 0.25 |
| B:1318/wchodzi | wchodzi | STA→rx2 ~ TX2→rx1 | -0.133 | -0.002 | 0.75 |
| B:1318/wchodzi | wchodzi | STA→rx1 ~ TX2→rx1 | 0.297 | 0.349 | 0.25 |
| B:1341/pusty | pusty | STA→rx2 ~ STA→rx1 | 0.525 | 0.625 | -0.5 |
| B:1341/pusty | pusty | STA→rx2 ~ TX2→rx1 | 0.324 | 0.324 | 0.0 |
| B:1341/pusty | pusty | STA→rx1 ~ TX2→rx1 | 0.347 | 0.347 | 0.0 |
| B:1341/siedzi | siedzi | STA→rx2 ~ STA→rx1 | 0.429 | 0.443 | 0.25 |
| B:1341/siedzi | siedzi | STA→rx2 ~ TX2→rx1 | 0.285 | 0.367 | -0.25 |
| B:1341/siedzi | siedzi | STA→rx1 ~ TX2→rx1 | 0.123 | 0.123 | 0.0 |

## 10. Klasyfikator regułowy (pusto / obecność statyczna / ruch)

Reguła na oknach 2 s (`STA→rx2`): ruch jeśli `mr > 2.5`; obecność jeśli `mr > 1.3` lub `dr > 2.0`; inaczej pusto. `mr`, `dr` – jak w sekcjach 3–4, względem pustego pokoju sesji. Okien: 216.


**Progi domyślne (bez strojenia):** zbalansowana trafność 0.523, trafność obecny/nieobecny 0.958.


| prawda \ predykcja | pusto | obecność statyczna | ruch |
|---|---|---|---|
| pusto | 11 | 9 | 0 |
| obecność statyczna | 0 | 92 | 6 |
| ruch | 0 | 90 | 8 |


**Progi strojone w pom. A, test w pom. B:** progi [1.76, 1.08, 4.187], trening 0.786, test 0.667 (obecność 1.0).


| prawda \ predykcja | pusto | obecność statyczna | ruch |
|---|---|---|---|
| pusto | 10 | 0 | 0 |
| obecność statyczna | 0 | 56 | 0 |
| ruch | 0 | 56 | 0 |


**Progi strojone w pom. B, test w pom. A:** progi [1.3, 1.08, 4.187], trening 0.893, test 0.778 (obecność 1.0).


| prawda \ predykcja | pusto | obecność statyczna | ruch |
|---|---|---|---|
| pusto | 10 | 0 | 0 |
| obecność statyczna | 0 | 28 | 14 |
| ruch | 0 | 14 | 28 |


Predykcja per nagranie (większość okien, progi domyślne):


| rec | activity | true | pred | windows | mr_median | dr_median |
|---|---|---|---|---|---|---|
| A:1305/pusty | pusty | pusto | obecność statyczna | 5 | 0.98 | 2.37 |
| A:1305/stoi | stoi | obecność statyczna | obecność statyczna | 14 | 1.05 | 47.51 |
| A:1305/siedzi | siedzi | obecność statyczna | obecność statyczna | 14 | 0.94 | 35.61 |
| A:1305/chodzi | chodzi | ruch | obecność statyczna | 14 | 1.05 | 21.14 |
| A:1305/tetno | tetno | obecność statyczna | obecność statyczna | 14 | 1.96 | 133.16 |
| A:1305/dwie | dwie | ruch | obecność statyczna | 14 | 2.08 | 10.67 |
| A:1305/trzy | trzy | ruch | obecność statyczna | 14 | 2.29 | 25.39 |
| A:1314/pusty | pusty | pusto | obecność statyczna | 5 | 1.01 | 2.99 |
| B:1318/pusty | pusty | pusto | pusto | 5 | 1.03 | 1.81 |
| B:1318/stoi | stoi | obecność statyczna | obecność statyczna | 14 | 1.0 | 48.38 |
| B:1318/siedzi | siedzi | obecność statyczna | obecność statyczna | 14 | 1.23 | 197.94 |
| B:1318/chodzi | chodzi | ruch | obecność statyczna | 14 | 1.37 | 69.97 |
| B:1318/tetno | tetno | obecność statyczna | obecność statyczna | 14 | 0.98 | 233.91 |
| B:1318/dwie | dwie | ruch | obecność statyczna | 14 | 1.39 | 123.4 |
| B:1318/trzy | trzy | ruch | obecność statyczna | 14 | 1.47 | 147.48 |
| B:1318/wchodzi | wchodzi | ruch | obecność statyczna | 14 | 1.1 | 99.68 |
| B:1341/pusty | pusty | pusto | pusto | 5 | 0.97 | 1.56 |
| B:1341/siedzi | siedzi | obecność statyczna | obecność statyczna | 14 | 1.0 | 41.83 |

![11_rule_feature_space.png](figures/11_rule_feature_space.png)
