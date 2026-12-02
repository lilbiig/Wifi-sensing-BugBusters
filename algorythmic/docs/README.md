# Dokumentacja `algorythmic`: wykrywanie ludzi w sali z CSI WiFi (ESP32)

`algorythmic` to część projektu BugBusters, która z danych CSI (Channel State Information) zbieranych przez płytki ESP32
z `esp_workshop` wyznacza w czasie rzeczywistym, co dzieje się w sali:

- czy ktoś jest,
- czy jest więcej niż jedna osoba,
- czy ktoś chodzi,
- czy ruch jest wzmożony (bieg, szarpanina),
- kiedy ktoś wszedł do pustej sali,
- jakie są anomalie sygnału.

Na tej podstawie panel alarmowy w przeglądarce prowadzi scenariusze bezpieczeństwa: wejście na jedną kartę, zadymienie,
strefę zamkniętą, wzmożony ruch i anomalie. Mapa stref z `esp_workshop` dodatkowo pokazuje, w której części sali jest człowiek.

Silnik flag nie używa uczenia maszynowego. To przetwarzanie sygnału ze stałymi progami, liczonymi względem
**kalibracji pustej sali**. Każdy próg da się więc wytłumaczyć i sprawdzić na wykresie. Jedynym modelem uczonym
jest klasyfikator stref z `esp_workshop` (las losowy), z którego korzystamy bez zmian.

## Spis treści

| dokument | zawartość |
|---|---|
| [metoda.md](metoda.md) | jak z surowego CSI powstają cechy i flagi: normalizacja, Doppler, profil statyczny, progi, potwierdzanie, wejścia, anomalie, podstawa; wykresy z prawdziwych nagrań |
| [walidacja.md](walidacja.md) | dowody, że flagi odpowiadają rzeczywistości: rozkłady cech, porównanie z osią czasu operatora, trafność, obecność statyczna w różnych miejscach, mapa stref; ograniczenia |
| [moduly/rt_engine.md](moduly/rt_engine.md) | silnik flag (`rt_engine.py`) |
| [moduly/dsp.md](moduly/dsp.md) | przetwarzanie sygnału (`dsp.py`) |
| [moduly/rt_sources.md](moduly/rt_sources.md) | źródła pakietów: strumień UDP i pliki CSV (`rt_sources.py`) |
| [moduly/realtime.md](moduly/realtime.md) | CLI: na żywo, odtwarzanie, raport (`realtime.py`) |
| [moduly/scan.md](moduly/scan.md) | skanowanie na żywo z podglądem w terminalu (`scan.py`) |
| [moduly/recorder.md](moduly/recorder.md) | nagrywanie danych z odbiorników z flagami do CSV (`recorder.py`, `--nagraj`) |
| [moduly/panel.md](moduly/panel.md) | panel alarmowy: serwer, scenariusze, API, strona (`panel.py`, `web/panel.html`) |
| [moduly/pokaz.md](moduly/pokaz.md) | pokazy z nagrań: flagi i mapa stref na jednej osi czasu (`pokaz.py`) |
| [moduly/zones.md](moduly/zones.md) | mapa stref z `esp_workshop` (`zones.py`) |
| [moduly/konfiguracja.md](moduly/konfiguracja.md) | `debounce.json`, `requirements.txt`, `setup_venv.sh`, katalogi `state/`, `output/`, `zdarzenia/` |

Instrukcja obsługi (polecenia, opcje, przebieg prezentacji) jest w [../README.md](../README.md).

## Sprzęt i dane

```
            TX (ESP32, stacja)  ── pakiety ~50/s ──►  RX1 (ESP32, punkt dostępowy)
                     ╲                                    │ USB
                      ╲──── te same pakiety ───►  RX2 (ESP32, pasywny nasłuch)
                                                          │ USB
                                      komputer: esp_workshop (csi_record.py --stream)
                                                          │ UDP 127.0.0.1:5001 / :5002
                                                    algorythmic
```

- Każdy odebrany pakiet daje CSI z 64 podnośnych (LLTF). W zależności od kanału pomocniczego używanych jest 51–52
  podnośnych (`VALID_IDX`). Każda wartość to liczba zespolona: amplituda i faza. Wykorzystujemy amplitudę.
- **Łącze** to para nadajnik–odbiornik. Silnik rozpoznaje je po roli, a nie po nazwie portu:
  - **STA→RX1**: łącze główne, najczęstszy MAC widziany na odbiorniku w roli AP;
  - **STA→RX2**: to samo nadawanie słyszane przez drugi odbiornik;
  - **TX2→RX2**: ramki beacon punktu dostępowego słyszane przez odbiornik pasywny.
- Człowiek w sali zmienia drogi propagacji fali (odbicia, przesłonięcia). Nieruchoma osoba trwale zmienia
  **kształt** widma po podnośnych. Poruszająca się osoba wprowadza **szybkie zmiany** w czasie (przesunięcie Dopplera).
  Na tych dwóch zjawiskach opiera się cała detekcja.

Nagrania używane w dokumentacji (`esp_workshop/data/`):

| nagranie | co zawiera | do czego służy |
|---|---|---|
| `dlugie2` | 5 min: pusta sala, wejście 3 osób, siedzenie, leżenie, bieg, wyjścia (oś czasu operatora) | główna walidacja, wykresy metody |
| `20261201_1605` | 10 min: ktoś w sali od początku, wyjście, wejścia 1–3 osób, wzmożony ruch (oś czasu operatora) | walidacja bez pustej sali na starcie |
| `sala1`, `lezaki3`–`lezaki5` | 20-sekundowe nagrania: pusta sala i osoba nieruchomo w jednym z 6 sektorów | obecność statyczna, mapa stref |
| `lezaki2`–`lezaki4` | jak wyżej | trening modelu stref |
| `pokaz` (+ `IMG_3163_h264.mp4`) | nagranie z wideo do prezentacji | kamera K7 w panelu |

## Architektura

```mermaid
flowchart LR
    subgraph esp_workshop
        R1[RX1 USB] --> CR[csi_record.py --stream]
        R2[RX2 USB] --> CR
        LM[live_map.Live<br/>RTI + model stref]
    end
    CR -- "UDP :5001/:5002<br/>1 datagram = 1 linia CSV" --> US[rt_sources.UdpSource]
    CSV[(pliki CSV<br/>esp_workshop/data)] --> RS[rt_sources.ReplaySource]
    US --> ENG
    RS --> ENG
    subgraph algorythmic
        ENG[rt_engine.Engine<br/>co 1 s: cechy, podstawa,<br/>flagi, zdarzenia, anomalie] --> RT[realtime.py<br/>linie / raport]
        ENG --> SC[scan.py<br/>podgląd w terminalu]
        ENG --> PN[panel.py<br/>scenariusze alarmowe, HTTP]
        DSP[dsp.py] -.-> ENG
        PK[pokaz.py<br/>nagranie → flagi + mapa] --> PN
        ZN[zones.py] --> PK
    end
    LM -.import.-> ZN
    PN -- "JSON /api/stan" --> WEB[web/panel.html<br/>kamery, plan, flagi, mapa stref]
```

### Przepływ jednej sekundy

1. **Pakiety.** `UdpSource` (na żywo) albo `ReplaySource` (z pliku) dostarcza pakiety `Packet(t, rx, role, mac, rssi, …, raw)`.
2. **Rozpoznanie łączy.** `Engine.ingest()` przez pierwsze ~100 pakietów AP tylko zbiera statystyki MAC
   i ustala łącza (`_try_lock`). Potem każdy pakiet trafia do bufora swojego łącza (15 s).
3. **Decyzja co 1 s.** `Engine.step(now)`:
   - liczy rekord sekundy: profil amplitudy każdego łącza, ramki Dopplera łącza głównego, zmiany skokowe i RSSI;
   - wyznacza **podstawę**: kalibracja pustej sali, „pusty pokój” z historii, „tło startowe” albo ostatnia znana podstawa;
   - porównuje cechy z progami, przepuszcza surowe wyniki przez **potwierdzanie** (N kolejnych sekund);
   - wykrywa zdarzenia (wejście do pustej sali, wszyscy wyszli, ruch po bezruchu) i anomalie.
4. **Wynik** to słownik `out` (flagi, cechy, zdarzenia, anomalie, tryb podstawy). Trafia do:
   - drukarki linii i raportu (`realtime.py`),
   - podglądu w terminalu (`scan.py`),
   - logiki alarmów panelu (`panel.py`), z której strona co 0,5 s pobiera stan przez `/api/stan`.
5. **Historia** ostatnich 5 minut jest tylko w pamięci. Z `--nagraj` każdy pakiet z odbiorników trafia do CSV razem
   z bieżącą decyzją silnika ([recorder.md](moduly/recorder.md)).

## Co wykrywamy i na jakiej podstawie (skrót)

| flaga | cecha | próg | dlaczego to działa |
|---|---|---|---|
| ktoś jest | zmiana kształtu profilu względem pustej sali (w jednostkach szumu pustej sali) **albo** ruch | 6× szumu | osoba przesłania i odbija ścieżki, więc profil po podnośnych trwale zmienia kształt ([wykres 3](img/03_profil_statyczny.png)) |
| ktoś idzie | udział ramek Dopplera z energią > 4× pustej sali w ostatnich 4 s | ≥ 30% | w pustej sali i przy siedzeniu ramek aktywnych prawie nie ma, przy chodzeniu są stale ([wykres 5](img/05_rozklady_cech.png)) |
| więcej niż jedna osoba | mediana energii ruchu z 6 s względem pustej sali (tylko w ruchu) | 5,2× albo z kalibracji z osobą | kilka osób sumuje energię; stojących osób nie liczymy – przy krótkich łączach jedna stojąca osoba zaburza kanał tak samo jak dwie |
| wzmożony ruch | szybkie składowe (energia Dopplera ≥ 13 Hz ponad poziom bez ruchu) albo naraz: energia ≥ 1,5 × próg „więcej niż 1” i ≥ 2× typowego ruchu z 5 min | 1,2 × chód 1 osoby z kalibracji (bez: 3×) | szybkie ruchy rąk i ciała dają wysokie częstotliwości Dopplera; na próbach 9 i 5 m ta cecha jako jedyna oddzielała wzmożony ruch od chodu (AUC 1,00) |
| weszła 1 / weszło > 1 osoba | do **pustej** sali: ≥ 1,5 s ciszy, potem ≥ 3 s ruchu | – | wejście to przejście z ciszy w ruch |
| anomalie | pakiety, RSSI, obcy nadawcy, skok kanału bez ruchu, ruch tylko na drugim łączu, trwała zmiana otoczenia | – | objawy awarii, zakłóceń albo zmiany otoczenia |

Wyniki na nagraniach z osią czasu operatora (trafność zbalansowana, szczegóły w [walidacja.md](walidacja.md)):

![Trafność](img/09_trafnosc.png)

## Odtworzenie wykresów

```bash
cd algorythmic
.venv/bin/python docs/make_figures.py      # ~1–2 min; wymaga matplotlib (pip install matplotlib)
```

Skrypt uruchamia ten sam silnik (`rt_engine.Engine`) na nagraniach z `esp_workshop/data` tak, jakby to był strumień,
a następnie zapisuje `docs/img/*.png` i liczby do `docs/dane/wyniki.json`. Oś czasu operatora jest
w `docs/dane/osie_czasu.json`. Pośrednie wyniki są w `state/docs_cache/` (`--bez-cache` liczy od nowa).
