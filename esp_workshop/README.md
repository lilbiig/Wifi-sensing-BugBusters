# WiFi Sensing — lokalizacja ludzi z ESP32 CSI (macOS / Linux / WSL)

Instrukcja organizatorów, przeniesiona na macOS (Intel i Apple Silicon), działa też na Linuksie i w WSL. Jeden plik konfiguracyjny (`csi.conf`) i jeden skrypt (`esp.sh`) zastępują ręczne klikanie w `menuconfig`.

```
esp_workshop/
├── setup_macos.sh     # instalacja środowiska na macOS (ESP-IDF v4.3 + Python 3.9 + toolchain)
├── setup_linux.sh     # to samo dla Ubuntu/Debian/WSL2
├── esp.sh             # budowanie / wgrywanie / monitor / zapis CSI
├── csi.conf           # SSID, hasło, kanał, packet rate, baud  ← EDYTUJ TO
├── layout.json        # układ pomieszczenia: płytki (pozycje, role, MAC), strefy  ← EDYTUJ TO
├── layouts/           # szablony: 2tx_1rx.json (zalecany), 1tx_2rx.json
├── tools/             # nagrywanie, analiza, trening, mapa na żywo, symulator
├── ESP32-CSI-Tool/    # repo StevenMHernandez/ESP32-CSI-Tool (klonowane przez setup, nie ma go w git)
├── firmware/          # gotowe .bin po kompilacji (generowane, nie ma ich w git)
└── data/              # nagrane pliki CSV
```

ESP-IDF jest w `~/esp-idf-v4.3` (tag **v4.3.7**, czyli ostatnia poprawkowa wersja 4.3, z poprawkami dla macOS), a środowisko Pythona w `~/.espressif/python_env/idf4.3_py3.9_env`.

---

## 1. Instalacja (jednorazowo)

```bash
git clone https://github.com/lilbiig/Wifi-sensing-BugBusters.git
cd Wifi-sensing-BugBusters/esp_workshop

./setup_macos.sh     # macOS
./setup_linux.sh     # Ubuntu / Debian / WSL2
```

Skrypt instaluje Rosettę (na M1/M2/M3, bo toolchain 4.3 jest tylko x86_64), pakiety z brew (`python@3.9`, `cmake`, `ninja`, `dfu-util`, `ccache`, `libusb`), ESP-IDF i jego toolchain oraz środowisko Pythona. Klonuje też ESP32-CSI-Tool (przypięty, sprawdzony commit `cce5b1a`) i dodaje alias `get_idf` do `~/.zshrc`. Na końcu uruchamia `./esp.sh doctor`. Każda pozycja powinna mieć ✔.

> Na tym komputerze instalacja jest już zrobiona. Skrypt jest dla innych laptopów z zespołu i można go uruchamiać wielokrotnie.

## 2. Konfiguracja zespołu

Edytuj `csi.conf`:

```bash
WIFI_SSID="TEAM07_CSI"      # unikalny dla zespołu
WIFI_PASSWORD="csi12345678" # min. 8 znaków
WIFI_CHANNEL=6              # 1-13
PACKET_RATE=50              # 20-100 na start
CONSOLE_BAUD=921600
FLASH_BAUD=460800
```

Kanał wybierz po sprawdzeniu, gdzie jest najmniej sieci:

```bash
./esp.sh scan
```

Skrypt sam ustawia to, co w instrukcji robi się w `menuconfig`:

| Opcja z instrukcji | Odbiornik (ap) | Nadajnik (sta) |
|---|---|---|
| WiFi SSID / Password / Channel | z `csi.conf` | z `csi.conf` |
| Packet TX rate | — | z `csi.conf` |
| Should this ESP32 collect CSI | tak | nie |
| Send CSI to serial | tak | — |
| Component config > Wi-Fi > WiFi CSI | **włączone** | włączone |
| UART baud / monitor baud | 921600 | 921600 |
| FreeRTOS tick | 1000 Hz | 1000 Hz |
| Flash | DIO, 40 MHz, 2 MB | DIO, 40 MHz, 2 MB |

Gdy zmienisz `csi.conf`, skrypt przy następnym wgrywaniu sam przebuduje konfigurację. **Wgraj wtedy ponownie obie płytki.**

## 3. Wgrywanie

Podłącz płytkę kablem micro-USB **z liniami danych**. Sam kabel do ładowania nie wystarczy.

```bash
./esp.sh            # menu: wybierasz rolę, potem port
```

Albo bezpośrednio:

```bash
./esp.sh ports                 # lista płytek, np. /dev/cu.usbserial-0001
./esp.sh flash ap  -m          # ODBIORNIK + od razu monitor
./esp.sh flash sta             # NADAJNIK
./esp.sh flash sta -p /dev/cu.usbserial-0002
```

Gdy podłączonych jest kilka płytek, skrypt pyta, na którą wgrać. Płytki odróżnisz po numerze seryjnym w nazwie portu. Najprościej podłączać je po jednej i każdą od razu podpisać markerem (AP / STA).

| Rola | Projekt | Gdzie |
|---|---|---|
| Odbiornik | `active_ap` | USB do komputera, wysyła CSI |
| Nadajnik | `active_sta` | dowolne zasilanie USB, np. powerbank |

## 4. Jak przetestować, czy działa

### Test 0: środowisko (bez płytek)

```bash
./esp.sh doctor
./esp.sh build ap && ./esp.sh build sta
```

Oczekiwany wynik: wszystkie pozycje mają ✔ i oba buildy kończą się `✔ Zbudowano ...`. Na tym Macu oba buildy już przeszły.

### Test 1: płytka jest widoczna

```bash
./esp.sh ports
```

Powinien pojawić się port `/dev/cu.usbserial-XXXX` albo `/dev/cu.SLAB_USBtoUART`. Jeśli go nie ma, zobacz [Problemy](#7-typowe-problemy).

### Test 2: odbiornik startuje

```bash
./esp.sh flash ap -m
```

W monitorze, po logach startowych, odbiornik zaczyna nadawać sieć z `csi.conf`. Na telefonie lub Macu powinna pojawić się sieć `TEAM07_CSI`. **Nie łącz się z nią.** To tylko potwierdzenie, że odbiornik działa. Na tym etapie, bez nadajnika, linii `CSI_DATA` może nie być wcale albo może być ich mało. Monitor zamykasz skrótem `Ctrl+]`.

### Test 3: nadajnik

Odłącz odbiornik albo zostaw go na innym porcie. Podłącz drugą płytkę:

```bash
./esp.sh flash sta -m
```

W logu nadajnika powinno pojawić się połączenie z siecią i uzyskany adres IP. Potem nadajnik można przełożyć na powerbank.

### Test 4: dane CSI płyną

Odbiornik podłączony do Maca, nadajnik zasilony:

```bash
./esp.sh monitor
```

Powinny przewijać się linie w tym formacie:

```
CSI_DATA,AP,3C:71:BF:xx:xx:xx,-42,11,1,7,1,0,1,1,0,0,0,-95,0,6,0,123456,0,...,128,[12 -3 15 ...]
```

### Test 5: zapis do pliku i pomiar packet rate

```bash
./esp.sh capture -t 30                  # 30 s → data/csi_RRRRMMDD_GGMMSS.csv
./esp.sh capture -o data/pusty_pokoj.csv
```

Na żywo widać `pkt/s`, średnie RSSI i liczbę zapisanych pomiarów. **Kryteria zaliczenia:**

- `pkt/s` jest zbliżone do `PACKET_RATE` z `csi.conf`, a status to `OK`.
- RSSI wynosi około −30…−70 dBm. Płytki 1–3 m od siebie.
- Gdy ktoś chodzi między płytkami, wartości w `[...]` wyraźnie się zmieniają. Możesz je zobaczyć na żywo:
  `source ~/.espressif/python_env/idf4.3_py3.9_env/bin/activate && python ESP32-CSI-Tool/python_utils/serial_plot_csi_live.py`.
  Ten skrypt może wymagać dodatkowych pakietów, np. `pip install matplotlib`, oraz ustawienia portu w kodzie.

Szybki podgląd w przeglądarce bez niczego: https://googlechromelabs.github.io/serial-terminal/ (Chrome, baud 921600). Zamknij wcześniej monitor, bo port może być otwarty tylko w jednym programie naraz.

## 5. Lokalizacja ludzi w pomieszczeniu (3 płytki)

> Instrukcja krok po kroku dla testu 1 nadajnik + 2 odbiorniki: **[pomiary.md](pomiary.md)**.

### Jak to działa

CSI mierzy się **na łączu** nadajnik → odbiornik. Człowiek najmocniej zaburza sygnał, gdy jest blisko linii między nimi, w tzw. strefie Fresnela, czyli wąskiej elipsie wokół tej linii. Kilka łączy przecinających pokój pod różnymi kątami pozwala więc ocenić, **gdzie** ktoś jest. Z 3 płytek da się zrobić 2 łącza.

| Układ | Płytki | Kable USB do laptopa | Łącza |
|---|---|---|---|
| **`2tx_1rx`** (zalecany) | RX1 = `active_ap`, TX1 i TX2 = `active_sta` | **1** (tylko RX1) | TX1>RX1, TX2>RX1 |
| `1tx_2rx` | TX1 = `active_sta`, RX1 = `active_ap`, RX2 = `passive` | 2 (RX1 i RX2) | TX1>RX1, TX1>RX2 |

W układzie `1tx_2rx` nadajnik musi wysyłać ramki 802.11g (`TX_LEGACY_RATE=1` w `csi.conf`, domyślnie włączone). Odbiornik `passive` nie raportuje CSI z ramek 802.11n nadajnika. Zmianę wprowadza łatka `patches/active_sta_legacy_rate.patch`, którą `esp.sh` nakłada automatycznie przy kompilacji.

Geometria obu układów jest równoważna (2 łącza ze wspólnym końcem). `2tx_1rx` jest wygodniejszy, bo nadajniki stoją na powerbankach w dowolnym miejscu, a do laptopa idzie jeden kabel. W `1tx_2rx` oba odbiorniki muszą mieć kabel do laptopa, więc potrzebne są dłuższe kable USB albo hub. Oprogramowanie obsługuje oba układy i więcej łączy. Jest napisane pod „wiele AP w budynku”: odczyt z wielu portów naraz, łącza identyfikowane po MAC.

Dwie metody, obie widoczne na mapie na żywo:

1. **Geometryczna (RTI, *radio tomographic imaging*).** Nie wymaga treningu. Wystarczy kalibracja pustego pokoju (15 s) i pozycje płytek w `layout.json`. Zaburzone łącze „zapala” swoją elipsę. Przy 2 łączach mówi, **przy którym łączu** ktoś jest, ale nie gdzie wzdłuż niego. Każde dodatkowe AP w budynku poprawia rozdzielczość. To podejście skaluje się na produkt: firma ochroniarska rysuje AP na planie i kalibruje pusty budynek.
2. **Model stref (uczenie maszynowe).** Klasyfikator „w której strefie jest osoba / pusto” uczony na nagraniach z **tego** pomieszczenia. Dostaje cechy z **obu łączy naraz** (fuzja wczesna). Jest dokładniejszy, ale trzeba go uczyć na miejscu i po każdym przesunięciu płytek.

### Krok 1: układ i płytki

```bash
./esp.sh layout use 2tx_1rx     # albo 1tx_2rx
# edytuj layout.json: wymiary pokoju (m), pozycje płytek x/y (m), siatka stref
./esp.sh layout                 # sprawdź rysunek layout.png
```

`layout.json` (to ten plik w przyszłości zapisze aplikacja z planem budynku):

```json
"room":  {"width_m": 6.0, "height_m": 4.0},
"nodes": [ {"id": "RX1", "role": "ap",  "x": 0.0, "y": 2.0},
           {"id": "TX1", "role": "sta", "x": 6.0, "y": 0.3},
           {"id": "TX2", "role": "sta", "x": 6.0, "y": 3.7} ],
"zones": {"grid": {"cols": 3, "rows": 2}},          // strefy A1..C2; można też listę prostokątów
"live":  {"window_s": 2, "fresnel_width_m": 0.6, "presence_threshold": 3, "crowd_factor": 2.5}
```

**Ustawienie płytek:**
- Na wysokości ok. 1–1,2 m, czyli na poziomie tułowia. Zaklej je taśmą.
- Łącza powinny **przecinać** obszar, w którym będą ludzie, i biec pod wyraźnym kątem do siebie. Najgorzej, gdy oba łącza biegną wzdłuż jednej ściany.
- Odległość TX–RX od 3 do 7 m.
- Strefy co najmniej 1,5 × 1,5 m. Mniejszych z 2 łączy nie da się rozróżnić.

Wgraj płytki. Po każdym wgraniu skrypt odczytuje MAC płytki i pyta, którym węzłem z układu jest (np. TX1 czy TX2). **Podpisz płytki markerem.**

```bash
./esp.sh flash ap        # RX1
./esp.sh flash sta       # TX1  (potem odłącz, podłącz kolejną)
./esp.sh flash sta       # TX2
./esp.sh layout          # wszystkie węzły powinny mieć MAC
```

Nadajniki ustaw w miejscach z `layout.json` i podłącz do powerbanków. Szybki test: `./esp.sh live`, potem 15 s kalibracji przy pustym pokoju i przejście przez linie łączy. Powinny „zapalać się” właściwe elipsy.

### Krok 2: nagrania treningowe

```bash
./esp.sh record -- --session sala1 --person ania
```

Domyślne etykiety to `pusty` i wszystkie strefy z układu (`a1`, `b1`, …). Komputer mówi po polsku „strefa A 1, start za 3”. Osoba wchodzi do strefy i **przez całe nagranie (20 s) zostaje w niej**: chodzi powoli, stoi, obraca się, siada. Model ma rozpoznać „osoba w strefie”, a nie jedną konkretną pozę. Przy `pusty` wszyscy wychodzą ze strefy pomiaru, także prowadzący.

| | minimum | dobrze |
|---|---|---|
| nagranie | 15 s | 20–30 s |
| powtórzeń każdej strefy | 3 | 5 |
| osób | 2 | 3–4 |
| czas na osobę (6 stref + pusty, 5 powt.) | ~10 min | ~20 min |

Te same zasady co wcześniej: kolejność jest przeplatana, `u` usuwa nieudane nagranie, `o` zmienia osobę. W trakcie nagrania widać pasek ruchu **dla każdego łącza osobno**, więc od razu widać, czy łącze „widzi” daną strefę.

Dodatkowe opcje:

```bash
./esp.sh record -- --labels "0os,1os,2os,3os" --session tlum1   # liczba osób (pod alarm zgromadzenia)
./esp.sh record -- --auto --pause 6                              # cały plan bez Enter
./esp.sh record -- --rx RX1=/dev/cu.usbserial-0001 --rx RX2=/dev/cu.usbserial-0002  # ręczne porty
```

### Strumień na żywo dla innego programu (UDP)

```bash
./esp.sh stream                       # albo ./esp.sh record -- --stream; Ctrl+C kończy
```

Ciągłe czytanie wszystkich odbiorników bez etykiet i powtórzeń. Każdy pakiet od razu idzie jako **jedna linia CSV w osobnym datagramie UDP**, z tymi samymi kolumnami co w plikach z `record` (`pc_time,label,person,rep,rx,link,…,CSI_DATA`, bez nagłówka). `label` = `live`, `person` = `-`, `rep` = `0`.

| Odbiornik | Adres |
|---|---|
| RX1 | `udp://127.0.0.1:5001` |
| RX2 | `udp://127.0.0.1:5002` |

Inne porty: `-- --stream-port 6000` (kolejne +1) albo `-- --stream-ports RX1=7001,RX2=7002`. Inny komputer w sieci: `-- --stream-host 192.168.1.20`.

Przed startem strumienia jest odliczanie (`--countdown`, domyślnie **10 s**, tak samo jak przed każdym nagraniem w `record`). Inna wartość: `-- --countdown 3`, bez odliczania: `-- --countdown 0`. Pakiety z czasu odliczania są odrzucane.

Odbiór: `tools/stream_reader.py` zamienia strumień z powrotem w zwykły CSV z nagłówkiem:

```bash
.venv/bin/python tools/stream_reader.py --port 5001 | python detektor.py     # RX1 na stdin detektora
.venv/bin/python tools/stream_reader.py --port 5002 --out rx2_live.csv        # RX2 do pliku
```

**Jednocześnie zapis do pliku** (domyślnie włączony), żeby nagranie dało się potem przeanalizować: `data/stream_<data_godzina>/live/live_stream_01.csv`. Zapisywane są dokładnie te same linie co w strumieniu, plus nagłówek. Plik jest zapisywany na dysk co sekundę, a po zakończeniu dochodzą `session.json` i wiersz w `labels.csv`. Taki folder otworzysz w `./esp.sh analyze data/stream_…` i w Filter Lab.

- `-- --session demo1`: zapis do `data/demo1/`; kolejne uruchomienia dopisują `live_stream_02.csv`, `03`… zamiast nadpisywać.
- `-- --stream-label pusty --person ania`: inna etykieta i osoba w kolumnach i w nazwie pliku (np. `pusty/pusty_ania_01.csv`).
- `-- --no-save`: tylko UDP, bez zapisu.

Nagrywanie nigdy nie czeka na odbiorcę. Detektor można włączać i wyłączać w dowolnej chwili; gdy nikt nie słucha, pakiety przepadają. Przykład własnego odbioru (bez pomocnika) jest na początku `tools/stream_reader.py`.

**Pełna specyfikacja dla autora detektora (kolumny, odczyt `CSI_DATA`, przykład odbiorcy): [STREAM_PROTOCOL.md](STREAM_PROTOCOL.md).**

### Krok 3: analiza i trening

```bash
./esp.sh analyze data/sala1
./esp.sh train   data/sala1                   # walidacja: niewidziane powtórzenia
./esp.sh train   data/sala1 -- --by person    # walidacja: niewidziana osoba (uczciwsza)
```

Najpierw obejrzyj **`plots/zones_per_link.png`**. Dla każdego łącza pokazuje, jak mocno zaburzają je poszczególne strefy. Strefy przy linii łącza powinny być najjaśniejsze. Jeśli wszystko jest jednakowe, zmień ustawienie płytek, zanim nagrasz więcej danych.

`train` wypisuje trafność na niewidzianych danych, macierz pomyłek i udział łączy w decyzjach. Zapisuje `model.joblib`, który razem z modelem zawiera bazę pustego pokoju i poziom zaburzenia „1 osoba” (do alarmu zgromadzenia).

### Odtwarzanie nagrań

`./esp.sh replay` odtwarza nagrania CSV **tym samym kodem co `live`** (okno, baza pustego pokoju z sesji) i pokazuje prawdziwą etykietę oraz bieżącą trafność. Z `--no-gui` wypisuje tylko raport i macierz pomyłek. Ostrzega, gdy odtwarzasz sesje, na których model był trenowany, bo wtedy wynik jest zawyżony.

### Krok 4: mapa na żywo (demo)

```bash
./esp.sh live                                      # pyta, czy użyć ostatniego modelu
./esp.sh live -- --model data/sala1/model.joblib
./esp.sh live -- --calib data/sala1                # tylko RTI, baza z nagrań 'pusty'
./esp.sh live -- --calib-time 20                   # tylko RTI, kalibracja na starcie
```

Na ekranie widać:
- plan pokoju z mapą zaburzeń (RTI),
- strefę wskazaną przez model, z prawdopodobieństwem,
- słupki zaburzenia każdego łącza i pakiety na sekundę,
- status: **Pusto / Obecność / ALARM zgromadzenia**. Alarm zapala się, gdy suma zaburzeń przekracza `crowd_factor` × poziom jednej osoby.

Co 0,5 s stan trafia do **`live_state.json`**. To punkt podpięcia przyszłej aplikacji dla ochrony:

```json
{"status": "Obecność — strefa B1 (84%)", "position_m": [3.1, 1.2],
 "zone": {"id": "b1", "p": 0.84, "all": {...}}, "vs_one_person": 1.1,
 "links": {"TX1>RX1": {"score": 12.4, "pkt_s": 41}, "TX2>RX1": {"score": 1.2, "pkt_s": 39}}}
```

### Bez płytek: symulator

```bash
./esp.sh sim                                   # wirtualne porty, osoba krąży po strefach
./esp.sh live -- --rx RX1=/dev/ttys005 -b 115200 --no-identify   # port z wyjścia sim
./esp.sh sim -- session --out data/sym --reps 3   # gotowa sesja do testu analyze/train
```

Symulator ma uproszczoną fizykę. Służy do testowania kodu, aplikacji i wizualizacji, **a nie** do oceny dokładności. Liczby z prawdziwych płytek będą inne.

### Ograniczenia, o których warto powiedzieć jury

- 2 łącza dają **strefy**, a nie dokładne współrzędne. Dokładność rośnie z każdym AP, bo w budynku łącza tworzą siatkę.
- Model stref jest związany z pomieszczeniem i ułożeniem płytek. RTI wymaga tylko kalibracji, dlatego to ono jest ścieżką do produktu. Model może je potem douczać na miejscu.
- Osoba **nieruchoma** daje słabszy sygnał niż poruszająca się. Cechy obejmują oba przypadki (zmiana rozkładu amplitud i ruch), ale bezruch po dłuższym czasie wymaga regularnej rekalibracji.
- Kilka osób w różnych strefach naraz to trudniejszy problem: potrzeba więcej łączy albo modeli liczących osoby.

### Ścieżka do produktu (kolejny etap)

1. **Aplikacja konfiguracyjna:** plan budynku (PNG/PDF), przeciąganie AP i ESP32, wybór ich roli, skala w metrach. Zapisuje `layout.json` (format jak wyżej: `nodes`, `zones`).
2. **Kalibracja pustego budynku** (np. w nocy) dla każdego łącza. Dalej działa RTI bez trenowania.
3. **Panel ochrony:** czyta stan (`live_state.json`, w produkcie API lub WebSocket), pokazuje mapę z obecnością i alarmami (zgromadzenie, obecność w strefie zamkniętej, osoby pozostałe w budynku podczas ewakuacji).
4. **Sprzęt:** zamiast ESP32 punkty dostępowe z obsługą CSI. Obsługę CSI w AP opisuje standard IEEE 802.11bf (WLAN Sensing).

### Przekazanie projektu innej osobie

Osoby z dostępem do repo po prostu robią `git clone` i uruchamiają `./setup_*.sh` (sekcja 1). Archiwum przydaje się, gdy ktoś nie ma dostępu albo chcesz przekazać nagrania bez wrzucania ich do git.


```bash
./esp.sh pack              # → ~/Downloads/esp_workshop_RRRRMMDD_GGMM.tar.gz (~2 MB + dane)
./esp.sh pack bez-danych   # bez katalogu data/
```

Archiwum nie zawiera `.venv/` ani `build/`, bo mają na sztywno ścieżki tego komputera. U odbiorcy:

```bash
tar -xzf esp_workshop_*.tar.gz && cd esp_workshop
./setup_linux.sh      # albo ./setup_macos.sh
./esp.sh doctor
```

- **Linux:** porty to `/dev/ttyUSB0`. Skrypt dodaje użytkownika do grupy `dialout`, potem trzeba się wylogować i zalogować. Odliczanie głosowe działa przez `spd-say` lub `espeak-ng`.
- **WSL2:** rozpakuj w katalogu domowym WSL (`~`), **nie** w `/mnt/c`. Płytkę udostępnij z PowerShella (admin): `usbipd attach --wsl --busid <BUSID>`. Dźwięku w WSL zwykle nie ma, zostaje tylko odliczanie na ekranie. Skan kanałów zrób na Windowsie (`netsh wlan show networks mode=bssid`).
- Same nagrania (`data/`) i `dataset.npz` to zwykłe pliki CSV/NumPy. Działają wszędzie, także w Google Colab.
- Folder skopiowany „jak jest”, razem z `build/`, też zadziała: `esp.sh` wykryje obcy katalog build i go przebuduje, a `.venv` zostanie odtworzone przy `analyze`.

## 6. Wszystkie komendy

```
./esp.sh                          menu interaktywne
./esp.sh flash ap|sta|passive     build + wgranie   (-p PORT, -m monitor po wgraniu, -y bez pytań)
./esp.sh build ap|sta|passive     tylko kompilacja (.bin trafiają też do firmware/<rola>/)
./esp.sh monitor [-p PORT]        monitor (Ctrl+] wychodzi)
./esp.sh capture [-p PORT] [-o plik.csv] [-t sekundy]
./esp.sh layout [use 2tx_1rx|1tx_2rx]   układ płytek + rysunek
./esp.sh register [-p PORT] | assign TX1 <MAC>   przypisanie MAC do węzła
./esp.sh record [-- --session X --person Y --duration 20 --reps 5 --labels ... --rx RX1=PORT]
./esp.sh stream [-- --stream-port 5001 --stream-host 127.0.0.1 --session X --no-save]   strumień UDP + zapis
./esp.sh analyze [data/<sesja>]          wykresy + dataset.npz
./esp.sh train [data/<sesja>] [-- --by person]   model stref
./esp.sh live [-- --model M | --calib SESJA | --calib-time 15]   mapa na żywo
./esp.sh live -- --model M --smooth 3                 opcjonalne wygładzanie decyzji (sekundy, domyślnie wyłączone)
./esp.sh replay <csv|sesja|katalog> [-- --model M --speed 2 --only b2,c2 --no-gui]   odtwarzanie nagrań jak live
./esp.sh sim [-- serve | session --out data/sym]   symulator
./esp.sh menuconfig ap|sta        ręczna konfiguracja (nadpisywana przy zmianie csi.conf)
./esp.sh clean ap|sta             idf.py fullclean + reset sdkconfig
./esp.sh erase [-p PORT]          wyczyszczenie całego flasha
./esp.sh ports | scan | doctor
./esp.sh pack [bez-danych]        archiwum do przekazania (bez build/ i .venv)
```

Środowisko IDF w zwykłym terminalu, jeśli chcesz używać `idf.py` ręcznie: `get_idf` (alias z `~/.zshrc` / `~/.bashrc`, działa w nowym oknie terminala).

**Wgrywanie bez instalowania IDF**, np. u kolegi: wyślij mu katalog `firmware/sta/`. W pliku `FLASH.txt` są adresy i gotowa komenda `esptool` (`pip install esptool`).

## 7. Typowe problemy

| Objaw | Rozwiązanie |
|---|---|
| `Nie wykryto płytki` / brak `cu.usbserial-*` | Wymień kabel na kabel z danymi. Jeśli dalej nic, zainstaluj sterownik **CP210x VCP** (Silicon Labs) i zezwól na niego w *Ustawienia systemowe → Prywatność i ochrona*. |
| `Failed to connect to ESP32` | Przytrzymaj **BOOT** podczas `Connecting....`. Możesz też ustawić `FLASH_BAUD=115200` w `csi.conf`. |
| `Port ... jest zajęty` | Zamknij inny monitor, terminal w Chrome albo drugi terminal z `capture`. |
| Śmieci w monitorze | Baud się nie zgadza. Ten sam `CONSOLE_BAUD` musi być na płytce i w monitorze, więc po zmianie wgraj płytkę ponownie. |
| Brak `CSI_DATA` | Sprawdź, czy monitorujesz **odbiornik** i czy nadajnik jest zasilony. Oba muszą mieć ten sam SSID, hasło i kanał (wgraj obie płytki po zmianie `csi.conf`). |
| Płytka ciągle się restartuje | `./esp.sh clean ap` i ponowne `./esp.sh flash ap`. Jeśli nie pomoże, `./esp.sh erase`. |
| `pkt/s` dużo niższe niż `PACKET_RATE` | Zakłócenia na kanale. Zmień kanał (`./esp.sh scan`) albo zmniejsz `PACKET_RATE`. |
| Dziwne błędy kompilacji | `./esp.sh clean ap` (to samo co `idf.py fullclean`). |

## 8. Zasady z instrukcji (skrót)

- Wszyscy dzielą pasmo, więc packet rate trzymaj możliwie niski. Dogadaj kanały z innymi zespołami.
- Laptop i telefon podłącz do sieci 5 GHz.
- **Nie przesuwaj płytek w trakcie pomiarów.** Nawet niewielkie przesunięcie zmienia CSI. Zrób kalibrację (nagranie pustego pokoju) przed właściwymi pomiarami.
- Ruch człowieka to od ułamków herca do kilkunastu herców. Szybsze zmiany odfiltruj filtrem dolnoprzepustowym.
