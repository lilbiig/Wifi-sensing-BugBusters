# `pokaz.py`: pokazy z nagrań

Tryb prezentacji: wskazane nagranie CSI (plik albo folder), opcjonalnie z wideo, jest przeliczane **jednym przebiegiem
po tych samych pakietach** przez dwa algorytmy naraz:

- silnik flag [`rt_engine`](rt_engine.md): ktoś jest, więcej niż 1 osoba, ktoś idzie, wzmożony ruch, wejścia, anomalie;
- mapę stref `esp_workshop` przez [`zones`](zones.md): heatmapa RTI i strefa z modelu.

Wynik to jeden dokument z osią czasu względem początku nagrania. Panel odtwarza go w pętli, zsynchronizowany z wideo.
Nic nie jest zapisywane jako „zdarzenie” systemu.

```bash
.venv/bin/python pokaz.py ../esp_workshop/data/lezaki5          # przeliczenie i podsumowanie (test)
.venv/bin/python pokaz.py ../esp_workshop/data/pokaz --pusta ../esp_workshop/data/lezaki5/pusty
.venv/bin/python panel.py --mapa-csv ../esp_workshop/data/pokaz --mapa-wideo ../esp_workshop/IMG_3163_h264.mp4 --mapa-start 1.9
```

## Przebieg `build(csi_path, calib_s=None, log=print, use_cache=True, pusta=None)`

1. `resolve`: ścieżka bezwzględna albo względna do bieżącego katalogu, repo, `algorythmic` lub `esp_workshop`.
2. `csv_files`: plik albo wszystkie CSV w folderze (bez `labels.csv` i folderów zaczynających się od `_`, np. `_odrzucone`).
3. **Pusta sala do kalibracji** (`empty_room_files`), w tej kolejności:
   - wskazana przez `--pusta`;
   - folder `pusty` tej samej sesji;
   - gdy samo nagranie jest jedyną etykietą sesji (jak `pokaz`, zapisane jako „pusty”, choć ktoś chodzi): `pusty`
     z najbliższej wcześniejszej sesji o tych samych płytkach (te same MAC w `session.json`).

   Nagranie pustej sali jest doklejane **przed** właściwym nagraniem (kończy się 1 s przed nim) i służy za kalibrację
   obu algorytmów.
4. **Silnik** (`_engine_pass`): prefiks pustej sali, a potem **dwa przebiegi** po tych samych danych. Pierwszy rozgrzewa
   silnik (łącza, podstawa, historia), wynik pochodzi z drugiego. Dzięki temu każda pętla pokazu wygląda tak samo, także od
   pierwszej sekundy. Zapisywane są flagi, zdarzenia, anomalie, główne cechy i pakiety/s łączy.
5. **Mapa stref** (`_zones_pass`): układ sali z `session.json` (albo `esp_workshop/layout.json`), podstawa z pustej sali
   (albo z pierwszych `calib_s` s nagrania). Klatki liczy `_zone_frames` co `ZSTEP` = 0,12 s, z kroczącego bufora
   ostatnich `HEAT_WIN` = 2 s:
   - strefa pochodzi z modelu (`live_map.Live.step`, okno z treningu 2 s, wygładzanie 0,5 s);
   - heatmapę, pozycję i wyniki łączy liczy `_heat_step`. Robi to tą samą matematyką co `Live.step`, ale wynik każdego
     łącza to mediana z `HEAT_MED` = 3 ostatnich klatek, więc pojedyncza szpilka nie zapala mapy. Klatki z jeszcze
     niepełnym oknem (początek nagrania) są ciemne.

   Błąd mapy (np. brak modelu, inny układ łączy) nie zatrzymuje flag: dokument dostaje `strefy: null` i `strefy_blad`.
6. Wynik trafia do pamięci podręcznej `state/pokaz/<skrót>.json`. Skrót obejmuje wersję, pliki (ścieżka, rozmiar, czas
   modyfikacji), kalibrację i stałe mapy (`ZSTEP`, `HEAT_WIN`, `HEAT_MED`), więc kolejne uruchomienie jest natychmiastowe.

## Dokument wynikowy

Prawdziwy dokument dla `esp_workshop/data/pokaz` (skrócony):

```json
{"wersja": 5, "nazwa": "esp_workshop/data/pokaz", "sesja": "pokaz", "pliki": 1, "czas_s": 60.01,
 "kalibracja_s": 56.1, "pusta_sala": "esp_workshop/data/lezaki5/pusty", "lacze_glowne": "STA→RX1",
 "timeline": [{"od": 0.0, "do": 60.01, "nazwa": "pokaz/pusty#01"}],
 "silnik": [ …, {"t": 20.814, "mode": "pusty pokój", "flags": {…}, "events": [], "anomalies": [], "anomaly_keys": [],
             "features": {"active_fraction": 1.0, "energy_ratio_4s": 15.0, "energy_ratio_6s": 18.45, "dev_ratio": 5.4,
                          "path_speed_p90": 0.91}, "lacza": {"STA→RX1": 50, "STA→RX2": 49}}, … ],
 "strefy": {"step": 0.12, "okno_mapy": 2.0, "okno_modelu": 2.0, "grid": [40, 32], "vmax": 18.9, "prog": 3.0, "podstawa": "pusta sala: esp_workshop/data/lezaki5/pusty",
            "room": {…}, "nodes": […], "zones": […], "frames": [ …501 klatek… ]},
 "strefy_blad": null}
```

Podsumowanie z `pokaz.py` dla tego nagrania: 60 s, ktoś jest 60 s, ktoś idzie 55 s, więcej niż jedna osoba 53 s,
wzmożony ruch 15 s; mapa stref 501 klatek; przeliczenie ok. 20 s. Format klatek `frames` opisuje [zones.md](zones.md#format-strefyjson).

## Pozostałe funkcje

| funkcja | opis |
|---|---|
| `suggestions()` | podpowiedzi dla formularza w panelu: sesje `esp_workshop/data`, ich foldery etykiet, pliki wideo |
| `video_duration(path)` | długość wideo z atomu `mvhd` (mp4/mov/m4v), a gdy się nie da, przez `ffprobe` |
| `find_session(path)` | folder sesji z `session.json` (do 2 poziomów w górę) |
| `VIDEO_EXT` | obsługiwane rozszerzenia wideo |

## Synchronizacja z wideo

`--mapa-start S` (albo pole w formularzu) to sekunda nagrania CSI, w której zaczyna się wideo. Może być ujemna.
Pętla obejmuje część wspólną CSI i wideo. Dla `pokaz` + `IMG_3163` wartość 1,9 s wynika ze znaczników czasu: iPhone
zaczął nagrywać o 19:30:19, a CSV o 19:30:17,54. Przyciski ±0,25 s w oknie mapy stref poprawiają to na żywo, a dziennik
podaje wartość do wpisania w komendzie.
