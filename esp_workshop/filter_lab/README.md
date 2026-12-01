# Filter Lab: porównanie filtrów CSI

Narzędzie bierze **surowe nagrania** z `data/<sesja>/`, przepuszcza je przez wybrane filtry i pokazuje, czy filtry pomagają. Nagrań nie zmienia, wszystko liczy w pamięci.

```bash
./esp.sh filters                 # okienko (albo w menu ./esp.sh opcja f)
```

## Okienko

**Lewa strona**
- **Foldery z nagraniami.** Lista sesji z `data/`. Możesz zaznaczyć kilka naraz (Ctrl/Shift). „Dodaj folder…” dodaje sesję z innego miejsca. Folder musi mieć układ `<etykieta>/<plik>.csv`.
- **Filtry.** Każdy filtr ma przełącznik i swoje parametry. Kolejność na liście to kolejność, w jakiej działają. Po najechaniu myszą pojawia się opis filtra.

**Zakładka „Podgląd”.** Wybierasz nagranie i łącze, a widzisz trzy wykresy:
1. surowe amplitudy wszystkich 64 podnośnych,
2. te same dane po filtrach,
3. wskaźnik ruchu przed filtrami (szary) i po nich (niebieski), na wspólnej skali.

Podgląd odświeża się sam po każdej zmianie filtra lub parametru. Pasek narzędzi pod wykresem pozwala przybliżać i zapisywać obrazek.

**Zakładka „Porównanie”.** Dla każdego zaznaczonego folderu liczy wiersze:
- **Surowe (bez filtrów)**: punkt odniesienia,
- **Tylko: X**: każdy włączony filtr osobno, żeby było widać, co daje sam,
- **Zestaw**: wszystkie włączone filtry razem.

Wynik można zapisać do CSV.

## Co znaczą kolumny

| Kolumna | Lepiej | Co mierzy |
|---|---|---|
| Skoki / min | mniej | Nagłe zmiany o ponad 25% amplitudy między próbkami. To te pionowe paski na wykresach z ESP32. |
| Szum w pustym [%] | mniej | Wskaźnik ruchu w nagraniach `pusty`. **Uwaga:** każde wygładzanie go obniża, więc sam niczego nie dowodzi. |
| Rozróżnia pusty/osoba | więcej | Jak dobrze wskaźnik ruchu oddziela `pusty` od nagrań z osobą. 0,5 = wcale, 1,0 = idealnie. Znak **−** oznacza, że w `pusty` było *więcej* ruchu niż z osobą, więc warto sprawdzić te nagrania. |
| Trafność stref | więcej | RandomForest na tych samych cechach co `./esp.sh train`. Test zawsze na innym powtórzeniu niż trening. Wymaga co najmniej 2 powtórzeń i 2 etykiet, inaczej pokazuje „—”. |

★ oznacza najlepszy wynik w kolumnie dla danego folderu.

**Który filtr jest najlepszy?** Decydują dwie ostatnie kolumny. Pierwsze dwie pokazują tylko, *co* filtr robi z sygnałem. Przy 1–2 powtórzeniach każdej strefy różnice kilku punktów procentowych mogą być przypadkowe. Pewniejsze wnioski dają sesje z większą liczbą nagrań.

## Filtry

| Filtr | Klucz | Parametry | Działa na |
|---|---|---|---|
| Usuń puste podnośne | `mask` | — | wybór podnośnych (DC, pasma ochronne, artefakt na podnośnej 0) |
| Odrzuć odstające pakiety | `drop` | `okno_s`, `k` | całe pakiety, przed przepróbkowaniem |
| Normalizacja pakietu | `norm` | — | każdy pakiet przez jego średnią (skoki skali/wzmocnienia ESP32) |
| Hampel | `hampel` | `okno_s`, `k` | każda podnośna w czasie |
| Filtr medianowy | `median` | `okno_s` | każda podnośna w czasie |
| Średnia ruchoma | `mavg` | `okno_s` | każda podnośna w czasie |
| Savitzky-Golay | `savgol` | `okno_s`, `stopien` | każda podnośna w czasie |
| Dolnoprzepustowy (Butterworth) | `lowpass` | `odciecie_hz`, `rzad` | każda podnośna w czasie (bez przesunięcia fazy) |
| PCA (odszumianie) | `pca` | `k` | wszystkie podnośne naraz |

Między filtrami na pakietach a filtrami w czasie dane są przepróbkowywane na równą siatkę („Próbkowanie [Hz]”, domyślnie 30 Hz, tak jak w `./esp.sh train`). Podnośne na wykresach są ułożone według częstotliwości (od -32 do 31), więc pasma ochronne są na brzegach, a nie w środku jak w `./esp.sh analyze`.

## Eksport przefiltrowanych danych

W okienku: zaznacz folder(y), ustaw filtry i kliknij **„Eksportuj przefiltrowane”**. W terminalu:

```bash
./esp.sh filters -- --export data/sala1                           # domyślny zestaw filtrów
./esp.sh filters -- --export data/sala1 data/inna --on mask,norm,median --force
```

Wynik trafia do `data_filtered/<sesja>__<filtry>/`, np. `data_filtered/sala1__mask-norm-hampel-lowpass/`. Folder leży poza `data/`, żeby `./esp.sh analyze` bez argumentu nie wziął eksportu za ostatnią sesję. Wyeksportowane sesje pojawiają się też na liście folderów w okienku.

**Format jest taki sam jak nagrań z `./esp.sh record`**, więc działa ze wszystkimi narzędziami:

```bash
./esp.sh train data/sala1                                         # model na surowych
./esp.sh train data_filtered/sala1__mask-norm-hampel-lowpass      # ten sam model na przefiltrowanych
```

- Każdy wiersz to jedna próbka na równej siatce czasu (domyślnie 30 Hz), a nie pakiet z płytki.
- `CSI_DATA` zawiera 128 liczb jak z ESP32, czyli 64 pary (urojona, rzeczywista). Przefiltrowana amplituda jest w części rzeczywistej, urojona = 0. Usunięte podnośne mają 0. **Fazy nie ma**, bo filtry działają na amplitudzie.
- `role` = `FILTERED`, a `rssi` jest przeliczone na siatkę czasu.
- W `session.json` jest dopisane pole `filtered`: folder źródłowy, filtry i parametry.
- `labels.csv` to kopia z nagrania, więc statystyki pkt/s w nim dotyczą danych surowych.

**Uwaga przy mapie na żywo:** model wytrenowany na przefiltrowanych danych dostaje w `./esp.sh live` surowe dane z płytek, więc będzie działał gorzej, dopóki te same filtry nie zostaną dodane do `live_map.py`.

## Bez okienka (terminal)

```bash
./esp.sh filters -- --report data/sala1
./esp.sh filters -- --report data/sala1 data/inna --on mask,norm,hampel --set hampel.k=2.5
./esp.sh filters -- --report data/sala1 --off lowpass --no-acc --out wyniki_filtrow/
```

- `--on a,b,c`: włącz tylko te filtry. `--off a,b`: wyłącz z domyślnego zestawu.
- `--set filtr.parametr=wartość`: zmień parametr, np. `lowpass.odciecie_hz=5`.
- `--no-acc`: pomiń trafność stref (szybciej).
- `--out folder/`: zapisz `porownanie.csv` i wykres podglądu dla każdego łącza.

Domyślny zestaw to: `mask`, `norm`, `hampel`, `lowpass`.

## Pliki

- `filters.py`: filtry, potok i miary. Można go importować w notebooku:
  ```python
  import sys; sys.path.insert(0, "filter_lab")
  import filters as F
  S = F.load("data/sala1")
  out = F.process_session(S, F.default_config(), fs=30)   # format jak csi_dataset.load_session
  ```
- `filter_lab.py`: okienko (tkinter + matplotlib) i tryb `--report`.

Wczytywanie nagrań i cechy do trafności pochodzą z `tools/csi_dataset.py` i `tools/csi_features.py`, więc wyniki są zgodne z `./esp.sh train`.
