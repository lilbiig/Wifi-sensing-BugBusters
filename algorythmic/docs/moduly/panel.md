# `panel.py` + `web/panel.html`: panel alarmowy

Panel zamienia flagi silnika na **scenariusze bezpieczeństwa** i pokazuje je w przeglądarce: obraz z kamery laptopa w siedmiu
blokach, schemat pomieszczeń, flagi, sterowanie i dziennik. Działa lokalnie, bez internetu i bez zewnętrznych bibliotek
(serwer: `http.server` z biblioteki standardowej, strona: czysty HTML/JS).

Uruchamianie:

```bash
.venv/bin/python scan.py --panel                                       # na żywo (terminal + panel)
.venv/bin/python realtime.py replay nagranie.csv --calib-s 20 --panel  # z nagrania, tempo rzeczywiste
.venv/bin/python panel.py --mapa-csv ../esp_workshop/data/pokaz --mapa-wideo ../esp_workshop/IMG_3163_h264.mp4 --mapa-start 1.9
                                                                       # bez ESP: tylko pokazy z nagrań
```

## Architektura

```mermaid
flowchart LR
    ENG[rt_engine.step] -- out --> UPD[Panel.update]
    SHOW[pokaz sali<br/>_show_player co 0,1 s] -- out z nagrania --> UPD
    UPD --> BL[(stan bloków,<br/>dziennik)]
    OP[przyciski / API<br/>karta, dym, strefa] --> BL
    BL -- GET /api/stan co 0,5 s --> WEB[panel.html]
    PK[pokaz.build] -- dane.json --> WEB
    WEB -- POST /api/… --> OP
```

`Panel.update(out, eng)` jest wołane co sekundę z pętli `realtime.run` albo `scan.py` i zwraca nowe zgłoszenia
`(blok, tekst, poziom)`. Program wywołujący wypisuje je w terminalu i dodaje do raportu.

## Scenariusze (bloki)

| blok | kamera / pomieszczenie | poziom | warunek | wygaszanie |
|---|---|---|---|---|
| `wejscie_karta` | K1 Hol wejściowy | ALARM | w ciągu 20 s (`card_window`, opcja `--okno-karty`) od odbicia karty zbocze flagi „więcej niż 1 osoba” albo zdarzenie „weszło więcej niż jedna”; opcjonalnie (`/api/bez_karty`) wejście do pustej sali bez karty w ostatnich 20 s | zatrzaśnięty: 20 s (`hold_s`) albo potwierdzenie |
| `zadymienie` | K2 Magazyn | ALARM | dym włączony **i** ktoś jest | 5 s po ustaniu warunku |
| `strefa_zamknieta` | K3 Serwerownia | ALARM | strefa zamknięta (przełącznik albo `--godziny-zamkniecia 22:00-06:00`) **i** ktoś jest | 5 s po ustaniu warunku |
| `wzmozony_ruch` | K4 Open space | OSTRZEŻENIE | flaga „wzmożony ruch” | 5 s po ustaniu warunku |
| `anomalie` | K5 Laboratorium | OSTRZEŻENIE | każda nowa anomalia (osobny wpis) albo brak danych z łącza głównego | zatrzaśnięty: 20 s albo potwierdzenie |
| `kontrolna` | K6 Korytarz | – | obraz porównawczy, bez detekcji | – |
| `mapa_stref` | K7 Sala konferencyjna | – | pokaz mapy stref i flag z nagrania ([pokaz.md](pokaz.md)) | – |

Zasady:

- Alarm warunkowy potwierdzony przez operatora jest **wyciszony**, dopóki warunek nie ustąpi (`wyciszony`), więc nie wraca co sekundę.
- W czasie kalibracji i rozpoznawania łączy (`mode` zaczyna się od `kalibracja` / `identyfikacja łączy`) alarmy nie są oceniane.
- Wzmożony ruch i anomalie są **ostrzeżeniami** (żółta ramka, bez dźwięku), bo mają więcej fałszywych zgłoszeń
  (swoistość wzmożonego ruchu ~90%, patrz [walidacja](../walidacja.md)).

## API (JSON)

| metoda i ścieżka | działanie |
|---|---|
| `GET /` | strona `web/panel.html` |
| `GET /api/stan` | migawka: tryb, flagi, cechy i progi, łącza (pakiety/s), kalibracja, bloki, wejścia operatora, stan pokazów, dziennik |
| `POST /api/karta[?id=…]` | odbicie karty (np. z prawdziwego czytnika) |
| `POST /api/dym?stan=1\|0` | dym włącz/wyłącz |
| `POST /api/strefa?stan=1\|0\|auto` | strefa zamknięta / otwarta / według godzin |
| `POST /api/bez_karty?stan=1\|0` | alarm przy wejściu bez karty |
| `POST /api/potwierdz?blok=<blok>\|wszystkie` | potwierdzenie alarmów |
| `POST /api/kalibracja?akcja=dalej\|pomin` | kalibracja z osobą: osoba kalibrująca jest w sali (start chodu) / pomiń (409, gdy kalibracja z osobą nie trwa) |
| `GET /api/pokaz/podpowiedzi` | podpowiedzi ścieżek (sesje `esp_workshop/data`, pliki wideo) |
| `POST /api/pokaz?cel=mapa\|sala&csi=…&wideo=…&start=…&calib=…` | wczytaj pokaz z nagrania (403, gdy pliki podano w komendzie startu) |
| `POST /api/pokaz/stop\|pauza\|skok\|sync?cel=…` | koniec, pauza (`stan`), skok (`t`), synchronizacja wideo (`start`) |
| `GET /pokaz/<cel>/dane.json` | wynik `pokaz.build` dla przeglądarki (mapa stref + flagi z nagrania) |
| `GET /pokaz/<cel>/wideo` | plik wideo z obsługą `Range` (przewijanie) |
| `GET /api/wideo/lista` | pliki wideo z repo do wyboru jako obraz kamery |
| `GET /wideo?p=<ścieżka>` | jeden z tych plików (tylko z listy), z obsługą `Range` |

```bash
curl -X POST http://127.0.0.1:8000/api/karta
curl -X POST "http://127.0.0.1:8000/api/strefa?stan=1"
curl -s http://127.0.0.1:8000/api/stan | python3 -m json.tool | head
```

## Klasa `Panel`

```python
Panel(port=8000, host="127.0.0.1", card_window=20.0, hold_s=20.0, closed_hours=None, open_browser=True, shows=None)
```

| metoda | opis |
|---|---|
| `update(out, eng)` | decyzja silnika → stan bloków; gdy działa pokaz sali, decyzje na żywo są pomijane |
| `snapshot()` | stan dla `/api/stan` |
| `load_show(cel, csi, video, calib, vstart, pusta)` | przeliczenie pokazu w tle (wątek) i start pętli |
| `stop_show(cel)`, `seek_show(cel, t, pause, vstart)` | sterowanie pokazem |
| `packet(p)` | zostawione dla zgodności z `realtime.run` (nic nie robi) |
| `close()` | zatrzymanie serwera |

Funkcje: `in_hours(ts, ranges)` (zakresy `HH:MM-HH:MM`, także przez północ), `add_show_args(ap)` i `shows_from_args(a)`
(opcje `--mapa-*`/`--sala-*` wspólne dla `panel.py`, `scan.py`, `realtime.py`).

Wszystkie zmiany stanu odbywają się pod `self.lock`, bo serwer HTTP jest wielowątkowy (`ThreadingHTTPServer`).

## Strona `web/panel.html`

- **Kafle kamer** (K1–K7): obraz z kamery laptopa (`getUserMedia`, przycisk „Włącz kamerę”), ramka w kolorze poziomu,
  plakietka z godziną alarmu, mały znak ⚠, sygnał dźwiękowy przy alarmie. K2 przy dymie dostaje efekt „zadymienia”.
  Przy aktywnym pokazie mapy K7 pokazuje wideo z nagrania. Kliknięcie w kafel K7 otwiera podgląd (jak inne kamery),
  a przycisk **„Mapa stref ▶”** w prawym dolnym rogu kafla albo w podglądzie otwiera okno mapy stref.
- **Źródło obrazu osobno dla każdego pomieszczenia** (w oknie podglądu kamery, pole „Obraz w tym pomieszczeniu”):
  domyślna kamera (przycisk „Włącz kamerę”), konkretna kamera (wbudowana, iPhone przez Continuity Camera, USB),
  nagranie z repo, plik wideo z dysku albo brak obrazu. Wybór jest zapamiętany w przeglądarce (`localStorage`), plik
  z dysku trzeba wskazać ponownie po odświeżeniu. Film pokazu z nagrania (K7 / sala) ma pierwszeństwo.
- **Schemat pomieszczeń** (SVG): każde pomieszczenie ma kolor swojej kamery (zielony / żółty / czerwony). Kliknięcie
  otwiera okno kamery. Na sali konferencyjnej jest przycisk **„Mapa stref ▶”**, a na kafel K7 pojawia się on po najechaniu.
- **Flagi CSI i paski cech** z progami: ruch, energia, zmiana kanału; pasek kalibracji.
- **Sterowanie:** odbij kartę, dym, strefa (wg godzin / zamknięta / otwarta), wejście bez karty, pokaz K7, potwierdź wszystkie.
- **Dziennik** alarmów, zdarzeń i działań operatora.
- **Okno mapy stref:** wideo z nagrania obok heatmapy (paleta inferno) z sektorami, płytkami i pozycją. Do tego paski
  prawdopodobieństwa stref, flagi silnika z tego samego nagrania, pasek przewijania, pauza i synchronizacja wideo ±0,25 s.
- **Wideo pokazu:** film K7 to jeden element `<video>` (`#zvid`), przenoszony między kafelkiem, podglądem i oknem mapy.
  Przy przełączaniu film się nie przeładowuje, tylko gra dalej. Co 0,2 s jest dociągany do zegara pokazu
  (czas wideo = pozycja CSI − start wideo). Heatmapa bierze klatkę z tego samego zegara.
- **Filtry mapy stref** (stałe na początku sekcji mapy w `panel.html`, liczone raz dla całego nagrania w `zPrep`):
  - próg aktywacji `PROG_AKT` / `PROG_OBEC`: poniżej niego mapa jest „ciemna”, bez strefy i pozycji;
  - mapa zapala się po `POTW_WEJ_S` s ponad progiem i gaśnie po `POTW_WYJ_S` s z rzędu poniżej `PROG_GASZ` × próg;
  - strefa musi być wsparta przez heatmapę: średnia jasność strefy ≥ `WSPARCIE` × maksimum, prawdopodobieństwo ≥ `P_MIN`;
  - zmiana strefy na sąsiednią musi się utrzymać `POTW_ZMIANA_S` s, a na odległą o więcej niż 1 kratkę `POTW_SKOK_S` s.
  - klatka opisuje ostatnie 2 s, więc spóźnia się względem filmu; przy czasie filmu t pokazywana jest klatka z t + `KOMP_OKNA_S` (0,75 s).
- Stan pobierany jest co 0,5 s (`/api/stan`). Brak połączenia sygnalizuje plakietka w nagłówku.
- Parametry testowe w adresie: `#kamera=<blok>` otwiera okno bloku, `#autokamera` włącza kamerę, `#pokaz` / `#strefy`
  otwiera okno mapy stref.
