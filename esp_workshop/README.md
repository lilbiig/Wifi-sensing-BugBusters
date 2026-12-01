# WiFi Sensing — ESP32 CSI (macOS / Linux / WSL)

Instrukcja organizatorów, przeniesiona na macOS (Intel i Apple Silicon), działa też na Linuksie i w WSL. Jeden plik konfiguracyjny (`csi.conf`) i jeden skrypt (`esp.sh`) zastępują ręczne klikanie w `menuconfig`.

```
esp_workshop/
├── setup_macos.sh     # instalacja środowiska na macOS (ESP-IDF v4.3 + Python 3.9 + toolchain)
├── setup_linux.sh     # to samo dla Ubuntu/Debian/WSL2
├── esp.sh             # budowanie / wgrywanie / monitor / zapis CSI
├── csi.conf           # SSID, hasło, kanał, packet rate, baud  ← EDYTUJ TO
├── tools/             # csi_capture.py, csi_record.py (nagrywanie), csi_dataset.py (analiza)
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

## 5. Nagrywanie aktywności (siedzi / stoi / skacze / biega …)

### Ustawienie

1. Postaw płytki na stałe, 2–4 m od siebie, najlepiej na wysokości ok. 1 m. Strefa ruchu jest **między** nimi. Zaklej je taśmą i **nie ruszaj do końca nagrań**.
2. Odbiornik (ap) podłącz kablem do Maca, nadajnik (sta) do powerbanka.
3. Osoba prowadząca siada przy laptopie poza strefą i przez cały czas siedzi w tym samym miejscu. Osoba „aktorka” wchodzi w strefę.

### Nagrywanie

```bash
./esp.sh record
```

Skrypt pyta o imię osoby i opis ustawienia, sprawdza, czy płyną dane, a potem pokazuje menu:

```
Aktywności (osoba: ania, nagrane/plan):
   1) pusty          0/3 ← następna
   2) siedzi         0/3
   3) stoi           0/3
   4) chodzi         0/3
   5) skacze         0/3
   6) biega          0/3
   7) macha          0/3
   8) przysiady      0/3
  Enter=nagraj następną  nr=wybierz  +nazwa=nowa aktywność  o=zmień osobę  u=usuń ostatnie  q=koniec
```

- **Enter** nagrywa następną aktywność z planu. Kolejność jest przeplatana (pusty, siedzi, …, potem znów pusty), żeby dryf sygnału nie mieszał się z etykietami.
- Komputer **mówi po polsku** nazwę aktywności i „start za 3”. Potem są 3 tyknięcia, „ping” na starcie i „dzwonek” na końcu. Aktorka nie musi patrzeć na ekran.
- W trakcie nagrania widać pakiety na sekundę i **pasek ruchu**. Przy `pusty` pasek powinien być prawie zerowy, przy `skacze` i `biega` duży. Jeśli nie jest, coś jest nie tak.
- `u` usuwa ostatnie nagranie, gdy coś poszło źle (ktoś wszedł, aktorka zaczęła za późno itp.).
- `+lezy` dodaje nową aktywność w locie. `o` zmienia osobę: nagrania kilku osób to podstawa, żeby model nie uczył się jednej sylwetki.

Opcje (po `--`):

```bash
./esp.sh record -- --duration 15 --reps 5 --person ania
./esp.sh record -- --activities "pusty,siedzi,stoi,skacze,biega,upadek" --session sala1
./esp.sh record -- --auto --pause 5     # cały plan sam, bez Enter (5 s przerwy)
./esp.sh record -- --session sala1      # istniejąca sesja = dopisywanie
```

Wyniki:

```
data/<sesja>/
├── session.json                 # kanał, packet rate, osoby, opis ustawienia
├── labels.csv                   # 1 linia na nagranie: plik, etykieta, osoba, pkt/s, RSSI, ruch
├── pusty/pusty_ania_01.csv
├── skacze/skacze_ania_01.csv    # każda linia: pc_time,label,person,rep + surowe CSI_DATA
└── ...
```

### Dobre praktyki dla czystego zbioru danych

- Na początku **i na końcu** sesji nagraj `pusty` (pusty pokój), żeby wiedzieć, czy otoczenie się nie zmieniło.
- Nagrywaj 10–15 s, co najmniej 3–5 powtórzeń każdej aktywności i co najmniej 2–3 osoby.
- Statyczne `siedzi` i `stoi` nagrywaj w kilku miejscach strefy, bo to głównie zmiana pozycji, nie ruch.
- W czasie nagrania nikt inny nie chodzi po strefie. Najlepiej, żeby inne zespoły w pobliżu też nie chodziły.
- Przy każdej zmianie ustawienia (inna sala, przesunięte płytki) zacznij **nową sesję** (`--session`).

### Analiza

```bash
./esp.sh analyze                      # ostatnia sesja
./esp.sh analyze data/sala1 -- --window 2 --step 0.5 --fs 50 --trim 1
```

Wypisuje tabelę (nagrania, sekundy, pkt/s, RSSI i ruch na aktywność) i tworzy:

- `plots/overview.png`: heatmapa amplitudy dla każdej aktywności i linia ruchu. **To pierwsza rzecz do obejrzenia.**
- `plots/motion_by_activity.png`: czy wskaźnik ruchu rozdziela aktywności.
- `plots/recordings/*.png`: każde nagranie osobno, do wyłapania wadliwych.
- `dataset.npz`: okna gotowe do ML: `X [okna, próbki, podnośne]`, `y` (etykiety), `groups` (nagranie), `persons`.

Przetwarzanie: zostają tylko pakiety od **naszego nadajnika** (najczęstszy MAC). Ramki innych urządzeń na kanale są odrzucane, a inny MAC można wskazać przez `--mac`. Amplituda = √(im² + re²). Puste podnośne (DC i pasma ochronne) są odrzucane, zostaje ok. 52 z 64. Sygnał jest resamplowany do stałego `fs`, bo pakiety przychodzą nierówno. Początek i koniec nagrania są obcinane (`--trim`).

W Pythonie lub notebooku (`.venv/bin/python`, `.venv/bin/pip install scikit-learn jupyter`):

```python
import numpy as np
d = np.load("data/sala1/dataset.npz")
X, y, groups, persons = d["X"], d["y"], d["groups"], d["persons"]
# Train/test: dziel po NAGRANIACH (groups) albo po OSOBACH, nigdy losowo po oknach —
# sąsiednie okna z tego samego nagrania są prawie identyczne i wynik byłby zawyżony.

# albo surowo:
import sys; sys.path.insert(0, "tools")
from csi_dataset import load_session
recs = load_session("data/sala1")   # lista dict: t, amp [N,64], phase, rssi, label, person
```

> Na tym Macu nagrywanie i analiza zostały sprawdzone na symulatorze ESP32 (wirtualny port). Na prawdziwych płytkach pierwszy raz uruchom krótko: `./esp.sh record -- --duration 5 --reps 1`.

### Plan nagrań pod trenowanie modelu

**Klasy.** Lepiej mniej, ale dobrze rozróżnialnych:

| Klasa | Co robi osoba | Uwagi |
|---|---|---|
| `pusty` | nikogo w strefie | klasa bazowa, **obowiązkowa** |
| `stoi` | stoi nieruchomo | zmieniaj miejsce w strefie między powtórzeniami |
| `siedzi` | siedzi na krześle, spokojnie | jw. |
| `chodzi` | chodzi w tę i z powrotem między płytkami | normalne tempo |
| `biega` | trucht w miejscu albo po strefie | |
| `skacze` | podskoki obunóż | |
| `przysiady` | przysiady w stałym rytmie | |
| `macha` | stoi i macha rękami | trudniejsze, mały ruch |
| *(opcjonalnie)* `lezy`, `upadek` | | `upadek` nagrywaj ostrożnie, na materacu |

**Ile:**

| | minimum (szybki prototyp) | dobrze |
|---|---|---|
| długość nagrania | 10 s | 15 s |
| powtórzeń na klasę na osobę | 3 | 5 |
| osób | 2 | 3–4 |
| czas na osobę (8 klas) | ~8 min | ~15 min |

Przy `--window 2 --step 0.5` jedno 15-sekundowe nagranie daje ok. 23 okna. 5 powtórzeń × 3 osoby to ok. 350 okien na klasę, co wystarcza na Random Forest albo małą sieć 1D-CNN.

```bash
./esp.sh record -- --session sala1 --duration 15 --reps 5 --person ania
# potem kolejna osoba (dopisuje do tej samej sesji):
./esp.sh record -- --session sala1 --duration 15 --reps 5 --person bartek
```

**Żeby model działał na prezentacji, a nie tylko w Twoim notebooku:**

- **Test na osobie, której model nie widział.** Ucz na ania i bartek, testuj na cezary. Wynik z losowego podziału okien jest zawsze zawyżony.
- CSI zależy od pokoju i ułożenia płytek. **Model nauczony w jednej sali w innej zwykle nie działa.** Nagrania do treningu rób tam, gdzie będzie demo. Jeśli płytki się przesuną, nagraj chociaż po 1–2 powtórzenia każdej klasy na nowo.
- Dobrze jest mieć osobną, krótszą sesję z innej pory dnia jako test „na czysto”.
- Jeśli `pkt/s` jest dużo poniżej `PACKET_RATE` (np. 18 zamiast 50), zmień kanał albo przybliż płytki. Ruch człowieka mieści się w ok. 0–10 Hz, więc 20+ pkt/s to minimum.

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
./esp.sh record [-p PORT] [-- --duration 10 --reps 3 --person X --auto]
./esp.sh analyze [data/<sesja>] [-- --window 2 --step 0.5]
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
