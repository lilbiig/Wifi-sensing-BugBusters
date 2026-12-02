# `realtime.py`: CLI flag (na żywo, odtwarzanie, raport)

Program wiersza poleceń, który łączy źródło pakietów ([`rt_sources`](rt_sources.md)) z silnikiem ([`rt_engine`](rt_engine.md))
i wypisuje wyniki. Ma trzy tryby:

| tryb | źródło | wynik |
|---|---|---|
| `live` | strumień UDP z `esp_workshop` (`./esp.sh stream`) | linie z flagami co sekundę (albo tylko zmiany); domyślnie kalibracja 20 s |
| `replay` | pliki CSV jako strumień, tempo `--speed` (1 = rzeczywiste, 0 = bez czekania) | jak `live` |
| `report` | pliki CSV z zachowanymi czasami | `output/<nazwa>_raport.txt`: zmiany flag, zdarzenia, anomalie, podsumowanie czasu flag |

```bash
.venv/bin/python realtime.py live                                   # :5001/:5002, kalibracja 20 s
.venv/bin/python realtime.py live --udp-ports RX1=6001,RX2=6002 --calib-s 30
.venv/bin/python realtime.py live --baseline state/baseline.json   # bez kalibracji
.venv/bin/python realtime.py replay nagranie.csv --speed 0 --changes-only
.venv/bin/python realtime.py replay nagranie.csv --calib-s 20 --panel     # zapas na prezentację
.venv/bin/python realtime.py report nagranie.csv --calib-s 20
```

## Opcje

Wspólne dla trybów:

| opcja | domyślnie | znaczenie |
|---|---|---|
| `--calib-s N` | live 20, replay/report 0 (0 przy `--baseline`) | pierwsze N s od rozpoznania łączy to pusta sala |
| `--baseline PLIK` | – | wczytaj kalibrację zamiast kalibrować |
| `--save-baseline PLIK` | live: `state/baseline.json` | zapis wyniku kalibracji (z progami z kalibracji z osobą) |
| `--walk-s N` | live 20, replay/report 0 | kalibracja z osobą po kalibracji pustej sali: tyle sekund chodzi jedna osoba |
| `--walk-start S` | zaraz po kalibracji | tylko replay/report: sekunda nagrania, w której osoba zaczyna chodzić (zamiast kliknięcia) |
| `--nagraj [PLIK.csv]` | – (live: `output/nagranie_<data>.csv`) | tylko live: każdy pakiet z odbiorników z bieżącymi flagami do CSV ([recorder.md](recorder.md)) |
| `--history S` | 300 | długość historii |
| `--sta-mac MAC` | wykrywany | MAC nadajnika |
| `--changes-only` | – | wypisuj tylko zmiany |
| `--log PLIK` | – | dopisuj pełny wynik `step` co sekundę (JSONL) |
| `--panel [PORT]` | – (8000) | panel alarmowy w przeglądarce (nie w `report`) |
| `--bez-przegladarki`, `--godziny-zamkniecia` | – | opcje panelu |
| `--mapa-csv/-wideo/-start/-pusta`, `--sala-…` | – | pokazy z nagrań w panelu (live, replay), patrz [pokaz.md](pokaz.md) |

W `live` silnik po kalibracji pustej sali **czeka** na potwierdzenie osoby kalibrującej: Enter w terminalu
(`'p'` + Enter pomija) albo przycisk w panelu. Przykład testu na nagraniu (pusta sala z lezaki5, potem jedna osoba):
`realtime.py replay ../esp_workshop/data/lezaki5/pusty ../esp_workshop/data/pokaz --speed 0 --calib-s 55 --walk-s 20 --walk-start 62`.

Tylko w `live`: `--udp-port` (port RX1, kolejne +1), `--udp-ports RX1=…,RX2=…`, `--udp-host` (`0.0.0.0` dla innego komputera).
W `replay`: `--speed`. W `report`: `--out`.

## Elementy modułu (używane też przez `scan.py`)

| nazwa | opis |
|---|---|
| `run(source, eng, printer, panel=None)` | główna pętla: pakiety → `eng.ingest`, co `HOP_S` → `eng.step` → `printer(out)` i `panel.update(out, eng)`. Ctrl+C kończy pętlę, a historia się zapisuje. |
| `Printer(changes_only, quiet, log)` | wypisuje linie `HH:MM:SS  FLAGI | ⚠ anomalie`, zbiera wpisy raportu (`lines`) i czas trwania flag (`dur`) |
| `write_report(path, printer, eng, sources)` | zapis raportu: nagłówek (łącza, potwierdzanie), wpisy, podsumowanie |
| `STATE_FLAGS`, `NAMES` | kolejność i polskie nazwy flag oraz zdarzeń |
| `clock(t)`, `elapsed(t, t0)` | formatowanie czasu |

Czas decyzji to zawsze czas strumienia (`next_hop` rośnie o 1 s od pierwszego pakietu). Dzięki temu `--speed 0` daje
identyczne flagi jak tempo rzeczywiste.

## Format raportu

Fragment prawdziwego raportu (`realtime.py report ../esp_workshop/data/dlugie2/0/0_osoba1_01.csv`, bez kalibracji):

```
Raport flag CSI – ../esp_workshop/data/dlugie2/0/0_osoba1_01.csv
Łącza: STA→RX1, STA→RX2, TX2→RX2 (główne STA→RX1)
Potwierdzanie (kolejne sekundy włącz/wyłącz): obecnosc 2/6, ruch 2/2, wiele_osob 3/10, wzmozony 5/2, anomalia 3/6, wiele_osob_statycznie 3/3
Flaga zmienia się, gdy surowy wynik utrzyma się przez tyle kolejnych sekund; do tego ok. 1–2 s opóźnienia detekcji ruchu.

16:38:04  czas 00:00  podstawa: identyfikacja łączy
16:38:06  czas 00:02  podstawa: kalibracja
16:38:15  czas 00:11  podstawa: tło startowe
16:38:15  czas 00:11  zmieniły się flagi na: nikogo nie ma
16:38:26  czas 00:22  podstawa: pusty pokój
16:38:31  czas 00:27  zmieniły się flagi na: ktoś jest
16:38:32  czas 00:28  anomalie: skokowa zmiana kanału bez ruchu (16:38:30) – drzwi? przestawienie?
16:38:36  czas 00:32  zdarzenie: weszło więcej niż jedna osoba (ruch od 16:38:32)
16:38:36  czas 00:32  zmieniły się flagi na: ktoś jest, ktoś idzie
16:38:40  czas 00:36  zmieniły się flagi na: ktoś jest, więcej niż jedna osoba, ktoś idzie, idzie więcej niż jedna osoba
…
Podsumowanie (z 289 s z decyzją):
  nikogo nie ma                        16 s  (6%)
  ktoś jest                           273 s  (94%)
  więcej niż jedna osoba              182 s  (63%)
  ktoś idzie                          208 s  (72%)
  idzie więcej niż jedna osoba        173 s  (60%)
  wzmożony ruch                        58 s  (20%)
```

Widać tu całą sekwencję: rozpoznanie łączy, tło startowe, przejście na „pusty pokój” po 8 s pewnej ciszy, skok kanału
przy otwieraniu drzwi i wejście kilku osób.
