# Konfiguracja, instalacja i katalogi robocze

## `debounce.json`

Liczba kolejnych sekund (decyzji), przez które surowy wynik musi się utrzymać, żeby flaga się włączyła (`on`)
albo wyłączyła (`off`). Wczytywany przy imporcie `rt_engine`. Gdy pliku brak albo jest uszkodzony, obowiązują te same
wartości wpisane w kod.

```json
{
  "debounce": {
    "obecnosc":   {"on": 2, "off": 6},
    "ruch":       {"on": 2, "off": 2},
    "wiele_osob": {"on": 3, "off": 10},
    "wzmozony":   {"on": 5, "off": 2},
    "anomalia":   {"on": 3, "off": 6},
    "wiele_osob_statycznie": {"on": 3, "off": 3}
  }
}
```

Pochodzenie wartości i wykres działania: [metoda.md, punkt 7](../metoda.md#7-potwierdzanie-debounce). Zwiększenie
`on` zmniejsza liczbę fałszywych alarmów kosztem opóźnienia. Zwiększenie `off` usuwa migotanie, ale wydłuża
wygaszanie.

## `requirements.txt` i `setup_venv.sh`

| pakiet | do czego |
|---|---|
| `numpy`, `scipy` | silnik i DSP |
| `pyserial` | uruchamianie nadawcy `esp_workshop` bezpośrednio (`scan.py --direct`) |
| `scikit-learn`, `joblib` | model stref `esp_workshop` (kamera K7, `zones.py`, `pokaz.py`) |
| `matplotlib` (opcjonalnie) | tylko `docs/make_figures.py`; system działa bez niego |

`./setup_venv.sh` tworzy `algorythmic/.venv` i instaluje zależności. Gdy systemowy Python nie ma `ensurepip`,
pip jest doinstalowywany przez `get-pip.py`. Na końcu skrypt sprawdza import pakietów.

## Katalogi robocze (poza gitem)

| katalog / plik | tworzony przez | zawartość |
|---|---|---|
| `output/nagranie_<data>.csv` | `scan.py --nagraj`, `realtime.py live --nagraj` | dane z odbiorników z flagami ([recorder.md](recorder.md)) |
| `state/baseline.json` | kalibracja w `scan.py` / `realtime.py live` | podstawa pustej sali (z poziomami pasm `Eh`, `El`) i `progi` z kalibracji z osobą (`wiele_osob`, `wzmozony_energia`, `wzmozony_szybkie`, `chod_szybkie`, `chod_p50`, `chod_p90`, `chod_s`) – do `--baseline` |
| `state/esp_stream.log` | `scan.py` | wyjście nadawcy `esp_workshop` |
| `state/strefy_model.joblib` | `zones.ensure_model` | model stref |
| `state/pokaz/*.json` | `pokaz.build` | pamięć podręczna przeliczonych pokazów |
| `state/docs_cache/` | `docs/make_figures.py` | pośrednie wyniki dokumentacji |
| `output/*_raport.txt` | `realtime.py report`, `scan.py` | raporty zmian flag |
| `zdarzenia/<nazwa>/` | `zones.py demo` / `build` | `strefy.json` (+ `kamera.webm`, `csi.csv`, `meta.json`) |

`.gitignore`: `.venv/`, `__pycache__/`, `state/`, `output/`, `zdarzenia/`.

## Zależność od `esp_workshop`

`algorythmic` korzysta z `esp_workshop` tylko na trzy sposoby i niczego w nim nie zmienia:

1. **strumień UDP** z `./esp.sh stream` (`STREAM_PROTOCOL.md`): jedna linia CSV na datagram, RX1 → 5001, RX2 → 5002;
2. **uruchomienie nadawcy** przez `scan.py` (`esp.sh stream` albo `tools/csi_record.py --stream`);
3. **import** `tools/live_map.py`, `csi_common`, `csi_features`, `csi_dataset`, `replay` i `train_zones.py` w `zones.py`
   oraz `pokaz.py` (mapa stref).

Nagrania w `esp_workshop/data/<sesja>/<etykieta>/*.csv` są czytane bezpośrednio (`rt_sources.ReplaySource`).
