# algorythmic – flagi CSI z ESP32 w czasie rzeczywistym

Wykrywanie sytuacji w sali na podstawie CSI z ESP32: jeden nadajnik i dwa odbiorniki z `esp_workshop`.
Działa na żywo z płytek USB albo na zadanym pliku CSV. Używa wyłącznie przetwarzania sygnału i stałych progów,
bez uczenia maszynowego.

## Instalacja

```bash
./setup_venv.sh            # .venv z numpy, scipy, pyserial, scikit-learn (model stref dla mapy K6)
```

## Test na żywo

Dane na żywo pochodzą ze strumienia UDP z `esp_workshop` (`./esp.sh stream`, opis w `esp_workshop/STREAM_PROTOCOL.md`).
Najprościej uruchomić wszystko jednym poleceniem:

```bash
.venv/bin/python scan.py                                  # odliczanie esp_workshop 10 s, kalibracja 20 s
.venv/bin/python scan.py --delay 5 --calib-s 30           # inne opóźnienie startu i dłuższa kalibracja
.venv/bin/python scan.py --rx RX1=/dev/ttyUSB0 --rx RX2=/dev/ttyUSB1   # porty odbiorników podane ręcznie
.venv/bin/python scan.py --baseline state/baseline.json   # bez ponownej kalibracji (ta sama sesja)
```

1. `scan.py` uruchamia nadawcę `esp_workshop`. Gdy esp_workshop nie ma własnego `.venv`, ten sam
   `tools/csi_record.py --stream` startuje bezpośrednio. Jego komunikaty, ewentualne pytanie o porty
   i **odliczanie** (domyślnie 10 s, `--delay` zmienia) widać w terminalu. To czas na opuszczenie sali.
2. Po odliczaniu ekran przełącza się na podgląd: rozpoznanie łączy, **kalibracja pustej sali** (pasek postępu,
   `--calib-s`), potem flagi z czasem trwania, paski ruchu, energii i zmiany kanału, ostatnie zmiany flag,
   zdarzenia, anomalie i status nadawcy.
3. Ctrl+C kończy. Nadawca się zamyka, a zapisują się: historia (`state/live_state.json`), kalibracja
   (`state/baseline.json`), raport zmian flag (`output/scan_<data>_raport.txt`) i log nadawcy (`state/esp_stream.log`).

Gdy nadawca działa osobno (np. `./esp.sh stream` w innym terminalu albo na innym komputerze), wystarczy sam odbiór:
`scan.py --no-sender` (podgląd) albo `realtime.py live` (zwykłe wypisywanie linii; `--udp-port`, `--udp-ports`,
`--udp-host 0.0.0.0` dla innego komputera).

Kalibrację trzeba powtórzyć po przestawieniu płytek albo w innej sesji. Podstawa sprzed 30 minut z tej samej
sali już nie pasowała.

## Panel alarmowy (prezentacja)

```bash
.venv/bin/python scan.py --panel                                      # na żywo: terminal + panel w przeglądarce
.venv/bin/python realtime.py replay nagranie.csv --calib-s 20 --panel  # zapas: to samo z nagrania, w tempie rzeczywistym
```

Panel otwiera się sam pod `http://127.0.0.1:8000` (`--panel 8080`: inny port, `--bez-przegladarki`: bez otwierania).
Obraz z kamery laptopa (przycisk „Włącz kamerę”) jest pokazany w siedmiu blokach, każdy przypisany do jednego
pomieszczenia na schemacie:

| kamera / pomieszczenie | scenariusz | poziom | kiedy | gaśnie |
|---|---|---|---|---|
| K1 Hol wejściowy | wejście na kartę | ALARM | w ciągu 15 s od odbicia karty pojawi się więcej niż jedna osoba w ruchu; opcjonalnie wejście do pustej sali bez karty | po 20 s albo po potwierdzeniu |
| K2 Magazyn | zadymienie | ALARM | dym włączony i ktoś jest w sali (obraz w bloku jest wtedy „zadymiony”) | 5 s po ustaniu warunku |
| K3 Serwerownia | strefa zamknięta | ALARM | strefa zamknięta (przełącznik albo `--godziny-zamkniecia 22:00-06:00`) i ktoś jest w sali | 5 s po ustaniu warunku |
| K4 Open space | wzmożony ruch | ostrzeżenie | flaga „wzmożony ruch” | 5 s po ustaniu warunku |
| K5 Laboratorium | anomalie | ostrzeżenie | każda nowa anomalia | po 20 s albo po potwierdzeniu |
| K6 Korytarz | kamera kontrolna | – | nic (obraz porównawczy) | – |
| K7 Sala konferencyjna | mapa stref z esp_workshop | – | kamera + heatmapa z nagranych zdarzeń (niżej) | – |

**Alarm:** czerwona pulsująca ramka, mały znak ⚠ w nagłówku bloku, plakietka z godziną i sygnał dźwiękowy.
**Ostrzeżenie:** tylko żółta ramka i plakietka, bez dźwięku. Potwierdzony alarm warunkowy milknie, dopóki
warunek nie ustąpi.

**Schemat pomieszczeń:** każde pomieszczenie ma kolor swojej kamery (zielony: spokój, żółty: ostrzeżenie,
czerwony: alarm). Kliknięcie pomieszczenia albo bloku otwiera obraz z kamery w okienku, które zamyka się
krzyżykiem, klawiszem Esc albo kliknięciem obok.

Z boku są też: flagi CSI, paski ruchu, energii i zmiany kanału z progami, postęp kalibracji, przyciski do
prezentacji („Odbij kartę”, „Dym”, „Strefa” wg godzin / zamknięta / otwarta, „Wejście bez karty”,
„Potwierdź wszystkie”) i dziennik. Panel nie potrzebuje internetu.

### Mapa stref z esp_workshop (kamera K7, sala konferencyjna)

Po najechaniu na kafel K7 albo na salę konferencyjną na schemacie pojawia się przycisk **„Mapa stref ▶”**.
Od razu otwiera okienko z nagranym obrazem kamery i heatmapą. Zwykłe kliknięcie kafla otwiera podgląd kamery
na żywo, a pod nim dwa przyciski:

* **Mapa stref (esp_workshop) – odtwórz nagranie:** obok siebie nagrany obraz z kamery i mapa sali z sektorami
  A1–C2, odtwarzane synchronicznie. Na mapie widać zaburzenie sygnału (heatmapa), węzły TX1, RX1 i RX2, strefę
  wskazaną przez model (zielona ramka), szacowaną pozycję i prawdopodobieństwa stref. Liczy to ten sam kod co
  `./esp.sh live` (`esp_workshop/tools/live_map.py`), tylko importowany, bez zmian w `esp_workshop`.
* **Nagraj zdarzenie (kamera + CSI):** nagrywa obraz z kamery w przeglądarce i pakiety CSI ze strumienia.
  **Przez pierwsze 10 s sala musi być pusta** (kalibracja mapy). „Zakończ nagranie” zapisuje zdarzenie
  w `zdarzenia/<nazwa>/` (`kamera.webm`, `csi.csv`, `meta.json`) i w tle przelicza mapę (`strefy.json`).
  Potem zdarzenie można odtworzyć. Wymaga działającego strumienia, czyli `scan.py --panel`.

Przy pierwszym uruchomieniu panel sam trenuje model stref (`esp_workshop/tools/train_zones.py` na nagraniach
`lezaki2–4`, ok. 20 s → `state/strefy_model.joblib`) i buduje zdarzenie demonstracyjne `demo_lezaki5`.
To nagrania `lezaki5`, których model nie widział: kolejno pusta sala, A1, B1, C1, A2, B2, C2, bez wideo,
z prawdziwą etykietą przy mapie. Model trafia strefę w ok. 73% klatek (losowo byłoby 14%). Ręcznie:

```bash
.venv/bin/python zones.py model                    # trening modelu stref
.venv/bin/python zones.py demo                     # zdarzenie demonstracyjne z lezaki5
.venv/bin/python zones.py build zdarzenia/<nazwa>  # ponowne przeliczenie nagranego zdarzenia
```

Te same akcje są dostępne przez API (np. dla prawdziwego czytnika kart):
`curl -X POST http://127.0.0.1:8000/api/karta`, `…/api/dym?stan=1`, `…/api/strefa?stan=1|0|auto`,
`…/api/potwierdz?blok=wszystkie`, stan: `curl http://127.0.0.1:8000/api/stan`.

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
| `scan.py` | uruchomienie skanowania: nadawca esp_workshop + podgląd flag w terminalu |
| `realtime.py` | CLI: `live` (strumień UDP), `replay`, `report` |
| `panel.py` | panel alarmowy: scenariusze, alarmy, serwer HTTP i API |
| `web/panel.html` | strona panelu (kamera w blokach, schemat, flagi, sterowanie, dziennik, mapa stref) |
| `zones.py` | mapa stref z esp_workshop: model, przeliczanie nagranych zdarzeń, demo |
| `zdarzenia/` | nagrane zdarzenia (kamera + CSI + mapa stref), poza gitem |
| `rt_engine.py` | silnik: łącza, historia 5 min, podstawa i kalibracja, flagi, potwierdzanie, zdarzenia, anomalie |
| `rt_sources.py` | źródła pakietów: strumień UDP z esp_workshop i pliki CSV |
| `dsp.py` | normalizacja AGC, filtr Hampela, resampling, filtr, PCA |
| `debounce.json` | liczby sekund potwierdzających flagi |
| `state/` | historia i kalibracja (tworzone w trakcie działania, poza gitem) |
| `output/` | raporty z `report` (poza gitem) |
