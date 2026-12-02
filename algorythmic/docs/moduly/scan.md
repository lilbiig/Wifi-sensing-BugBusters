# `scan.py`: skanowanie na żywo z podglądem w terminalu

Jedno polecenie na test na żywo: uruchamia nadawcę z `esp_workshop`, odbiera jego strumień UDP, prowadzi silnik
i rysuje w terminalu czytelny podgląd flag. Opcjonalnie uruchamia też [panel alarmowy](panel.md).

```bash
.venv/bin/python scan.py                                   # odliczanie esp_workshop 10 s, kalibracja 20 s + osoba 20 s
.venv/bin/python scan.py --walk-s 0                        # bez kalibracji z osobą
.venv/bin/python scan.py --delay 5 --calib-s 30
.venv/bin/python scan.py --rx RX1=/dev/ttyUSB0 --rx RX2=/dev/ttyUSB1
.venv/bin/python scan.py --baseline state/baseline.json   # bez kalibracji
.venv/bin/python scan.py --no-sender                       # nadawca działa osobno
.venv/bin/python scan.py --panel --mapa-csv ../esp_workshop/data/pokaz \
    --mapa-wideo ../esp_workshop/IMG_3163_h264.mp4 --mapa-start 1.9    # prezentacja (= ../start.sh)
```

## Przebieg

```mermaid
sequenceDiagram
    participant U as użytkownik
    participant S as scan.py
    participant W as esp_workshop (esp.sh stream)
    participant E as rt_engine
    S->>S: nasłuch UDP :5001/:5002 (przed startem nadawcy)
    S->>W: start procesu (esp.sh stream -- --stream-port … [--countdown N])
    W-->>U: komunikaty, pytania o porty, odliczanie (widoczne w terminalu)
    W->>S: pakiety UDP
    S->>S: po 20 pakietach: przełączenie na podgląd
    loop co 1 s
        S->>E: step()
        E-->>S: flagi, cechy, zdarzenia
        S->>S: render(): kalibracja, flagi, paski, zmiany, zdarzenia, status nadawcy
    end
    U->>S: Ctrl+C
    S->>W: SIGINT (po 5 s terminate)
    S->>S: zapis historii, kalibracji, raportu
```

1. **Nadawca** (`sender_command`): gdy `esp_workshop/.venv` istnieje, uruchamiane jest
   `bash esp.sh stream -- --stream-port P [--countdown N] [--rx …] [--no-identify]`. W przeciwnym razie, albo z `--direct`,
   `tools/csi_record.py --stream` startuje bezpośrednio pythonem z `algorythmic/.venv`, z parametrami z `csi.conf`.
   `esp_workshop` nie jest modyfikowane, `scan.py` tylko je uruchamia.
2. **Faza startu:** wyjście nadawcy idzie wprost do terminala (pytanie o porty, odliczanie 10 s na opuszczenie sali)
   i jednocześnie do `state/esp_stream.log` (klasa `Sender`).
3. **Podgląd** (klasa `Dashboard`) rysowany w bieżącym oknie terminala, bez alternatywnego ekranu, dopasowany do jego
   rozmiaru (`fit` przycina linie z kolorami ANSI):
   - pasek tytułu z godziną i trybem podstawy; łącza z liczbą pakietów/s i ostrzeżenie o milczącym odbiorniku;
   - pasek postępu kalibracji pustej sali, potem instrukcja kalibracji z osobą: czekanie na Enter (`'p'` + Enter pomija),
     a po potwierdzeniu pasek chodu z liczbą sekund, w których osoba faktycznie szła. Klawisze czyta `realtime.read_walk_key`
     (bez blokowania, przez `select`), a wcześniej naciśnięte klawisze są odrzucane (`realtime.flush_keys`);
   - kafle flag z czasem trwania stanu;
   - paski ruchu, energii i zmiany kanału z naniesionymi progami;
   - ostatnie zmiany flag, zdarzenia, anomalie i status nadawcy.
4. **Koniec** (Ctrl+C albo zakończenie nadawcy): nadawca dostaje SIGINT, zapisywane są `state/baseline.json` (gdy
   kalibracja się udała), raport `output/scan_<data>_raport.txt` (`realtime.write_report`) i z `--nagraj` nagranie CSV
   `output/nagranie_<data>.csv` ([recorder.md](recorder.md)).

## Opcje

| opcja | znaczenie |
|---|---|
| `--delay N` | odliczanie esp_workshop przed strumieniem (domyślnie jego 10 s) |
| `--calib-s N` | kalibracja pustej sali (domyślnie 20, z `--baseline` 0) |
| `--baseline PLIK` | wczytaj kalibrację (razem z progami z kalibracji z osobą, jeśli są w pliku) |
| `--nagraj [PLIK.csv]` | nagrywaj dane z odbiorników z bieżącymi flagami do CSV (domyślnie `output/nagranie_<data>.csv`) |
| `--walk-s N` | kalibracja z osobą: tyle sekund chodzi jedna osoba po potwierdzeniu (domyślnie 20; 0 = bez niej) |
| `--rx RX1=PORT` | port szeregowy odbiornika (można powtórzyć) |
| `--no-identify` | esp_workshop nie rozpoznaje płytek po MAC (bez resetu) |
| `--udp-port P` | port RX1 (RX2 = P+1) |
| `--direct` | `csi_record.py` bezpośrednio zamiast `esp.sh` |
| `--no-sender` | nie uruchamiaj nadawcy |
| `--panel [PORT]`, `--bez-przegladarki`, `--godziny-zamkniecia` | panel alarmowy |
| `--mapa-…`, `--sala-…` | pokazy z nagrań w panelu ([pokaz.md](pokaz.md)); podanie `--mapa-csv` uruchamia panel także bez `--panel` |

## Elementy modułu

| nazwa | opis |
|---|---|
| `sender_command(args)` | lista argumentów procesu nadawcy i jej opis |
| `Sender(cmd, log_path)` | proces nadawcy; wątek przepisuje wyjście do logu (i na ekran w fazie startu), wyłapuje linię statusu `LIVE`; `alive()`, `stop()` |
| `Dashboard(calib_s, report_path, panel)` | stan podglądu (`update`) i rysowanie (`render`) |
| `bar`, `fit`, `logscale` | paski z progami, przycinanie linii z ANSI, skala logarytmiczna pasków |
