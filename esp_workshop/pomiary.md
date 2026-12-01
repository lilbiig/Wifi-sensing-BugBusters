# Pomiary: 1 nadajnik + 2 odbiorniki

Instrukcja testu lokalizacji z 3 płytkami ESP32 w układzie `1tx_2rx`:

| Płytka | Firmware | Rola | Zasilanie |
|---|---|---|---|
| TX1 | `active_sta` | nadajnik, wysyła pakiety | powerbank |
| RX1 | `active_ap` | odbiornik i punkt dostępowy, z którym łączy się TX1 | USB do laptopa |
| RX2 | `passive` | odbiornik, podsłuchuje pakiety TX1 | USB do laptopa |

Wszystkie komendy uruchamiasz z katalogu `esp_workshop/`.

## Jak ustawić płytki

```
        ściana                                   ściana
   ┌─────────────────────────────────────────────┐
   │                                     RX2 ■───┼── kabel USB ─┐
   │                                (passive)    │              │
   │   ▲ TX1 (nadajnik, powerbank)               │          [LAPTOP]
   │                                             │              │
   │                                     RX1 ■───┼── kabel USB ─┘
   │                                   (ap)      │
   └─────────────────────────────────────────────┘
      ←──────── 4–6 m, tu chodzą ludzie ────────→
```

- **Nadajnik** stoi po jednej stronie pokoju, na środku ściany. Jest na powerbanku, nie potrzebuje kabla do laptopa.
- **Oba odbiorniki** stoją po przeciwnej stronie, w dwóch rogach, ok. 3–4 m od siebie. Oba mają kabel do laptopa, który stoi między nimi, za linią płytek.
- Wszystkie płytki na wysokości ok. 1 m (krzesło, statyw, karton), przyklejone taśmą.
- Kable micro-USB mają zwykle 1–2 m, więc pewnie przyda się przedłużacz USB albo hub na kablu.
- Prowadzący przy laptopie siedzi poza obszarem między nadajnikiem a odbiornikami.

> **Ważne:** RX1 to punkt dostępowy (AP), z którym łączy się nadajnik. **Jeśli RX1 jest wyłączony, nie ma danych z żadnego łącza**, także z RX2.

## Krok 0: konfiguracja (raz)

```bash
cd esp_workshop
./esp.sh scan                 # wybierz najmniej zajęty kanał
```

- W `csi.conf` ustaw `WIFI_CHANNEL` i `WIFI_SSID`.
- `PACKET_RATE=50` zostaw.

```bash
./esp.sh layout use 1tx_2rx   # przełącza układ na 1 nadajnik + 2 odbiorniki
```

- Zmierz pokój i w `layout.json` wpisz `width_m`, `height_m` oraz pozycje `x`, `y` płytek w metrach, zgodnie z tym, jak je naprawdę postawisz.

```bash
./esp.sh layout               # sprawdź rysunek layout.png
```

## Krok 1: wgranie płytek, każdą osobno

> `csi.conf` musi mieć `TX_LEGACY_RATE=1` (tak jest domyślnie). Bez tego RX2 (`passive`) prawie nie dostaje danych od nadajnika.

Do laptopa podłączaj **jedną płytkę naraz**. Po każdym wgraniu skrypt odczytuje MAC płytki i zapisuje go w `layout.json`. Dzięki temu później sam rozpozna, który port to RX1, a który RX2.

```bash
./esp.sh flash sta        # nadajnik  → zapisze się jako TX1 (jedyny nadajnik w układzie)
./esp.sh flash ap         # odbiornik → zapytany o węzeł, wybierz RX1
./esp.sh flash passive    # odbiornik → zapytany o węzeł, wybierz RX2
./esp.sh layout           # wszystkie 3 węzły powinny mieć MAC
```

Kolejność wgrywania nie ma znaczenia. Każdą płytkę od razu podpisz markerem (TX1, RX1, RX2).

## Krok 2: ustawienie i test łączy

1. Postaw nadajnik na miejscu i podłącz go do powerbanka.
2. Podłącz RX1 i RX2 do laptopa. `./esp.sh ports` powinien pokazać 2 porty.
3. Uruchom szybki test, na razie bez modelu:

   ```bash
   ./esp.sh live -- --calib-time 15
   ```

   - Skrypt sam rozpozna porty po MAC. Płytki się zrestartują, potem jest 8 s czekania.
   - Następnie trwa **15 s kalibracji**: wszyscy wychodzą z obszaru między płytkami.

4. Sprawdź:
   - Oba łącza mają co najmniej 15 pkt/s (liczby widać na słupkach po prawej). Jeśli nie, zmień kanał albo przybliż płytki.
   - Gdy ktoś przejdzie przez linię TX1–RX1, rośnie słupek `TX1>RX1`. Gdy przez TX1–RX2, rośnie `TX1>RX2`.
   - Jeśli reaguje nie to łącze, co trzeba, RX1 i RX2 są zamienione. Popraw przez `./esp.sh assign RX1 <MAC>`.

## Krok 3: nagrania treningowe

```bash
./esp.sh record -- --session sala1 --person ania --duration 20 --reps 5
```

- Na starcie skrypt pokazuje, ile pakietów na sekundę przychodzi z każdego łącza. Oba łącza powinny być widoczne.
- **Enter** zaczyna kolejne nagranie, a komputer mówi „strefa A 1, start za 3”.
- Osoba przez 20 s zostaje w strefie i zachowuje się naturalnie: chodzi powoli, stoi, obraca się, siada.
- Przy „pusty” wszyscy wychodzą z obszaru między płytkami.
- `u` usuwa nieudane nagranie, `q` kończy.
- Potem nagraj kolejną osobę do tej samej sesji: `--person bartek`.

Ile nagrywać:

| | minimum | dobrze |
|---|---|---|
| nagranie | 15 s | 20–30 s |
| powtórzeń każdej strefy | 3 | 5 |
| osób | 2 | 3–4 |

## Krok 4: analiza i trening

```bash
./esp.sh analyze data/sala1
open data/sala1/plots/zones_per_link.png     # najważniejszy wykres (Linux: xdg-open)
./esp.sh train data/sala1
```

- Na wykresie każde łącze powinno najmocniej reagować na strefy przy swojej linii. Jeśli wszystkie strefy wyglądają tak samo, przestaw płytki, zanim nagrasz więcej.
- `train` pokaże trafność na niewidzianych powtórzeniach i macierz pomyłek. Wersja trudniejsza i uczciwsza: `./esp.sh train data/sala1 -- --by person` (test na osobie, której model nie widział).

## Krok 5: demo

```bash
./esp.sh live -- --model data/sala1/model.joblib
```

Model zawiera bazę pustego pokoju, więc kalibracja na starcie nie jest potrzebna. **Nie przesuwaj płytek** między nagraniami a demem. Jeśli się przesunęły, nagraj sesję od nowa.

## Jeśli coś nie działa

| Objaw | Co zrobić |
|---|---|
| Nie przychodzą dane z żadnego łącza | RX1 (AP) musi działać. Nadajnik musi mieć zasilanie i ten sam SSID, hasło i kanał (wgraj ponownie wszystkie 3 płytki po zmianie `csi.conf`) |
| Brak danych tylko z `TX1>RX2` (np. „TX1>RX2: 10 pkt” przy kalibracji) | Nadajnik musi mieć firmware z `TX_LEGACY_RATE=1` (domyślnie w `csi.conf`). Passive nie dostaje CSI z ramek 802.11n, więc nadajnik wysyła 802.11g. Wgraj go ponownie: `./esp.sh flash sta -y`. Sprawdź też, czy RX2 ma firmware `passive` na tym samym kanale |
| „Brak portu dla odbiornika” | Podłącz obie płytki albo podaj porty ręcznie: `-- --rx RX1=/dev/cu.usbserial-XXX --rx RX2=/dev/cu.usbserial-YYY` |
| Nie chcesz restartu płytek przy starcie | Dodaj `--no-identify` i podaj porty przez `--rx` |
| Mało pakietów na sekundę na `TX1>RX2` | Sprawdź w `csi.conf`: `TX_LEGACY_MBPS=6` (najodporniejsza prędkość) i `PASSIVE_FILTER_MAC=auto` (RX2 przepuszcza tylko nadajnik). Po zmianie wgraj **nadajnik i RX2**. Obróć RX2 antenką (koniec płytki naprzeciw USB) w stronę nadajnika i odsuń go od laptopa i metalu. Cel: RSSI przy RX2 −70 dBm lub lepiej |
| Mało pakietów na obu łączach | Zmień kanał (`./esp.sh scan`) albo przybliż płytki |

Więcej szczegółów: [README.md](README.md), sekcja 5.
