# `rt_engine.py`: silnik flag w czasie rzeczywistym

Serce systemu. Przyjmuje pakiety CSI jeden po drugim (`ingest`) i co sekundę (`step`) zwraca flagi, cechy,
zdarzenia i anomalie. Ten sam obiekt obsługuje strumień na żywo, odtwarzanie pliku, raport, pokaz w panelu i wykresy dokumentacji.
Opis metody z wykresami jest w [../metoda.md](../metoda.md).

Zależności: `numpy`, `scipy.signal`, [`dsp`](dsp.md). Plik konfiguracyjny: [`debounce.json`](konfiguracja.md#debouncejson).

## Użycie

```python
import rt_engine as E
from rt_sources import ReplaySource

eng = E.Engine(calib_s=20)                    # pierwsze 20 s: kalibracja pustej sali
next_hop = None
for t, pkt, _ in ReplaySource(["nagranie.csv"], speed=0):
    next_hop = t + E.HOP_S if next_hop is None else next_hop
    while t >= next_hop:                      # decyzja co HOP_S = 1 s (czas strumienia, nie zegar)
        out = eng.step(next_hop)
        print(out["time"], out["mode"], {k for k, v in out["flags"].items() if v})
        next_hop += E.HOP_S
    eng.ingest(pkt)
```

`step` przyjmuje czas strumienia (kolumna `pc_time`). Dzięki temu odtwarzanie z prędkością `0` (bez czekania)
daje te same wyniki co odtwarzanie w czasie rzeczywistym.

## Klasa `Engine`

```python
Engine(sta_mac=None, hist_s=300.0, log=print, baseline_path=None, calib_s=0.0, baseline_out=None,
       walk_s=0.0, walk_auto_s=None)
```

| parametr | znaczenie |
|---|---|
| `sta_mac` | MAC nadajnika; domyślnie wykrywany (najczęstszy MAC na odbiorniku w roli AP) |
| `hist_s` | długość historii (domyślnie 5 min) |
| `log` | funkcja na komunikaty (`# łącza: …`, `# kalibracja zakończona…`) |
| `baseline_path` | wczytaj zapisaną kalibrację pustej sali zamiast kalibrować |
| `calib_s` | ile sekund od rozpoznania łączy sala jest pusta (kalibracja); 0 = bez kalibracji |
| `baseline_out` | gdzie zapisać wynik kalibracji |
| `walk_s` | kalibracja z osobą po kalibracji pustej sali: tyle sekund chodzi jedna osoba; 0 = bez niej |
| `walk_auto_s` | potwierdzenie automatyczne po tylu sekundach od pierwszej decyzji (nagrania, testy); `None` = czekaj na `walk_continue()` |

### Metody publiczne

| metoda | opis |
|---|---|
| `ingest(p)` | przyjmuje `rt_sources.Packet`. Do czasu rozpoznania łączy zbiera pakiety i statystyki MAC, potem kieruje pakiet do bufora łącza (ostatnie 15 s). |
| `step(now) -> dict` | decyzja dla chwili `now`, patrz [Wynik `step`](#wynik-step) |
| `reference(now)` | bieżąca podstawa (słownik z profilami łączy, szumem, energią pustej sali, trybem) |
| `save_baseline(path, ref, source)` | zapis kalibracji (do `--baseline`), z kluczem `progi` |
| `walk_continue()` / `walk_skip()` | osoba kalibrująca jest w sali / pomiń kalibrację z osobą (bezpieczne z innego wątku) |
| `set_thresholds(t_multi, info)` | ustawia próg „więcej niż 1 osoba” i proporcjonalnie próg energii wzmożonego ruchu |
| `links_primary()` | obiekt `Link` łącza głównego |

Atrybuty używane przez inne moduły: `links` (słownik `(rx, mac) -> Link`; `Link.name`, `Link.n_total`, `Link.last_t`),
`primary` (nazwa łącza głównego), `locked`, `calib_s`, `calib_done`, `history`, `walk_phase` (`None`, `czekam`, `osoba`,
`gotowe`), `walk_s`, `t_multi`, `t_wzm_e` (progi w użyciu), `thresholds` (progi z kalibracji z osobą albo `None`).

### Cykl życia

```mermaid
stateDiagram-v2
    [*] --> identyfikacja: start
    identyfikacja --> kalibracja: ≥100 pakietów AP (albo ≥400 dowolnych) → łącza ustalone
    kalibracja --> wykrywanie: minął calib_s / historia ≥ 6 s
    kalibracja --> czekam: walk_s > 0 i kalibracja udana
    czekam --> osoba: walk_continue() (panel / Enter)
    czekam --> wykrywanie: walk_skip()
    osoba --> wykrywanie: minęło walk_s → progi z chodu jednej osoby
    wykrywanie --> wykrywanie: co 1 s step()
    wykrywanie --> kalibracja: brak podstawy (np. brak ramek Dopplera)
```

1. **Rozpoznanie łączy** (`_try_lock`): łącze główne `STA→RXa` (odbiornik w roli AP), drugie `STA→RXb` i opcjonalnie
   `TX2→RXb` (beacony AP słyszane pasywnie, gdy jest ich ≥ 30). Potem wczytywana jest kalibracja z pliku
   (`_adopt_baseline`; tylko gdy układ łączy i MAC się zgadzają).
2. **Kalibracja** (`calib_s > 0`): przez `calib_s` sekund rekordy dostają stan `empty`. Na końcu `_finish_calibration`
   wyznacza podstawę („spójna większość”) i zapisuje ją do `baseline_out`.
3. **Kalibracja z osobą** (`walk_s > 0`): silnik stoi w trybie `kalibracja: czekam na osobę kalibrującą…` (bez flag
   i alarmów; rekordy dostają stan `kalibracja_osoba`, więc nie wchodzą do podstawy), aż ktoś wywoła `walk_continue()`.
   Potem przez `walk_s` s zbiera z sekund, w których osoba faktycznie idzie (`af ≥ 0,30`): `er6`, energię górnego pasma
   (`hi_ratio`, szybkie składowe) i zmianę profilu najmniej zaburzonego łącza (`dev_min_links`). Z co najmniej
   `WALK_MIN_S` = 8 takich sekund:
   - `t_multi = 1,1 × p90(er6)` (w zakresie 2,5–40);
   - `t_wzm_e = 1,5 × t_multi`, `t_wzm_h = 1,2 × mediana(hi_ratio)`;
   - `t_static = 2 × mediana(dev_min_links)` – tylko gdy `STATIC_MULTI = True` (domyślnie wyłączone, patrz Stałe).

   Progi trafiają do `baseline_out` (klucz `progi`) i wracają przy `--baseline`. Za mało chodu: zostają progi domyślne
   (5,2; 7,8; szybkie składowe 3× pustej sali).
4. **Wykrywanie**: co sekundę `_record` → `reference` → cechy → surowe wyniki → `Debounce` → flagi → `_entries` → `_anomalies`.

### Wynik `step`

```python
{
  "t": 1764604680.0, "time": "2026-12-01 16:38:00.0",
  "mode": "pusty pokój (kalibracja)",        # albo: identyfikacja łączy | kalibracja pustej sali, zostało N s | kalibracja |
                                             #       pusty pokój | tło startowe | … (z pamięci)
  "ref_s": 18,                               # z ilu sekund jest podstawa
  "flags": {"nikogo_nie_ma": False, "ktos_jest": True, "wiecej_niz_jedna_osoba": False, "ktos_idzie": True,
            "idzie_wiecej_niz_jedna": False, "wzmozony_ruch": False,
            "weszla_jedna_osoba": True, "weszlo_wiecej_niz_jedna": False},   # zdarzenia widoczne 5 s
  "raw": {"obecnosc": True, "ruch": True, "wiele_osob": False, "wzmozony": False},   # przed potwierdzaniem
  "features": {"dev_ratio": 42.1, "active_fraction": 0.68, "energy_ratio_4s": 9.3, "energy_ratio_6s": 7.9,
               "path_speed_p90": 1.21, "rel_to_typical_motion": 0,
               "hi_ratio": 1.4,          # energia pasma ≥ 13 Hz / pusta sala (szybkie składowe, mediana 4 s)
               "noise": 0.0,             # szum szerokopasmowy odjęty od energii ruchu (× pustej sali, patrz NOISE_ALPHA)
               "hi_floor": 1.0,          # poziom hi_ratio w sekundach bez ruchu z ostatnich 2 min
               "energy_ratio_4s_raw": 9.4,   # er4 bez odejmowania szumu – do obecności i „pewnie pusto”
               "wzm_votes": 0,
               "dev1s_STA→RX1": 40.3, "mi_STA→RX1": 2.1, "rssi_STA→RX1": -1.0, …},   # diagnostyka per łącze
  "events": [{"t": 1764604676.5, "event": "weszla_jedna_osoba", "energy_after": 4.1, "doors": [], "from_empty": True}],
  "anomalies": ["RSSI STA→RX1 zmienione o +4 dB względem podstawy (zasłonięcie / ktoś przy antenie)"],
  "anomaly_keys": ["rssi_podstawa"],
  "af_sec": 0.7,                             # udział aktywnych ramek w tej sekundzie
  "doors_new": [1764604677.3],               # nowe skoki kanału
  "mode_changed": True                       # tylko gdy tryb się zmienił
}
```

Zdarzenia (`event`): `weszla_jedna_osoba`, `weszlo_wiecej_niz_jedna` (z `update: True` przy korekcie), `wszyscy_wyszli`,
`ruch_po_bezruchu`. Klucze anomalii opisuje [metoda, punkt 9](../metoda.md#9-anomalie).

### Rekord historii (jedna sekunda)

| pole | zawartość |
|---|---|
| `t` | czas decyzji |
| `links[nazwa]` | `prof` (profil amplitudy, 51–52 liczby), `mi` (zmienność względna), `n` (pakietów/s), `rssi` |
| `E`, `f85`, `ft` | energia (pasmo ≥ 1 Hz), f85 i czas ramek Dopplera z `[t−2, t−1]` (~10 ramek) |
| `Eh` | energia ramek w górnym paśmie (≥ `BAND_HI` = 13 Hz) |
| `El` | energia ramek w paśmie chodu (`BAND_LO` = 1–6,5 Hz) |
| `z` | szum szerokopasmowy odjęty w tej sekundzie (`n`, × pustej sali) |
| `d`, `dt` | wskaźnik skokowej zmiany profilu co 0,1 s |
| `foreign` | udział pakietów od obcych nadawców w ostatnich 5 s |
| `state` | `moving`, `present`, `empty` (pewnie pusto), `uncertain` albo `None` (kalibracja/brak danych) |
| `er`, `af` | `energy_ratio_4s` i udział aktywnych ramek w sekundzie |

## Funkcje i klasy pomocnicze

| nazwa | opis |
|---|---|
| `detect_entry(timeline, t_bins, d_t, d_E, e_med, door_events)` | wejścia na osi 0,5 s: ≥ `ENTRY_QUIET_S` ciszy, potem ≥ `ENTRY_ACTIVE_S` ruchu; `multi`, gdy energia po wejściu ≥ `T_MULTI_ENERGY` albo ≥ 2 skoki kanału |
| `Debounce(n_on, n_off)` | `update(raw) -> stan`: przełącza po `n_on` / `n_off` kolejnych zgodnych wynikach; `reset(state)` |
| `Link(name, rx, mac)` | bufor pakietów łącza (czas, CSI zespolone, RSSI); `window(t0, t1)` zwraca wycinek |
| `FLAG_NAMES` | lista nazw flag |

## Stałe

| stała | wartość | znaczenie |
|---|---|---|
| `T_PRESENCE_DEV` | 6,0 | zmiana profilu / szum podstawy → ktoś jest |
| `T_PRESENCE_ENERGY` | 1,6 | mediana energii 4 s / podstawa → ktoś jest |
| `T_PRESENCE_ACTIVE` | 0,15 | udział aktywnych ramek → ktoś jest; też próg „ciszy” przy wejściach |
| `T_ACTIVE_E` | 4,0 | ramka aktywna, gdy energia > 4× podstawy |
| `T_MOVING_ACTIVE` | 0,30 | udział aktywnych ramek → ktoś idzie |
| `T_MULTI_ENERGY` | 5,2 | mediana energii 6 s / podstawa → więcej niż jedna osoba |
| `BAND_HI`, `BAND_LO` | 13 Hz; 1–6,5 Hz | górne pasmo Dopplera (> 1,6 m/s zmiany ścieżki: szybkie ruchy i szum szerokopasmowy) i pasmo chodu |
| `NOISE_ALPHA` | 0,2 | szum szerokopasmowy `n = max(0, (hi−1) − 0,2·(lo−1)) / 0,8` (× pustej sali) jest odejmowany od energii ruchu i ramek aktywnych (ruch, liczba osób, wzmożenie; obecność i „pewnie pusto” liczone bez korekty): szum podnosi całe widmo równo, chód głównie 1–6 Hz |
| `WZM_E_K`, `T_WZM_REL` | 1,5; 2,0 | głosy wzmożenia: energia ≥ 1,5 × `t_multi`; energia ≥ 2× typowego ruchu z 5 min (po 1 głosie) |
| `WZM_HI_K`, `T_WZM_HI`, `WZM_HI_VOTES` | 1,2; 3,0; 2 | głos „szybkie składowe”: `hi_ratio` ponad poziom bez ruchu ≥ 1,2 × chód z kalibracji (bez kalibracji ≥ 3×); waży 2 głosy |
| `WZM_VOTES` | 2 | wzmożony ruch = ktoś idzie i suma głosów ≥ 2 |
| `HI_FLOOR_S` | 120 s | z ilu sekund bez ruchu liczony jest poziom `hi_floor` (stały szum nie jest wzmożeniem) |
| `T_NOISE_Z` | 2,0 | anomalia `szum_szerokopasmowy`: `hi_ratio` ≥ 3, gdy nikt się nie rusza |
| `STATIC_MULTI`, `T_STATIC_K` | `False`; 2,0 | „więcej niż 1 osoba” bez ruchu (`dev_min_links` ≥ 2 × mediana z chodu) – wyłączone: na próbach 9 i 5 m jedna stojąca osoba dawała to samo co dwie |
| `WALK_Q`, `WALK_K`, `WALK_MIN_S` | 90, 1,1, 8 | kalibracja z osobą: `t_multi = 1,1 × p90` energii z ≥ 8 s chodu |
| `T_DOOR` | 10,0 | skok kanału > 10× p99 podstawy |
| `HIST_S`, `HOP_S`, `BUF_S` | 300, 1, 15 s | historia, krok decyzji, bufor surowych pakietów |
| `DOP_WIN_S`, `DOP_LAG_S`, `FS_D` | 8 s, 1 s, 40 Hz | okno Dopplera, opóźnienie ramek, częstotliwość resamplingu |
| `WIN_MOVE_S`, `WIN_MULTI_S` | 4 s, 6 s | okna cech ruchu i liczby osób |
| `MIN_EMPTY_S`, `CALIB_MIN_S`, `EXCL_S` | 8, 6, 2 s | minimum „pusto” w historii, minimum historii, wykluczenie ostatnich sekund z podstawy |
| `ENTRY_QUIET_S`, `ENTRY_ACTIVE_S`, `BIN_S` | 1,5 s, 3 s, 0,5 s | reguła wejścia |
| `EVENT_HOLD_S` | 5 s | jak długo flaga wejścia jest widoczna |
| `REANCHOR_S` | 180 s | obecność bez ruchu, po której podstawa jest przestawiana |
| `LAMBDA` | 0,121 m | długość fali (kanał 13; dla kanału 8 różnica ~1%) |
| `VALID_IDX` | – | ważne podnośne zależnie od kanału pomocniczego |
| `DEBOUNCE` | z `debounce.json` | potwierdzanie (zapas w kodzie, gdy pliku brak) |

## Pliki

Historia 5 min jest tylko w pamięci (nie jest zapisywana). Plik kalibracji (`state/baseline.json`) ma postać `{"primary", "links", "source", "ref": {mode, n, links: {nazwa: {prof, dev_noise, mi, rssi, rate}}, E, d_noise, t}}`.
