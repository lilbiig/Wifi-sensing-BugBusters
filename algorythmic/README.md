# algorythmic – flagi CSI z ESP32 w czasie rzeczywistym

Wykrywanie sytuacji w sali na podstawie CSI z ESP32: jeden nadajnik i dwa odbiorniki z `esp_workshop`.
Działa na żywo z płytek USB albo na zadanym pliku CSV. Używa wyłącznie przetwarzania sygnału i stałych progów,
bez uczenia maszynowego.

**Dokumentacja:** [docs/](docs/README.md): przegląd i architektura, [metoda analizy z wykresami](docs/metoda.md),
[walidacja na nagraniach z osią czasu](docs/walidacja.md) i [opis każdego modułu](docs/README.md#spis-treści).

## Instalacja

```bash
./setup_venv.sh            # .venv z numpy, scipy, pyserial, scikit-learn (model stref dla mapy K7)
```

## Test na żywo

Dane na żywo pochodzą ze strumienia UDP z `esp_workshop` (`./esp.sh stream`, opis w `esp_workshop/STREAM_PROTOCOL.md`).
Najprościej uruchomić wszystko jednym poleceniem:

```bash
.venv/bin/python scan.py                                  # odliczanie esp_workshop 10 s, kalibracja 20 s + osoba 20 s
.venv/bin/python scan.py --delay 5 --calib-s 30           # inne opóźnienie startu i dłuższa kalibracja
.venv/bin/python scan.py --rx RX1=/dev/ttyUSB0 --rx RX2=/dev/ttyUSB1   # porty odbiorników podane ręcznie
.venv/bin/python scan.py --baseline state/baseline.json   # bez ponownej kalibracji (ta sama sesja)
.venv/bin/python scan.py --walk-s 0                       # bez kalibracji z osobą (progi domyślne)
.venv/bin/python scan.py --nagraj                         # + nagranie CSV: dane z odbiorników z flagami
```

1. `scan.py` uruchamia nadawcę `esp_workshop`. Gdy esp_workshop nie ma własnego `.venv`, ten sam
   `tools/csi_record.py --stream` startuje bezpośrednio. Jego komunikaty, ewentualne pytanie o porty
   i **odliczanie** (domyślnie 10 s, `--delay` zmienia) widać w terminalu. To czas na opuszczenie sali.
2. Po odliczaniu ekran przełącza się na podgląd: rozpoznanie łączy, **kalibracja pustej sali** (pasek postępu,
   `--calib-s`), potem **kalibracja z osobą**. Program zatrzymuje się, aż osoba kalibrująca wejdzie do sali i naciśnie
   Enter (albo „Jestem w sali – kontynuuj kalibrację” w panelu). Potem ta jedna osoba chodzi normalnie po całej sali przez
   `--walk-s` s (domyślnie 20). Z energii jej ruchu ustawiają się progi „więcej niż 1 osoba” i „wzmożony ruch”, bo
   energia jednej osoby zależy od ustawienia płytek (krótkie łącze daje kilka razy więcej niż 12 m). Dalej są flagi z czasem trwania, paski ruchu, energii i zmiany kanału, ostatnie zmiany flag,
   zdarzenia, anomalie i status nadawcy.
3. Ctrl+C kończy. Nadawca się zamyka, a zapisują się: kalibracja (`state/baseline.json`), raport zmian flag
   (`output/scan_<data>_raport.txt`), log nadawcy (`state/esp_stream.log`) i z `--nagraj` nagranie
   `output/nagranie_<data>.csv`: każdy pakiet z odbiorników w formacie nagrań esp_workshop, a przed kolumną `type`
   decyzja silnika z tej chwili (tryb, flagi 0/1, zdarzenia, anomalie, główne cechy). Nagranie da się odtworzyć:
   `realtime.py report output/nagranie_<data>.csv` (opis kolumn: [docs/moduly/recorder.md](docs/moduly/recorder.md)).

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
| K1 Hol wejściowy | wejście na kartę | ALARM | w ciągu 20 s (`--okno-karty`) od odbicia karty pojawi się więcej niż jedna osoba w ruchu; opcjonalnie wejście do pustej sali bez karty | po 20 s albo po potwierdzeniu |
| K2 Magazyn | zadymienie | ALARM | dym włączony i ktoś jest w sali (obraz w bloku jest wtedy „zadymiony”) | 5 s po ustaniu warunku |
| K3 Serwerownia | strefa zamknięta | ALARM | strefa zamknięta (przełącznik albo `--godziny-zamkniecia 22:00-06:00`) i ktoś jest w sali | 5 s po ustaniu warunku |
| K4 Open space | wzmożony ruch | ostrzeżenie | flaga „wzmożony ruch” | 5 s po ustaniu warunku |
| K5 Laboratorium | anomalie | ostrzeżenie | każda nowa anomalia | po 20 s albo po potwierdzeniu |
| K6 Korytarz | kamera kontrolna | – | nic (obraz porównawczy) | – |
| K7 Sala konferencyjna | mapa stref z esp_workshop | – | wideo + heatmapa + flagi z nagrania w pętli (niżej) | – |

**Alarm:** czerwona pulsująca ramka, mały znak ⚠ w nagłówku bloku, plakietka z godziną i sygnał dźwiękowy.
**Ostrzeżenie:** tylko żółta ramka i plakietka, bez dźwięku. Potwierdzony alarm warunkowy milknie, dopóki
warunek nie ustąpi.

**Schemat pomieszczeń:** każde pomieszczenie ma kolor swojej kamery (zielony: spokój, żółty: ostrzeżenie,
czerwony: alarm). Kliknięcie pomieszczenia albo bloku otwiera obraz z kamery w okienku, które zamyka się
krzyżykiem, klawiszem Esc albo kliknięciem obok.

Z boku są też: flagi CSI, paski ruchu, energii i zmiany kanału z progami, postęp kalibracji, przyciski do
prezentacji („Odbij kartę”, „Dym”, „Strefa” wg godzin / zamknięta / otwarta, „Wejście bez karty”,
„Potwierdź wszystkie”) i dziennik. Panel nie potrzebuje internetu.

### Mapa stref z esp_workshop (kamera K7, sala konferencyjna) i pokazy z nagrań

Po najechaniu na kafel K7 albo na salę konferencyjną na schemacie pojawia się przycisk **„Mapa stref ▶”**. Otwiera on
okienko z obrazem z nagrania i heatmapą. Gdy pokaz mapy jest ustawiony, zwykłe kliknięcie kafla K7 też otwiera mapę.

Dwa niezależne pokazy, każdy to nagranie CSI (plik CSV albo folder) z opcjonalnym wideo, odtwarzane w pętli:

* **mapa** (K7): kafel K7 pokazuje wideo z nagrania, a jego okno mapę stref (heatmapa RTI, sektory A1–C2, strefa z modelu)
  i flagi silnika `rt_engine` (ktoś jest, więcej niż 1 osoba, ktoś idzie, wzmożony ruch). Wszystko liczone na **tych
  samych** pakietach. Reszta panelu działa dalej na żywo z ESP.
* **sala** (opcjonalnie): bloki K1–K6, alarmy i dziennik idą z nagrania zamiast z ESP, a wideo trafia do kafelków K1–K6.

Prezentacja: sala na żywo z ESP, mapa stref (K7) z nagrania (to samo robi `../start.sh`):

```bash
.venv/bin/python scan.py --panel --mapa-csv ../esp_workshop/data/pokaz \
    --mapa-wideo ../esp_workshop/IMG_3163_h264.mp4 --mapa-start 1.9
```

Bez ESP wystarczy sam panel: `.venv/bin/python panel.py --mapa-csv … --mapa-wideo … --mapa-start 1.9 [--sala-csv … --sala-wideo …]`.
Te same opcje przyjmuje `realtime.py live|replay --panel`.

* `--mapa-start S` to sekunda nagrania CSI, w której zaczyna się wideo (może być ujemna). Pętla obejmuje część wspólną CSV
  i wideo, więc CSV może być dłuższe. Dla `pokaz` + `IMG_3163` wynik 1,9 s pochodzi ze znaczników czasu: iPhone zaczął
  nagrywać o 19:30:19, a CSV o 19:30:17,54. W oknie mapy stref przyciski **±0,25 s** przesuwają wideo na żywo. Dziennik podaje wtedy
  wartość do wpisania w komendzie.
* Gdy pliki są podane w komendzie startu, panel **nie pokazuje ładowania plików** (API też je odrzuca). Bez nich
  formularz w oknie mapy stref pozwala wskazać CSV/folder i wideo.
* **Pusta sala** (kalibracja obu algorytmów) jest dokładana przed nagraniem: folder `pusty` tej samej sesji, a gdy samo
  nagranie jest jedyną etykietą sesji (jak `pokaz`, zapisane jako „pusty”, choć ktoś chodzi), `pusty` z najbliższej
  wcześniejszej sesji z tymi samymi płytkami (tu `lezaki5/pusty`). Można ją wskazać ręcznie: `--mapa-pusta`.
* Wideo najlepiej w H.264 (`.mp4`), bo HEVC z iPhone'a (`.MOV`) nie działa w każdej przeglądarce. Konwersja:
  `ffmpeg -i IMG.MOV -c:v libx264 -crf 22 -vf scale=1280:-2 -an -movflags +faststart IMG_h264.mp4`.
* Przeliczenie trwa kilka–kilkadziesiąt sekund i trafia do `state/pokaz/`, więc kolejne starty są natychmiastowe. Model
  stref `state/strefy_model.joblib` powstaje sam przy pierwszym użyciu (wymaga scikit-learn z `requirements.txt`).
* `.venv/bin/python pokaz.py <csv|folder>` przelicza nagranie i wypisuje podsumowanie flag (test).
* Mapa stref jest liczona co 0,12 s (`ZSTEP` w `pokaz.py`). Heatmapa i pozycja korzystają z kroczącego okna ostatnich 2 s (`HEAT_WIN`),
  a wynik łącza to mediana z 3 ostatnich klatek (`HEAT_MED`), więc pojedyncza szpilka nie zapala mapy. Model stref
  liczy na oknie z treningu (2 s). Po zmianie tych stałych uruchom `pokaz.py <nagranie> --bez-cache`.
* Filtry wyświetlania są w `web/panel.html` (wystarczy odświeżyć stronę):
  * `PROG_AKT` i `PROG_OBEC` to próg aktywacji;
  * `POTW_WEJ_S` to czas (s) z rzędu ponad progiem, zanim mapa się zapali;
  * `PROG_GASZ` i `POTW_WYJ_S` to histereza gaszenia: mapa gaśnie po `POTW_WYJ_S` s z rzędu poniżej `PROG_GASZ` × próg;
  * `KOMP_OKNA_S` kompensuje opóźnienie okna 2 s względem filmu (klatka z t + 0,75 s);
  * `POTW_SKOK_S` mówi, ile sekund z rzędu musi się utrzymać strefa odległa o więcej niż 1 kratkę, zanim zastąpi bieżącą.
  * `POTW_ZMIANA_S` to samo dla strefy sąsiedniej (bez jednoklatkowych mignięć);
  * `WSPARCIE` i `P_MIN`: strefa świeci tylko tam, gdzie świeci heatmapa (średnia jasność strefy ≥ `WSPARCIE` × maksimum), wybierana jest najbardziej prawdopodobna taka strefa.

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
| ktoś idzie | ≥ 30% ramek Dopplera aktywnych w ostatnich 4 s (energia po odjęciu szumu szerokopasmowego) |
| więcej niż jedna osoba | mediana energii ruchu z 6 s ≥ 5.2× (po kalibracji z osobą: 1.1 × p90 energii jej chodu). Tylko w ruchu: wykrywanie stojących osób jest wyłączone (`STATIC_MULTI`), bo jedna stojąca osoba dawała to samo co dwie |
| idzie więcej niż jedna osoba | obie powyższe |
| wzmożony ruch | ktoś idzie i **szybkie składowe** (energia Dopplera ≥ 13 Hz ponad poziom bez ruchu) ≥ 1.2 × chód 1 osoby z kalibracji (bez kalibracji 3× pustej sali) **albo** naraz: energia ≥ 1.5 × próg „więcej niż 1” i ≥ 2× typowego ruchu z 5 min |
| zdarzenie: weszła jedna osoba / weszło więcej | do **pustej** sali: ≥ 1.5 s ciszy, potem ≥ 3 s ruchu |
| zdarzenie: wszyscy wyszli | obecność zgasła w ciągu 20 s od ostatniego ruchu |
| zdarzenie: ruch po bezruchu | inne przejście z bezruchu w ruch (wstanie, wejście albo wyjście przy osobach w sali) |
| anomalie | spadek lub brak pakietów, RSSI ±3 dB, obcy nadawcy, szum szerokopasmowy (zakłócenia – flagi ruchu mniej pewne), skok kanału bez ruchu (drzwi?), duża trwała zmiana kanału, ruch widoczny tylko na drugim łączu, zmiana otoczenia |

**Potwierdzanie.** Flaga zmienia się dopiero wtedy, gdy surowy wynik utrzyma się przez N kolejnych sekund
(`debounce.json`): obecność 2/6 (włącz/wyłącz), ruch 2/2, więcej osób 3/10, wzmożony ruch 3/2, anomalie 3/6, cecha „więcej niż 1 bez ruchu” 3/3.
Do tego dochodzi ok. 1–2 s opóźnienia samej detekcji ruchu.

## Podstawa (punkt odniesienia)

* **pusty pokój (kalibracja)**: z `--calib-s` albo `--baseline`. To zalecany tryb.
* **pusty pokój**: sekundy z historii (ostatnie 5 minut), w których system pewnie orzekł „pusto”.
* **tło startowe**: brak kalibracji. Podstawą są najspokojniejsze chwile od startu. Jeśli ktoś był w sali od
  początku, potraktuje go jako tło i wykryje tylko zmiany.
* **z pamięci**: gdy przez 5 minut sala nie była pusta, używana jest ostatnia wyznaczona podstawa.

Historia ostatnich 5 minut jest trzymana tylko w pamięci (nie jest zapisywana do pliku). Przy trwałej zmianie kanału bez żadnego ruchu przez 3 min podstawa jest przestawiana
(anomalia „zmiana otoczenia”). Dlatego osoba zupełnie nieruchoma dłużej niż 3 min może zostać uznana za tło.

## Znane ograniczenia

Wyniki pochodzą z dwóch długich nagrań z osią czasu spisaną przez operatora. Trafność zbalansowana to średnia
z trafnych sekund przy włączonej i wyłączonej flagi:

| flaga | sala pusta przy starcie (dlugie2) | ktoś w sali przy starcie (1605) |
|---|---|---|
| ktoś jest | 100% | 50% |
| ktoś idzie | 100% | 100% |
| więcej niż jedna osoba | 81% | 70% |
| wzmożony ruch | 66% | 99% |

Oba nagrania są oceniane bez kalibracji z osobą. Trzy próby z 2 grudnia w jednej sali (nadajnik ~12 / 9 / 5 m od
odbiorników, z kalibracją z osobą): ktoś idzie 85 / 87 / 92%, więcej niż jedna osoba 70 / 80 / 54%, wzmożony ruch
96 / 83 / 67% (wszystkie 5 epizodów wykryte, 2 fałszywe ostrzeżenia – w próbie 12 m z zakłóceniami radiowymi);
szczegóły w [docs/walidacja.md](docs/walidacja.md).

* Przy osobach w sali **kierunku (wejście czy wyjście) nie da się ustalić z 2 łączy**. Dlatego takie zdarzenie
  ma nazwę „ruch po bezruchu”.
* **Liczba osób opiera się wyłącznie na ruchu.** Stojących osób energia nie widzi, a zmiana profilu przy krótkich łączach
  jest dla jednej i dwóch osób taka sama, więc reguła „bez ruchu” jest wyłączona (`STATIC_MULTI` w `rt_engine.py`).
  Przy łączu ~5 m jedna osoba blisko płytek daje tyle energii co dwie. To „prawdopodobnie więcej niż 1” do sprawdzenia
  kamerą, a nie liczenie.
* **Bez kalibracji na pustej sali obecność bywa błędna przez całą sesję.**

## Pliki

| plik | zawartość |
|---|---|
| `scan.py` | uruchomienie skanowania: nadawca esp_workshop + podgląd flag w terminalu |
| `realtime.py` | CLI: `live` (strumień UDP), `replay`, `report` |
| `recorder.py` | nagrywanie danych z odbiorników z flagami do CSV (`--nagraj`) |
| `panel.py` | panel alarmowy: scenariusze, alarmy, serwer HTTP i API |
| `web/panel.html` | strona panelu (kamera w blokach, schemat, flagi, sterowanie, dziennik, mapa stref) |
| `pokaz.py` | pokaz z nagrania: CSV/folder → flagi silnika + mapa stref na tej samej osi czasu (pętla w panelu) |
| `zones.py` | mapa stref z esp_workshop: model, klatki heatmapy (używane przez `pokaz.py`) |
| `rt_engine.py` | silnik: łącza, historia 5 min, podstawa i kalibracja, flagi, potwierdzanie, zdarzenia, anomalie |
| `rt_sources.py` | źródła pakietów: strumień UDP z esp_workshop i pliki CSV |
| `dsp.py` | normalizacja AGC, filtr Hampela, resampling, filtr, PCA |
| `debounce.json` | liczby sekund potwierdzających flagi |
| `docs/` | dokumentacja projektu i modułów, wykresy (`docs/make_figures.py` liczy je z nagrań) |
| `state/` | historia i kalibracja (tworzone w trakcie działania, poza gitem) |
| `output/` | raporty z `report` (poza gitem) |
