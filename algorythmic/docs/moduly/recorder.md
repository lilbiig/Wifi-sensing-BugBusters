# `recorder.py`: nagrywanie danych z odbiorników z flagami

Z opcją `--nagraj` (`scan.py`, `realtime.py live`) każdy pakiet CSI odebrany ze strumienia `esp_workshop` trafia do pliku
CSV razem z decyzją silnika, która obowiązywała w chwili pakietu. Takie nagranie służy do sprawdzania flag z wideo
i do ponownego przeliczenia innymi wersjami silnika.

```bash
.venv/bin/python scan.py --nagraj                              # -> output/nagranie_<data>.csv
.venv/bin/python scan.py --nagraj output/test_4m.csv
.venv/bin/python realtime.py live --nagraj
.venv/bin/python realtime.py report output/nagranie_<data>.csv --calib-s 20 --walk-s 20 --walk-start 45   # ponowne przeliczenie
```

## Kolumny

| kolumny | zawartość |
|---|---|
| `pc_time, label, person, rep, rx, link` | jak w nagraniach `esp_workshop` (`pc_time` = zegar komputera z odbiornikami) |
| `decyzja_t` | czas decyzji silnika (epoch), z której pochodzą flagi; silnik decyduje co 1 s |
| `tryb` | tryb podstawy albo etap kalibracji: `kalibracja pustej sali`, `kalibracja: czekam na osobę kalibrującą…`, `kalibracja z osobą: …`, `pusty pokój`, … |
| `nikogo_nie_ma`, `ktos_jest`, `ktos_idzie`, `wiecej_niz_jedna_osoba`, `idzie_wiecej_niz_jedna`, `wzmozony_ruch` | flagi 0/1; puste w czasie rozpoznawania łączy i kalibracji |
| `zdarzenia` | zdarzenia z tej decyzji (`weszla_jedna_osoba`, `weszlo_wiecej_niz_jedna`, `wszyscy_wyszli`, `ruch_po_bezruchu`), wpisane tylko przy pierwszym pakiecie po decyzji |
| `anomalie` | klucze aktywnych anomalii, rozdzielone `;` |
| `energia_6s`, `ruch_4s`, `zmiana_kanalu` | główne cechy decyzji: energia ruchu / pusta sala (6 s), udział aktywnych ramek (4 s), zmiana profilu / szum |
| `type … CSI_DATA` | 26 kolumn linii `CSI_DATA` bez zmian (RSSI, kanał, tablica CSI) |

Kolumny decyzji stoją **przed** `type`, więc `rt_sources.ReplaySource` czyta plik jak każde nagranie (szuka kolumn
`pc_time`, `rx`, `type`). Flagi pakietu pochodzą z decyzji sprzed niego: zdarzenie w sali pojawia się w flagach
z opóźnieniem detekcji ~1–2 s plus potwierdzanie (`debounce.json`).

## Klasa `CsvRecorder`

| metoda | opis |
|---|---|
| `CsvRecorder(path)` | otwiera plik i zapisuje nagłówek |
| `decision(out)` | wynik `Engine.step`; obowiązuje dla kolejnych pakietów |
| `packet(fields)` | 32 pola linii strumienia (`UdpSource.last_fields`) → jeden wiersz |
| `close()` | zamyka plik (plik jest też opróżniany co 500 wierszy, więc przerwany program zostawia prawie pełne nagranie) |

Historia silnika (5 min) nie jest już zapisywana do pliku JSON; jedynym zapisem danych z flagami jest to nagranie.
