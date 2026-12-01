# algorythmic – flagi CSI z ESP32 w czasie rzeczywistym

Wykrywanie sytuacji w sali na podstawie CSI z ESP32: jeden nadajnik i dwa odbiorniki z `esp_workshop`.
Działa na żywo z płytek USB albo na zadanym pliku CSV. Używa wyłącznie przetwarzania sygnału i stałych progów,
bez uczenia maszynowego.

## Instalacja

```bash
./setup_venv.sh            # .venv z numpy, scipy, pyserial
```

## Test na żywo

1. Podłącz oba odbiorniki przez USB i włącz nadajnik.
2. **Opróżnij salę** i uruchom:
   ```bash
   .venv/bin/python realtime.py live                     # porty wykrywane same
   .venv/bin/python realtime.py live --rx RX1=/dev/ttyUSB0 --rx RX2=/dev/ttyUSB1 --calib-s 30
   ```
3. Program rozpoznaje łącza (kilka sekund), potem **kalibruje pustą salę** (domyślnie 20 s, `--calib-s`).
   Wynik zapisuje do `state/baseline.json`.
4. Od tej chwili wypisuje flagi ze znacznikiem czasu: co sekundę albo tylko zmiany (`--changes-only`).
   Pełne wyniki z cechami liczbowymi zapisuje `--log plik.jsonl`. Ctrl+C kończy.

Kolejne uruchomienie w tej samej sesji może pominąć kalibrację: `--baseline state/baseline.json`.
Kalibrację trzeba powtórzyć po przestawieniu płytek albo w innej sesji. Podstawa sprzed 30 minut z tej samej
sali już nie pasowała.

```
17:59:11  podstawa: pusty pokój
17:59:11  NIKOGO NIE MA
17:59:16  KTOŚ JEST
17:59:18  zdarzenie: weszła jedna osoba (ruch od 17:59:13)
17:59:20  KTOŚ JEST KTOŚ IDZIE
```

## Flagowanie z pliku

```bash
.venv/bin/python realtime.py replay nagranie.csv --speed 0 --changes-only   # strumień (1 = tempo rzeczywiste)
.venv/bin/python realtime.py report nagranie.csv --calib-s 20               # -> output/<nazwa>_raport.txt
```

Działają te same opcje co w trybie na żywo. `--calib-s N` ustawiaj tylko wtedy, gdy przez pierwsze N s
nagrania sala była pusta. Bez tej opcji podstawą jest „tło startowe” (patrz niżej). Raport zawiera wpisy
`godzina  czas mm:ss  zmieniły się flagi na: …`, zdarzenia i anomalie, a na końcu podsumowanie.
Obsługiwane są formaty CSV z `esp.sh record` (stary i nowy) oraz `esp.sh capture`.

## Flagi

| flaga | warunek (względem pustej sali) |
|---|---|
| ktoś jest / nikogo nie ma | statyczny profil kanału zmieniony > 6× szumu albo ruch (energia ≥ 1.6×, aktywne ramki ≥ 15%) |
| ktoś idzie | ≥ 30% ramek Dopplera aktywnych w ostatnich 4 s |
| więcej niż jedna osoba | mediana energii ruchu z 6 s ≥ 5.2× (jedna chodząca osoba daje 2–5×) |
| idzie więcej niż jedna osoba | obie powyższe |
| wzmożony ruch | ktoś idzie i: energia ≥ 10× albo prędkość zmiany ścieżki ≥ 1.8 m/s albo ≥ 2.5× typowego ruchu z ostatnich 5 min |
| zdarzenie: weszła jedna osoba / weszło więcej | do **pustej** sali: ≥ 1.5 s ciszy, potem ≥ 3 s ruchu |
| zdarzenie: wszyscy wyszli | obecność zgasła w ciągu 20 s od ostatniego ruchu |
| zdarzenie: ruch po bezruchu | inne przejście z bezruchu w ruch (wstanie, wejście albo wyjście przy osobach w sali) |
| anomalie | spadek lub brak pakietów, RSSI ±3 dB, obcy nadawcy, skok kanału bez ruchu (drzwi?), duża trwała zmiana kanału, ruch widoczny tylko na drugim łączu, zmiana otoczenia |

**Potwierdzanie.** Flaga zmienia się dopiero wtedy, gdy surowy wynik utrzyma się przez N kolejnych sekund
(`debounce.json`): obecność 2/6 (włącz/wyłącz), ruch 2/2, więcej osób 3/10, wzmożony ruch 4/2, anomalie 3/6.
Do tego dochodzi ok. 1–2 s opóźnienia samej detekcji ruchu.

## Podstawa (punkt odniesienia)

* **pusty pokój (kalibracja)**: z `--calib-s` albo `--baseline`. To zalecany tryb.
* **pusty pokój**: sekundy z historii (ostatnie 5 minut), w których system pewnie orzekł „pusto”.
* **tło startowe**: brak kalibracji. Podstawą są najspokojniejsze chwile od startu. Jeśli ktoś był w sali od
  początku, potraktuje go jako tło i wykryje tylko zmiany.
* **z pamięci**: gdy przez 5 minut sala nie była pusta, używana jest ostatnia wyznaczona podstawa.

Historia zapisuje się do `state/live_state.json` co 30 s i przy wyjściu. Restart w ciągu 5 minut startuje
z gotową podstawą. Przy trwałej zmianie kanału bez żadnego ruchu przez 3 min podstawa jest przestawiana
(anomalia „zmiana otoczenia”). Dlatego osoba zupełnie nieruchoma dłużej niż 3 min może zostać uznana za tło.

## Znane ograniczenia

Wyniki pochodzą z dwóch długich nagrań z osią czasu spisaną przez operatora. Trafność zbalansowana to średnia
z trafnych sekund przy włączonej i wyłączonej flagi:

| flaga | sala pusta przy starcie (dlugie2) | ktoś w sali przy starcie (1605) |
|---|---|---|
| ktoś jest | 100% | 50% |
| ktoś idzie | 100% | 100% |
| więcej niż jedna osoba | 81% | 75% |
| wzmożony ruch | 95% | 96% |

* Przy osobach w sali **kierunku (wejście czy wyjście) nie da się ustalić z 2 łączy**. Dlatego takie zdarzenie
  ma nazwę „ruch po bezruchu”.
* **Liczba osób opiera się na ruchu.** Dwie spokojne osoby wyglądają jak jedna.
* **Bez kalibracji na pustej sali obecność bywa błędna przez całą sesję.**

## Pliki

| plik | zawartość |
|---|---|
| `realtime.py` | CLI: `live`, `replay`, `report` |
| `rt_engine.py` | silnik: łącza, historia 5 min, podstawa i kalibracja, flagi, potwierdzanie, zdarzenia, anomalie |
| `rt_sources.py` | źródła pakietów: porty USB (`MultiReader` z `esp_workshop/tools`) i pliki CSV |
| `dsp.py` | normalizacja AGC, filtr Hampela, resampling, filtr, PCA |
| `debounce.json` | liczby sekund potwierdzających flagi |
| `state/` | historia i kalibracja (tworzone w trakcie działania, poza gitem) |
| `output/` | raporty z `report` (poza gitem) |
