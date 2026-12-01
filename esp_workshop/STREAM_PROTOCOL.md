# Strumień CSI na żywo: protokół komunikacji między procesami

Ten dokument opisuje, jak program wykrywający (detektor) odbiera na bieżąco dane CSI z płytek ESP32. Jest napisany tak, żeby człowiek albo agent AI mógł na jego podstawie napisać odbiorcę bez czytania reszty kodu.

## 1. W skrócie

- **Nadawca:** `./esp.sh stream`, czyli `tools/csi_record.py --stream`. Czyta płytki-odbiorniki po USB i każdy pakiet CSI od razu wysyła dalej.
- **Transport:** **UDP**, domyślnie na `127.0.0.1`. **Jeden datagram = jedna linia CSV = jeden pakiet CSI.**
- **Dwa wyjścia, po jednym na odbiornik:** RX1 → port **5001**, RX2 → port **5002**. Kolejne odbiorniki dostają kolejne porty.
- **Format:** linia CSV z **tymi samymi 32 kolumnami** co pliki nagrań z `./esp.sh record` (sekcja 4). **Bez nagłówka.**
- **Bez potwierdzeń i bez połączenia.** Nadawca nie wie, czy ktoś słucha, i nigdy na nikogo nie czeka.

```
 ESP32 RX1 ──USB──┐                              ┌──► UDP 127.0.0.1:5001 ──► detektor (bind 5001)
                  ├─► ./esp.sh stream (Python) ──┤
 ESP32 RX2 ──USB──┘                              └──► UDP 127.0.0.1:5002 ──► detektor (bind 5002)
        ▲
 ESP32 TX1 (nadajnik, zasilany z powerbanka, ~50 pakietów/s)
```

## 2. Uruchamianie

Kolejność startu nie ma znaczenia. Detektor można włączać, wyłączać i restartować w dowolnej chwili, nie ruszając nadawcy.

```bash
./esp.sh stream                                   # nadawca; Ctrl+C kończy
./esp.sh stream -- --stream-port 6000             # RX1 -> 6000, RX2 -> 6001
./esp.sh stream -- --stream-ports RX1=7001,RX2=7002
./esp.sh stream -- --stream-host 192.168.1.20     # detektor na innym komputerze w sieci
```

Po wypisaniu portów nadawca odlicza `--countdown` sekund (domyślnie 10, `-- --countdown 0` = od razu) i dopiero potem zaczyna wysyłać. Pakiety z czasu odliczania są odrzucane.

Nadawca po starcie wypisuje, który odbiornik idzie na który port, oraz listę kolumn. W trakcie pokazuje pasek `● LIVE` z liczbą pakietów na sekundę dla każdego portu.

**Zapis równoległy:** nadawca domyślnie zapisuje też wszystko, co wysyła, do `data/stream_<data_godzina>/live/live_stream_01.csv` (te same linie plus nagłówek; `--session NAZWA` = inny folder, `--no-save` = bez zapisu). Nie wpływa to na strumień UDP. Dzięki temu detektor można później testować offline na dokładnie tych danych, które widział na żywo: wystarczy odtworzyć plik linia po linii.

## 3. Transport: zasady dla odbiorcy

| Zasada | Szczegóły |
|---|---|
| Odbiorca **nasłuchuje** (`bind`), nadawca wysyła (`sendto`) | Odbiorca nie łączy się z nadawcą i niczego mu nie wysyła. |
| Adres nasłuchu | `127.0.0.1` dla tego samego komputera. `0.0.0.0`, gdy nadawca działa na innym komputerze (`--stream-host <IP detektora>`). |
| Jeden proces na port | Port UDP przyjmuje jeden proces. Żeby dwa programy czytały ten sam odbiornik, uruchom nadawcę na innych portach albo przekaż dane dalej we własnym kodzie. |
| Jeden datagram = jedna kompletna linia | Linie nigdy nie są dzielone ani sklejane. Rozmiar to zwykle 500–900 bajtów, zawsze mniej niż 2 KB. Wystarczy `recv(65535)`. |
| Kodowanie | ASCII. Bez nagłówka CSV, bez znaku nowej linii na końcu (nie zakładaj tego, użyj `rstrip()`). |
| Brak gwarancji dostarczenia | UDP może zgubić datagram, gdy odbiorca nie nadąża i przepełni się jego bufor. Na `127.0.0.1` przy normalnym odbiorze nic nie ginie (w teście: 241 z 241 na każdym porcie). Ustaw duży bufor odbioru (`SO_RCVBUF`, np. 4 MB) i nie rób ciężkich obliczeń w pętli odbioru. |
| Kolejność | Na localhost datagramy przychodzą w kolejności wysłania. Do łączenia danych używaj jednak kolumny `pc_time`, a nie kolejności przyjścia. |
| Brak danych | Cisza na porcie oznacza: nadawca nie działa, płytka odłączona albo nadajnik bez zasilania. Detektor powinien to zgłosić, np. „brak danych z RX2 od 2 s”, zamiast czekać w nieskończoność. |

## 4. Format linii (32 kolumny, przecinki)

Przykład (CSI skrócone):

```
1796145774.927309,live,-,0,RX1,TX1>RX1,CSI_DATA,AP,20:50:0D:8C:24:B8,-48,11,1,7,0,0,0,0,0,0,0,-95,0,6,0,774922022,0,0,0,0,0.0,128,[0 0 16 21 7 9 ... 12 4 ]
```

Kolumny w tej kolejności. Nagłówek identyczny jak w plikach nagrań:

```
pc_time,label,person,rep,rx,link,type,role,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,secondary_channel,local_timestamp,ant,sig_len,rx_state,real_time_set,real_timestamp,len,CSI_DATA
```

| # | Kolumna | Typ | Znaczenie | Dla detektora |
|---|---|---|---|---|
| 0 | `pc_time` | float | Czas odebrania pakietu na komputerze, sekundy od 1970 (`time.time()`, 6 miejsc po przecinku). **Wspólny zegar dla RX1 i RX2.** | **tak**, oś czasu |
| 1 | `label` | str | W strumieniu zawsze `live` (zmiana: `--stream-label`). W plikach treningowych to etykieta, np. `a1`, `pusty`. | nie |
| 2 | `person` | str | W strumieniu `-`. | nie |
| 3 | `rep` | int | W strumieniu `0`. | nie |
| 4 | `rx` | str | Który odbiornik złapał pakiet: `RX1`, `RX2`. Id węzła z `layout.json`. Port i tak to mówi, ale kolumna jest zawsze. | tak |
| 5 | `link` | str | Łącze `<nadajnik>><odbiornik>`, np. `TX1>RX1`. Nadajnik rozpoznany po MAC z `layout.json`. **Nieznany MAC daje `AA:BB:CC:DD:EE:FF>RX1`**, czyli obce urządzenie albo nieprzypisany nadajnik. | **tak**, filtruj po nim |
| 6 | `type` | str | Zawsze `CSI_DATA`. | walidacja |
| 7 | `role` | str | Firmware odbiornika: `AP` (active_ap) albo `PASSIVE` (passive). | opcjonalnie |
| 8 | `mac` | str | MAC nadawcy pakietu, wielkie litery. | opcjonalnie |
| 9 | `rssi` | int | Siła sygnału [dBm], np. `-48`. Im bliżej 0, tym silniejszy. | tak (cecha) |
| 10–23 | `rate` … `secondary_channel` | int | Parametry odbioru z ESP-IDF (`wifi_pkt_rx_ctrl_t`): prędkość, tryb, MCS, szerokość kanału, szum (`noise_floor`), numer kanału WiFi itd. | zwykle nie |
| 24 | `local_timestamp` | int | Zegar płytki w µs. **Każda płytka ma swój zegar**, więc nie porównuj RX1 z RX2. | nie |
| 25–28 | `ant` … `real_time_set` | int | Antena, długość ramki, stan odbioru, czy płytka ma ustawiony czas. | nie |
| 29 | `real_timestamp` | float | Czas płytki w sekundach (zwykle od startu płytki). | nie |
| 30 | `len` | int | Długość bufora CSI w firmware. **Może być większa niż 128. Ignoruj ją**, liczy się tablica w kolumnie 31. | nie |
| 31 | `CSI_DATA` | tablica | `[` + **128 liczb całkowitych oddzielonych spacjami** + ` ]`. W środku nie ma przecinków. | **tak**, główne dane |

### Jak czytać `CSI_DATA`

- 128 liczb to **64 podnośne × 2**, w parach `(urojona, rzeczywista)`: `[im0 re0 im1 re1 … im63 re63]`.
- **Amplituda podnośnej k:** `sqrt(im_k² + re_k²)`. Na tym działa reszta projektu (trening, mapa na żywo, Filter Lab).
- **Faza:** `atan2(im_k, re_k)`. Jest zaszumiona przez przesunięcia zegara, więc rzadko przydaje się bez korekcji.
- **Kolejność podnośnych to kolejność z ESP32, nie z częstotliwości:** indeksy 0..31 odpowiadają podnośnym 0..31, a 32..63 podnośnym −32..−1.
- **Podnośne bez sygnału:** indeksy **27–37** to pasma ochronne, zawsze 0. **Indeks 0** to artefakt: duża, stała wartość (ok. 100), która nie jest pomiarem. Odrzuć te 12 podnośnych. Zostaje 52 użytecznych. Najprościej odrzucać podnośne, których średnia amplituda jest bliska 0, i zawsze indeks 0.

### Walidacja linii

Linię odrzuć, gdy którykolwiek warunek nie jest spełniony. Śmieci z portu szeregowego zdarzają się rzadko, ale się zdarzają.

1. `line.split(",")` daje **dokładnie 32 pola**.
2. Pole 6 równa się `CSI_DATA`.
3. Pole 31 zaczyna się od `[` i kończy na `]`.
4. W środku są **co najmniej 128 liczb całkowitych** (użyj pierwszych 128).

## 5. Czas, częstotliwość i łączenie odbiorników

- Nadajnik wysyła około **`PACKET_RATE` pakietów/s** (`csi.conf`, zwykle 50) **na każde łącze**. W praktyce przychodzi 30–50/s, **nierówno**: są przerwy i serie.
- Do analizy w oknach czasowych **przelicz próbki na równą siatkę czasu** po `pc_time`, np. interpolacją liniową do 30 Hz. Tak robi `tools/csi_features.resample()`, używane w treningu.
- RX1 i RX2 mają wspólny zegar (`pc_time` pochodzi z tego samego komputera), więc okna z obu odbiorników łączysz po czasie.
- Opóźnienie od pakietu radiowego do datagramu UDP to zwykle kilka milisekund.

## 6. Zgodność z resztą projektu

Linie w strumieniu mają ten sam format co wiersze w `data/<sesja>/<etykieta>/*.csv`. Dzięki temu:

- detektor może czytać tym samym kodem nagrania z plików (do treningu i testów) i strumień na żywo (do działania);
- cechy liczone przy treningu (`tools/csi_features.py`: amplituda względem pustego pokoju, `shift`, `motion`) można liczyć identycznie na żywo. Tak robi `tools/live_map.py`;
- model wytrenowany przez `./esp.sh train` (plik `data/<sesja>/model.joblib`) zawiera listę łączy, maski podnośnych i bazę pustego pokoju potrzebne do policzenia cech.

**Uwaga:** strumień zawiera dane **surowe**, bez filtrów z Filter Lab. Jeśli model był trenowany na danych z `data_filtered/`, detektor musi przepuścić strumień przez te same filtry (`filter_lab/filters.py`). Inaczej wyniki będą gorsze.

## 7. Gotowe narzędzie: `tools/stream_reader.py`

Zamienia strumień z powrotem w zwykły CSV **z nagłówkiem**. Przydaje się, gdy detektor czyta CSV ze standardowego wejścia albo z pliku:

```bash
.venv/bin/python tools/stream_reader.py --port 5001 | python detektor.py        # RX1 na stdin
.venv/bin/python tools/stream_reader.py --port 5001 --port 5002 | python det.py # oba odbiorniki w jednym strumieniu
.venv/bin/python tools/stream_reader.py --port 5002 --out rx2_live.csv           # do pliku
```

Pierwsza linia na wyjściu to nagłówek, potem jedna linia na pakiet, opróżniana od razu (`flush`). Komunikaty diagnostyczne idą na stderr.

## 8. Przykład odbiorcy (Python, sama biblioteka standardowa)

Kompletny, działający przykład. Odbiera oba odbiorniki, waliduje linie, liczy amplitudy i co sekundę wypisuje prosty wskaźnik ruchu dla każdego łącza. To miejsce na wpięcie własnej detekcji.

```python
#!/usr/bin/env python3
import collections
import math
import select
import socket
import time

PORTS = {"RX1": 5001, "RX2": 5002}   # musi zgadzać się z ./esp.sh stream
DEAD = {0} | set(range(27, 38))      # podnośne bez pomiaru (artefakt + pasma ochronne)
WINDOW_S = 2.0                       # długość okna analizy

def parse(line):
    """Linia CSV -> (pc_time, rx, link, rssi, [52 amplitudy]) albo None."""
    f = line.rstrip().split(",")
    if len(f) != 32 or f[6] != "CSI_DATA" or not (f[31].startswith("[") and f[31].endswith("]")):
        return None
    try:
        v = [int(x) for x in f[31][1:-1].split()][:128]
        if len(v) < 128:
            return None
        amp = [math.hypot(v[2 * k], v[2 * k + 1]) for k in range(64) if k not in DEAD]
        return float(f[0]), f[4], f[5], int(f[9]), amp
    except ValueError:
        return None

socks = {}
for rx, port in PORTS.items():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    s.bind(("127.0.0.1", port))
    socks[s] = rx

buf = collections.defaultdict(collections.deque)   # link -> deque[(pc_time, amp)]
last_seen = {rx: time.time() for rx in PORTS}     # ostatni pakiet z odbiornika (czas lokalny)
link_seen = {}                                     # ostatni pakiet z łącza (czas lokalny)
next_report = time.time() + 1

while True:
    ready, _, _ = select.select(list(socks), [], [], 0.2)
    for s in ready:
        p = parse(s.recv(65535).decode("ascii", "replace"))
        if p is None:
            continue
        t, rx, link, rssi, amp = p
        last_seen[rx] = time.time()
        if ">" in link and link.split(">")[0].count(":") == 5:
            continue                                  # nieznany nadajnik (obce urządzenie) — pomiń
        link_seen[link] = time.time()
        q = buf[link]
        q.append((t, amp))
        while q and q[0][0] < t - WINDOW_S:
            q.popleft()

    now = time.time()
    if now >= next_report:
        next_report = now + 1
        for rx, ts in last_seen.items():
            if now - ts > 2:
                print(f"! brak danych z {rx} od {now - ts:.0f} s")
        for link, q in sorted(buf.items()):
            if now - link_seen[link] > WINDOW_S:
                q.clear()                             # stare dane — łącze zamilkło, nie udawaj, że działa
                continue
            if len(q) < 10:
                continue
            # wskaźnik ruchu: średnie odchylenie std amplitudy podnośnych w oknie, względem średniej
            cols = list(zip(*(a for _, a in q)))
            motion = sum((sum((x - sum(c) / len(c)) ** 2 for x in c) / len(c)) ** 0.5 / (sum(c) / len(c) + 1e-6)
                         for c in cols) / len(cols)
            print(f"{link}: {len(q) / WINDOW_S:4.0f} pkt/s  ruch {motion * 100:5.1f}%")
            # <- tu wstaw własną detekcję (np. model.predict na cechach z okna)
```

Przykład celowo nie używa numpy, żeby działał wszędzie. W prawdziwym detektorze trzymaj okno jako `numpy.ndarray` i licz cechy funkcjami z `tools/csi_features.py`, tymi samymi co przy treningu.

## 9. Częste błędy

| Objaw | Przyczyna i rozwiązanie |
|---|---|
| `OSError: Address already in use` przy `bind` | Port zajmuje inny proces, np. drugi detektor albo `stream_reader.py`. Na porcie może słuchać jeden program. |
| Detektor nic nie dostaje | Czy `./esp.sh stream` działa i pokazuje `● LIVE … /s` większe od 0? Czy porty się zgadzają (nadawca wypisuje je przy starcie)? Przy dwóch komputerach: `--stream-host` = IP detektora, detektor robi `bind("0.0.0.0", port)`, zapora przepuszcza UDP. |
| Pierwsza linia nie parsuje się jako nagłówek | W strumieniu UDP nie ma nagłówka. Kolumny są stałe (sekcja 4). Nagłówek dodaje tylko `stream_reader.py`. |
| Pakiety od dziwnych MAC-ów (`link` = `AA:BB:…>RX1`) | Obce urządzenia na tym samym kanale WiFi albo nadajnik bez przypisanego MAC w `layout.json` (`./esp.sh assign TX1 <MAC>`). Odrzucaj je. |
| Pojedyncze pakiety z amplitudą kilka razy większą na wszystkich podnośnych | Znana cecha ESP32: skoki skali/wzmocnienia. Odrzuć je albo znormalizuj każdy pakiet przez jego średnią amplitudę. Wpływ filtrów da się sprawdzić w `./esp.sh filters`. |
| Mniej pakietów/s niż `PACKET_RATE` | Normalne, typowo 30–50/s. Poniżej około 10/s: płytki za daleko, zajęty kanał WiFi albo słaby powerbank nadajnika. |

## 10. Pliki w repo

| Plik | Rola |
|---|---|
| `tools/csi_record.py` | Nadawca: funkcja `stream()`, opcje `--stream*` |
| `tools/stream_reader.py` | Odbiór UDP → CSV z nagłówkiem (stdout/plik) |
| `tools/csi_common.py` | `CSI_HEADER` (lista kolumn), `parse_amp()`, `link_id()`, `load_layout()` |
| `tools/csi_features.py` | Cechy okna (te same przy treningu i na żywo) |
| `layout.json` | Węzły (`TX1`, `RX1`, `RX2`), ich MAC-i i pozycje w pokoju |
