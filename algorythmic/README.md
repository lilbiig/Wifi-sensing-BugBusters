# algorythmic – analiza CSI z ESP32 bez uczenia maszynowego

Kod czyta nagrania z `../esp_workshop/data` (dwa odbiorniki ESP32 i jeden nadajnik, kanał 13) i wyciąga z nich
informacje wyłącznie metodami przetwarzania sygnału, ze stałymi progami.

## Uruchomienie

```bash
./setup_venv.sh                         # jednorazowo: .venv z numpy/scipy/matplotlib
.venv/bin/python flags.py               # flagi opisowe dla każdego nagrania  (~40 s)
.venv/bin/python run_analysis.py        # pełny raport z wykresami           (~3 min)
```

Obie komendy przyjmują `--data <katalog>`. Wymagany układ katalogów: `<sesja>/<etykieta>/*_rx1.csv, *_rx2.csv`.
Każda sesja powinna mieć nagranie `pusty`, bo jest ono punktem odniesienia. Bez niego kod sięga po najbardziej
podobny pusty pokój z innej sesji, obniża pewność i zgłasza to jako anomalię.

## Pliki

| plik | zawartość |
|---|---|
| `csi_io.py` | wczytywanie CSV, rozpoznanie nadawców i łączy, maska podnośnych, mapa sesja→pomieszczenie |
| `dsp.py` | normalizacja AGC, filtr Hampela, sanityzacja fazy, wskaźniki ruchu, Lomb-Scargle, PCA, PDP |
| `analyses.py` | 10 analiz: jakość, odcisk kanału, ruch, obecność statyczna, oddech/tętno, Doppler, liczba osób, zdarzenia, zgodność odbiorników, klasyfikator regułowy |
| `flags.py` | flagi opisowe per nagranie, z pewnością i dowodami |
| `output/report.md` | raport z pełnej analizy z wykresami w `output/figures/`, `results.json` |
| `output/flags/` | `flags.csv` (tabela), `flags.md` (z uzasadnieniami), `flags.json` (wszystko) |

## Układ pomiaru odczytany z danych

* Nadajnik (STA) `20:50:0D:8C:24:B8` wysyła ok. 50 pakietów/s.
* **rx2** to AP: odbiera STA, łącze główne `STA→rx2`, 34–50 pkt/s.
* **rx1** to sniffer pasywny. Słyszy STA rzadziej (`STA→rx1`, 0–27 pkt/s), a oprócz tego beacony AP
  `B0:3F:D3:70:23:9D` (`TX2→rx1`; odstępy są wielokrotnościami 102.4 ms).
* W plikach jest tylko LLTF, czyli 52 użyteczne podnośne 20 MHz, mimo `len=384`. Pierwsze 4 liczby to śmieci firmware'u.
* Etykiety biorę z nazw folderów, bo nazwy plików (`biega`, `skacze`, `macha`, `przysiady`) pochodzą ze starego planu.

## Flagi (`flags.py`)

| flaga | jak liczona | próg |
|---|---|---|
| `ktos_jest` / `nikogo_nie_ma` | zmiana statycznego profilu CSI względem pustego pokoju (1 − korelacja), w jednostkach p95 pustego; dodatkowo energia i aktywność Dopplera | > 6× |
| `ktos_idzie` | udział ramek, w których energia spektrogramu (PCA, > 1 Hz) przekracza 4× pusty pokój | ≥ 0.30 |
| `wiecej_niz_jedna_osoba` | mediana energii Dopplera względem pustego pokoju | ≥ 5.2× |
| `idzie_wiecej_niz_jedna` | `ktos_idzie` i `wiecej_niz_jedna_osoba` jednocześnie | – |
| `weszla_jedna_osoba` / `weszlo_wiecej_niz_jedna` | co najmniej 1.5 s ciszy, potem co najmniej 3 s ruchu. Więcej osób, gdy energia po wejściu ≥ 5.2× albo w trakcie są ≥ 2 skokowe zmiany kanału (drzwi) | – |
| `oddech` | widmo Lomba-Scargle'a składowej PCA, łącze z najlepszym pikiem względem pustego pokoju; < 10 niski, 10–22 standardowy, > 22 wysoki; „brak” gdy nikogo nie ma albo pik < 1.3× szumu; „nieoznaczalny” przy ruchu | – |
| `puls` | to samo w paśmie 0.8–2.2 Hz, bez harmonicznych oddechu; < 55 niski, 55–100 standardowy, > 100 wysoki | – |
| `anomalie` | utrata pakietów, przerwy, przesunięcie RSSI ≥ 3 dB, obcy nadawcy, trwała zmiana kanału bez ruchu, bardzo szybki ruch bez kilku osób (ćwiczenia), skokowe zmiany kanału, niezgodność odbiorników, nazwa pliku ≠ folder, brak własnego pustego pokoju | – |

### Zgodność z etykietami folderów (18 nagrań)

| flaga | trafne |
|---|---|
| ktos_jest / nikogo_nie_ma | 18/18 |
| wiecej_niz_jedna_osoba | 18/18 |
| weszlo_wiecej_niz_jedna | 18/18 |
| weszla_jedna_osoba | 17/18 |
| ktos_idzie | 16/18 |
| idzie_wiecej_niz_jedna | 16/18 |
| oddech | 7/10 |
| puls | 7/10 |

**Uwaga:** progi dobrałem, patrząc na te same 18 nagrań (po 1 nagraniu na klasę w pomieszczeniu), więc te liczby
są optymistyczne. Obecność ma duży zapas: pusty pokój daje 1.6–3.2×, zajęty co najmniej 10×. Granica
„1 vs więcej osób” jest wąska: 4.7× dla jednej osoby, 5.6× dla kilku. Oddech i tętno z 10 s CSI na 2.4 GHz to
granica możliwości: rozdzielczość wynosi ok. ±6/min, a pusty pokój też daje piki. Dla tętna pewność jest zawsze „niska”.

### Błędy, które warto znać

* `A:1305/chodzi`: ruch prawie niewidoczny (aktywne 6% czasu). Osoba chodziła najpewniej poza strefą łącza STA→AP.
  Słaby ślad widać tylko na rx1.
* `A:1305/tetno`: wygląda jak intensywny ruch w miejscu (ścieżka p90 2.3 m/s, RSSI −5 dB; plik nazywa się `skacze`).
  Dlatego daje `ktos_idzie` i fałszywe „wejście”; anomalia to zgłasza.
* `trzy`: 1 osoba idzie, 2 są w miejscu. Metoda nie odróżnia tego od 2 idących, więc `idzie_wiecej_niz_jedna` = 1.
* `B:1318/tetno`: przyspieszonego oddechu nie widać (estymaty z łączy się nie zgadzają: 6–18/min).
