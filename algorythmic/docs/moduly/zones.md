# `zones.py`: mapa stref z esp_workshop

Most między `algorythmic` a mapą stref zespołu `esp_workshop` (`tools/live_map.py`, klasa `Live`). Liczy dokładnie tym
samym kodem co `./esp.sh live`, ale **offline**: z nagrania powstają klatki heatmapy co 0,5 s, które panel odtwarza
razem z wideo. Folder `esp_workshop` jest tylko importowany (`sys.path`), nigdy modyfikowany.

Metoda (RTI + las losowy) jest opisana w [metoda.md, punkt 10](../metoda.md#10-mapa-stref-esp_workshop), a trafność
w [walidacja.md, punkt 5](../walidacja.md#5-mapa-stref).

```bash
.venv/bin/python zones.py model                    # trening modelu stref (lezaki2–4) -> state/strefy_model.joblib
.venv/bin/python zones.py demo [--sesja lezaki5]   # zdarzenie demonstracyjne z nagrań (po 1 na etykietę, bez wideo)
.venv/bin/python zones.py build zdarzenia/<nazwa>  # przelicz zdarzenie z kamera.webm + csi.csv + meta.json
```

## Funkcje

| funkcja | opis |
|---|---|
| `train_model(out=MODEL)` | uruchamia `esp_workshop/tools/train_zones.py lezaki2 --extra lezaki3 --extra lezaki4 --out state/strefy_model.joblib` |
| `ensure_model()` | ścieżka modelu; trenuje, gdy go brak (pierwsze użycie trwa dłużej) |
| `_live(layout, model_path)` | instancja `live_map.Live` bez okna i dźwięku (`SimpleNamespace` zamiast argumentów CLI) |
| `baseline_from_rows(rows, L, until)` | podstawa pustej sali z wierszy do czasu `until`, ta sama matematyka co `Live.calibrate_live` (średni profil na aktywnych podnośnych i statystyki przesunięcia/zmienności z okien 2 s). Wymaga ≥ 20 pakietów na łącze. |
| `_frames(L, rows, t0, truth=None, calib_until=None)` | symulacja zegara: co 0,5 s `L.ingest` + `L.step`, a z każdej klatki obraz, status, pozycja, strefa, prawdopodobieństwa i wyniki łączy |
| `_downsample(img)` | heatmapa zmniejszona do siatki 40 × 32 (średnie bloków) |
| `build_demo(session)` | demo z nagrań sesji: podstawa z `csi_dataset.baseline`, po jednym nagraniu na etykietę, `truth` = etykieta → `zdarzenia/demo_<sesja>/strefy.json` |
| `build_event(event_dir)` | zdarzenie z `meta.json` (`t_start`, `calib_s`), `csi.csv` (`pc_time,rx,linia CSI_DATA`) i opcjonalnie `kamera.webm`. Pierwsze `calib_s` s to pusta sala. |
| `list_events()` | lista zdarzeń w `zdarzenia/` (gotowe, wideo, błąd, opis) |

`pokaz.py` używa `_live`, `baseline_from_rows`, `_frames` i `_layout_json` bezpośrednio, na pakietach już wczytanych
przez `rt_sources`.

## Format `strefy.json`

```json
{"zrodlo": "nagrania esp_workshop/data/lezaki5 (pusty, a1, b1, c1, a2, b2, c2)",
 "step": 0.5, "grid": [40, 32], "vmax": 16.45, "prog": 3.0, "video": null,
 "room": {"w": 5.0, "h": 4.0, "name": "Sala demo"},
 "nodes": [{"id": "TX1", "x": 0.0, "y": 2.0, "role": "sta"}, {"id": "RX1", "x": 5.0, "y": 0.0, "role": "ap"}, …],
 "zones": [{"id": "A1", "x0": 0.0, "y0": 0.0, "x1": 1.67, "y1": 2.0}, …],
 "frames": [{"t": 20.5, "img": [[…40 liczb…] × 32], "status": "Pusto", "pos": null, "zone": "pusty", "p": 0.537,
             "all": {"a1": 0.206, …, "pusty": 0.537}, "links": {"TX1>RX1": 0.03, "TX1>RX2": 2.05},
             "truth": "pusty"}, …]}
```

| pole klatki | znaczenie |
|---|---|
| `img` | heatmapa RTI (wynik zaburzenia), siatka 40 × 32 |
| `status`, `pos` | status i pozycja [m] z `live_map` |
| `zone`, `p`, `all` | strefa z modelu, jej prawdopodobieństwo i prawdopodobieństwa wszystkich stref |
| `links` | wynik zaburzenia (z-score) każdego łącza; `prog` = próg obecności `live_map` (3,0) |
| `truth`, `kalibracja` | etykieta nagrania (demo) i znacznik sekund kalibracji (zdarzenia) |

## Stałe

`STEP = 0.5` (s między klatkami), `GRID = (40, 32)`, `TRAIN_SESSIONS = ["lezaki2", "lezaki3", "lezaki4"]`,
`DEMO_SESSION = "lezaki5"`, `MODEL = state/strefy_model.joblib`, `EVENTS = zdarzenia/`.

Model stref jest wytrenowany dla jednego układu płytek (`Sala demo`, 5 × 4 m, TX1 przy lewej ścianie, RX1 i RX2
w prawych narożnikach). Dla innego ustawienia trzeba nagrać nowe sesje i wytrenować go ponownie.
