# algorythmic – analiza CSI z ESP32 bez uczenia maszynowego

Kod czyta nagrania z `../esp_workshop/data` (dwa odbiorniki ESP32 i jeden nadajnik, kanał 13) i wyciąga z nich
informacje wyłącznie metodami przetwarzania sygnału, ze stałymi progami.

## Uruchomienie

```bash
./setup_venv.sh                         # jednorazowo: .venv z numpy/scipy/matplotlib
.venv/bin/python flags.py               # flagi opisowe dla każdego nagrania  (~40 s)
.venv/bin/python run_analysis.py        # pełny raport z wykresami           (~30 s)
.venv/bin/python realtime.py replay ../esp_workshop/data/20261201_1318   # flagi w symulowanym czasie rzeczywistym
.venv/bin/python realtime.py live                                       # flagi na żywo z płytek USB
.venv/bin/python realtime.py report <plik.csv>                          # raport zmian flag -> output/realtime/
.venv/bin/python calibrate_debounce.py                                  # dobór potwierdzania flag -> debounce.json
```

Obie komendy przyjmują `--data <katalog>`. Wymagany układ katalogów: `<sesja>/<etykieta>/*_rx1.csv, *_rx2.csv`.
Każda sesja powinna mieć nagranie `pusty`, bo jest ono punktem odniesienia. Bez niego kod sięga po najbardziej
podobny pusty pokój z innej sesji, obniża pewność i zgłasza to jako anomalię.

## Pliki

| plik | zawartość |
|---|---|
| `csi_io.py` | wczytywanie CSV, rozpoznanie nadawców i łączy, maska podnośnych, mapa sesja→pomieszczenie |
| `dsp.py` | normalizacja AGC, filtr Hampela, sanityzacja fazy, wskaźniki ruchu, Lomb-Scargle, PCA, PDP |
| `analyses.py` | 9 analiz: jakość, odcisk kanału, ruch, obecność statyczna, Doppler, liczba osób, zdarzenia, zgodność odbiorników, klasyfikator regułowy |
| `flags.py` | flagi opisowe per nagranie, z pewnością i dowodami |
| `realtime.py` | CLI czasu rzeczywistego: `live` (porty USB) i `replay` (nagrania jako ciągły strumień) |
| `rt_engine.py` | silnik: bufory łączy, 5-minutowa historia, podstawa adaptacyjna, flagi, zdarzenia, anomalie |
| `calibrate_debounce.py` | dobór liczby sekund potwierdzających flagę na nagraniach z etykietami → `debounce.json` |
| `debounce.json` | aktualne wartości potwierdzania (czytane przez `rt_engine.py`) |
| `rt_sources.py` | źródła pakietów: odtwarzanie CSV (wszystkie formaty z esp_workshop) i porty szeregowe |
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

**Uwaga:** progi dobrałem, patrząc na te same 18 nagrań (po 1 nagraniu na klasę w pomieszczeniu), więc te liczby
są optymistyczne. Obecność ma duży zapas: pusty pokój daje 1.6–3.2×, zajęty co najmniej 10×. Granica
„1 vs więcej osób” jest wąska: 4.7× dla jednej osoby, 5.6× dla kilku.

Oddech i puls zostały usunięte z kodu. W 10-sekundowych nagraniach na 2.4 GHz (rozdzielczość ok. ±6/min, piki
także w pustym pokoju) wyniki były prawdziwe zbyt rzadko.

### Błędy, które warto znać

* `A:1305/chodzi`: ruch prawie niewidoczny (aktywne 6% czasu). Osoba chodziła najpewniej poza strefą łącza STA→AP.
  Słaby ślad widać tylko na rx1.
* `A:1305/tetno`: wygląda jak intensywny ruch w miejscu (ścieżka p90 2.3 m/s, RSSI −5 dB; plik nazywa się `skacze`).
  Dlatego daje `ktos_idzie` i fałszywe „wejście”; anomalia to zgłasza.
* `trzy`: 1 osoba idzie, 2 są w miejscu. Metoda nie odróżnia tego od 2 idących, więc `idzie_wiecej_niz_jedna` = 1.

## Czas rzeczywisty (`realtime.py`)

```bash
# symulowany czas rzeczywisty: nagrania z podanych katalogów/plików układane chronologicznie i sklejane w jeden strumień
.venv/bin/python realtime.py replay ../esp_workshop/data/20261201_1318 ../esp_workshop/data/20261201_1341
.venv/bin/python realtime.py replay ../esp_workshop/data/sala1 --speed 0 --changes-only   # bez czekania, tylko zmiany
.venv/bin/python realtime.py replay dlugie_nagranie.csv --speed 2 --log flagi.jsonl

# na żywo (porty wykrywane same albo podane jawnie; baud jak CONSOLE_BAUD w csi.conf)
.venv/bin/python realtime.py live
.venv/bin/python realtime.py live --rx RX1=/dev/ttyUSB0 --rx RX2=/dev/ttyUSB1 -b 921600
```

Co sekundę wypisywana jest linia ze znacznikiem czasu:

```
2026-12-01 13:19:43.0 [pusty pokój 48s] KTOŚ_JEST >1_OSOBA IDZIE >1_IDZIE WZMOŻONY_RUCH | ⚠ anomalie
2026-12-01 13:19:37.0 ZDARZENIE weszlo_wiecej_niz_jedna – ruch od 13:19:32.5, energia 6.2×, skoki kanału 1, wcześniej pusto
```

W nawiasie kwadratowym jest **tryb podstawy** i liczba sekund, z których ją policzono.
`--changes-only` wypisuje tylko zmiany, `--log plik.jsonl` zapisuje pełne wyniki z cechami liczbowymi.
W trybie `replay` na końcu jest podsumowanie: jaki procent sekund każdego nagrania miał daną flagę i czy zgadza
się to z etykietą folderu.

### Podstawa = historia z ostatnich 5 minut

* Co sekundę powstaje rekord: profil kanału każdego łącza, wskaźnik ruchu, ramki Dopplera, zmiany skokowe i RSSI.
  Rekordy z ostatnich 5 minut (`--history`) tworzą historię. W trybie `live` jest ona zapisywana do
  `state/live_state.json` co 30 s i przy Ctrl+C, więc kolejne uruchomienie startuje z gotową podstawą.
  Zapis starszy niż 5 minut albo z innego układu łączy jest ignorowany. `replay` używa historii tylko z `--state`.
* **pusty pokój**: podstawa z rekordów, w których system orzekł „pusto” z zapasem (co najmniej 8 s w historii).
* **tło startowe**: pierwsze uruchomienie bez historii. Po ok. 10 s kalibracji podstawą są najspokojniejsze chwile
  od startu, które nie były oznaczone jako obecność, i uaktualnia się ona co sekundę. Flagi znaczą wtedy
  „zmiana względem poprzednich chwil”. Gdy uzbiera się 8 s pewnego „pusto”, tryb przechodzi na *pusty pokój*.
  Jeśli ktoś był w pokoju od startu, system potraktuje to jako tło. Wykryje dopiero zmiany.
* Jeśli przez całe 5 minut nie było chwili pustego pokoju i chwile kalibracji wypadną z historii, system używa
  ostatniej wyznaczonej podstawy: tryb „(z pamięci)”, zapisywany też w pliku stanu. Nie kalibruje się wtedy
  od nowa przy ludziach w pokoju.
* Do podstawy nie trafiają sekundy z obecnością, ruchem ani niepewne, więc nieruchoma osoba nie „znika”.
  Przy trwałej zmianie kanału bez żadnego ruchu przez 3 min podstawa jest przestawiana
  (anomalia „zmiana otoczenia”).
* Szum podstawy liczony jest odpornie: spójna większość rekordów i odchylenie każdej pary sekund od mediany
  pozostałych. Dzięki temu kilka sekund z osobą w kalibracji nie psuje odniesienia.

### Potwierdzanie flag (odporność na błędy pomiarowe)

Każda flaga ma licznik. Stan zmienia się dopiero wtedy, gdy surowy wynik powtórzy się przez **N kolejnych
sekund**. Osobne N obowiązuje przy włączaniu i przy wyłączaniu. N dobiera `calibrate_debounce.py` na nagraniach
z etykietami (sesje 1305, 1318, 1341 i strefy `sala1`). Liczy on serie błędnych surowych wyników otoczone
poprawnymi w obrębie jednego nagrania, czyli chwilowe zakłócenia, i przyjmuje N = najdłuższa taka seria + 1
(najmniej 2, najwięcej 6 s):

| flagi | N włącz | N wyłącz | skąd |
|---|---|---|---|
| obecność (ktoś jest / nikogo nie ma) | 2 | 6 | chwilowe zaniki obecności trwały do 16 s → limit 6 s |
| ruch (ktoś idzie) | 2 | 2 | jeden 1-sekundowy fałszywy alarm |
| więcej niż jedna osoba | 3 | 2 | jeden 2-sekundowy fałszywy alarm |
| wzmożony ruch | 2 | 2 | brak etykiet, jak ruch |
| anomalie | 3 | 6 | brak etykiet, najdłuższe z powyższych; zdarzenia jednorazowe (skok kanału, brak pakietów) od razu |

Błędne sekundy na tych nagraniach: obecność 16% → 8%, więcej osób 1% → 0%, ruch bez zmian (3%).
Pozostałe błędy są systematyczne: osoby z danego miejsca nie widać przez całe nagranie. Szczegóły są w
`output/realtime/debounce_calibration.md`. Ceną jest opóźnienie, bo flaga zmienia się N sekund po fakcie,
a do tego dochodzi ok. 1–2 s opóźnienia Dopplera.

### Raport zmian flag

`realtime.py report plik.csv` zapisuje `output/realtime/<nazwa>_raport.txt` z wpisami:

```
16:07:46  czas 01:31  zdarzenie: weszło więcej niż jedna osoba (ruch od 16:07:42)
16:07:51  czas 01:36  zmieniły się flagi na: ktoś jest, więcej niż jedna osoba, ktoś idzie, idzie więcej niż jedna osoba
16:08:39  czas 02:24  anomalie: RSSI STA→RX1 zmienione o -4 dB względem podstawy (zasłonięcie / ktoś przy antenie)
```

„czas” to czas od początku nagrania. Na końcu raportu jest podsumowanie, przez ile sekund była ustawiona każda flaga.

### Flagi na żywo

To te same reguły co w `flags.py`, liczone na oknach przesuwnych: obecność z profilu 2 s, ruch z 4 s,
liczba osób z 6 s, wejścia z osi 0.5 s z ostatnich 25 s. Rozpoznanie łączy jest automatyczne: nadajnik to
najczęstszy MAC widziany przez odbiornik w roli `AP`. Działa to dla starego układu (rx2 = AP) i nowego (RX1 = AP).

Nowa flaga **wzmożony ruch** = ktoś idzie i spełniony jest co najmniej jeden z warunków:
* energia ruchu ≥ 8× podstawy;
* prędkość zmiany ścieżki p90 ≥ 1.8 m/s (bieg, podskoki);
* energia ≥ 2.5× typowego ruchu z ostatnich 5 minut, gdy w historii jest co najmniej 20 s ruchu.

Opóźnienie decyzji wynosi ok. 1–2 s (filtr Dopplera potrzebuje danych po obu stronach chwili).

### Wyniki odtwarzania (procent sekund z flagą)

| nagranie | ktoś jest | >1 osoba | idzie | >1 idzie | wzmożony |
|---|---|---|---|---|---|
| A siedzi / stoi | 80% / 100% | 0 | 0 | 0 | 0 |
| A chodzi | 80% | 0 | 20% ✗ | 0 | 0 |
| A tetno (podskoki) | 100% | 30% | 100% | 30% | 80% |
| A dwie / trzy | 100% | 100% | 100% | 100% (trzy ✗) | 100% |
| B siedzi / stoi | 90% / 100% | 0 | 0 | 0 | 0 |
| B chodzi | 100% | 20% | 70–80% | 20% | 0 |
| B wchodzi | 100% | 40% | 70% | 40% | 0–10% |
| B dwie / trzy | 100% | 100% | 100% | 100% (trzy ✗) | 60–100% |

Pierwsze nagranie każdej sesji (`pusty`, 10 s) w całości przypada na kalibrację. Znane słabości:
* **`1314/pusty` i `1341/pusty`**: przy sklejaniu wchodzą po nagraniach z ludźmi, a w innej sesji płytki
  stały inaczej. Wychodzi „ktoś jest” razem z anomalią „bardzo duża trwała zmiana kanału”. To poprawna reakcja
  na przestawienie sprzętu, ale fałszywa obecność trwa do przestawienia podstawy.
* **`sala1`**: osoba stojąca nieruchomo w strefie zmienia kanał tylko 1–4× szumu, więc część stref nie jest
  wykrywana (to samo widać offline). Pusty pokój ma tam okresy ruchu, najpewniej ktoś przy drzwiach,
  i dlatego bywa oznaczany jako zajęty.
* Test na żywo przeszedł z wirtualnymi portami z `esp_workshop/tools/csi_simulator.py serve`. Symulator ma
  uproszczoną fizykę, więc sprawdza przepływ danych, a nie trafność.
