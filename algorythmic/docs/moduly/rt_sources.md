# `rt_sources.py`: źródła pakietów

Dostarcza pakiety CSI silnikowi w jednym formacie, niezależnie od tego, czy pochodzą ze strumienia na żywo, czy z pliku.
Oba źródła są iteratorami krotek `(t, Packet | None, etykieta)`.

## `Packet`

```python
Packet = namedtuple("Packet", "t rx role mac rssi nf sec raw")
```

| pole | znaczenie |
|---|---|
| `t` | czas pakietu [s, epoch] z kolumny `pc_time` (zegar komputera z odbiornikami) |
| `rx` | odbiornik (`RX1`, `RX2`, w starych nagraniach `rx1`/`rx2` z nazwy pliku) |
| `role` | rola nadawcy w linii CSI_DATA (`AP`, `STA`, …) |
| `mac` | MAC nadawcy (wielkie litery) |
| `rssi`, `nf` | siła sygnału i poziom szumu [dBm] |
| `sec` | kanał pomocniczy (wybiera ważne podnośne, `rt_engine.VALID_IDX`) |
| `raw` | 128 liczb `int16`: pary (urojona, rzeczywista) dla 64 podnośnych |

`parse_fields(f, t, rx)` zamienia pola linii `CSI_DATA,…,[tablica]` na `Packet` albo zwraca `None`, gdy linia jest
niepełna lub uszkodzona.

## `UdpSource`: dane na żywo

```python
UdpSource(ports={"RX1": 5001, "RX2": 5002}, host="127.0.0.1")
```

- Odbiera strumień z `esp_workshop` (`./esp.sh stream`, protokół `esp_workshop/STREAM_PROTOCOL.md`). Jeden datagram UDP
  zawiera jedną linię CSV z 32 kolumnami, tak jak w plikach nagrań, bez nagłówka. Pakiet jest przyjmowany, gdy
  `len == 32` i kolumna 6 to `CSI_DATA`.
- Gniazda są nieblokujące, z buforem 4 MB; `select` z limitem 0,1 s. Gdy nic nie przychodzi, iterator zwraca
  `(time.time(), None, "live")`. To „tyknięcie zegara” pozwala silnikowi zgłosić brak pakietów.
- Liczniki dla podglądu: `count` (poprawne pakiety per odbiornik), `bad` (odrzucone linie), `last` (zegar ostatniego
  pakietu per odbiornik).
- `host="0.0.0.0"` pozwala odbierać strumień z innego komputera.

`parse_ports(spec, base=5001)`: `"RX1=6001,RX2=6002"` albo kolejne porty od `base`, tak jak `--stream-port` w esp_workshop.

## `ReplaySource`: nagrania

```python
ReplaySource(paths, speed=1.0, order="time", keep_gaps=False, gap_s=0.05)
```

- `paths`: pliki CSV albo katalogi (rekurencyjnie, bez `labels.csv`). Obsługuje formaty `esp.sh record`
  (stary z kolumną `rx`, nowy z `link`) i `esp.sh capture`.
- Pliki nakładające się w czasie i z tą samą etykietą (np. `…_rx1.csv` i `…_rx2.csv` jednego nagrania) są łączone
  w jedno nagranie (`load_recordings`). Etykieta to nazwa folderu.
- Nagrania są ułożone chronologicznie (`order="time"`) i domyślnie **sklejone bez przerw** (`gap_s` = 0,05 s między nimi).
  Dzięki temu krótkie nagrania tworzą jeden ciągły strumień. `keep_gaps=True` zachowuje oryginalne czasy (tak działa
  `realtime.py report`).
- `speed`: 1 = tempo rzeczywiste (`time.sleep`), 2 = dwa razy szybciej, 0 = bez czekania.
- `timeline`: lista `(t_start, t_end, nazwa)` po przesunięciu; `describe()` zwraca opis tekstowy.

```python
src = ReplaySource(["../esp_workshop/data/dlugie2"], speed=0)
print(src.describe())          # "1 nagrań, 300 s danych (sklejone bez przerw)"
for t, pkt, name in src:
    ...
```
