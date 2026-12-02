# Walidacja: dlaczego wykrywamy to, co mówimy, że wykrywamy

Ten dokument zbiera dowody w trzech krokach:

1. **cechy rozdzielają klasy**: rozkład cechy, gdy warunek jest prawdziwy, leży po drugiej stronie progu niż rozkład,
   gdy warunek jest fałszywy;
2. **flagi pokrywają się z rzeczywistością**: porównanie sekunda po sekundzie z osią czasu spisaną przez operatora;
3. **granice działania**: gdzie metoda nie działa i dlaczego.

Wszystkie liczby i wykresy są liczone skryptem `docs/make_figures.py` (wyniki: `docs/dane/wyniki.json`) z nagrań
`esp_workshop/data`, tym samym silnikiem co tryb na żywo.

## 1. Dane i protokół oceny

| nagranie | długość | start | prawda |
|---|---|---|---|
| `dlugie2` | 5 min | sala pusta | oś czasu operatora (z wideo): 17 odcinków, 9 wejść/wyjść |
| `20261201_1605` | 10 min | ktoś siedzi w sali | oś czasu operatora: 14 odcinków, 7 wejść/wyjść |
| `sala1`, `lezaki3`, `lezaki4`, `lezaki5` | po 20 s, 2–3 powtórzenia | – | etykieta nagrania: `pusty` albo sektor `a1`…`c2` z nieruchomą osobą |

Zasady oceny (żeby nie oszukiwać samych siebie):

- **Przesunięcie wideo względem danych** (wideo było uruchamiane ręcznie) jest szacowane automatycznie, ale **tylko
  z flag obecności i ruchu** (0–30 s): dlugie2 14 s, 1605 6 s. Flag ocenianych potem osobno (liczba osób, wzmożony ruch)
  nie używamy do strojenia przesunięcia.
- Sekundy w odległości **±5 s od każdej zmiany na osi czasu są pomijane**, bo czasy z wideo są przybliżone.
- Odcinki, w których operator nie podał stanu (np. „ruch” przy kilku osobach), nie są oceniane dla tej flagi.
- Miara to **trafność zbalansowana**: średnia czułości (trafne sekundy przy prawdziwym warunku) i swoistości
  (trafne sekundy przy fałszywym warunku). Klasy są bardzo nierówne (np. wzmożony ruch to ~10% czasu), a zwykła trafność
  nagradzałaby flagę, która nigdy się nie włącza.
- Obecność statyczną oceniamy z podstawą wyznaczoną z **innego** nagrania pustej sali niż oceniane.

## 2. Rozdzielność cech

![Rozkłady cech](img/05_rozklady_cech.png)

*Wykres 5. Każdy słupek to liczba sekund z daną wartością cechy. Niebieskie: warunek fałszywy według operatora,
pomarańczowe: prawdziwy. Przerywana linia: próg silnika. Liczba osób i wzmożony ruch są pokazane tylko w sekundach,
w których system orzekł chodzenie, bo tylko wtedy te progi działają.*

| flaga | cecha i próg | warunek fałszywy: po właściwej stronie progu | warunek prawdziwy: po właściwej stronie progu |
|---|---|---|---|
| ktoś jest (dlugie2) | zmiana profilu > 6× szumu | **100%** (13 s) | **98,5%** (137 s) |
| ktoś idzie (oba nagrania) | udział ramek aktywnych ≥ 0,30 | **98,4%** (61 s) | **100%** (56 s) |
| więcej niż 1 osoba (gdy ktoś idzie) | mediana energii 6 s ≥ 5,2× | 45% (85 s) | 74% (201 s) |
| wzmożony ruch (gdy ktoś idzie) | ≥ 2 z 3 cech wzmożenia (bez kalibracji z osobą) | 84% (275 s) | 85% (20 s) |

Wnioski:

- **Obecność i chodzenie są rozdzielone prawie idealnie.** Rozkłady leżą po dwóch stronach progu, z zapasem rzędu
  dziesiątek razy (skala logarytmiczna). Są to zjawiska fizycznie silne: osoba w sali zmienia kształt kanału
  10–300× bardziej niż wynosi szum pustej sali, a chodzenie daje aktywne ramki Dopplera przez większość czasu.
- **Liczba osób jest cechą najsłabszą.** Energia ruchu rośnie z liczbą chodzących osób, ale jedna szybko chodząca osoba
  blisko łącza daje tyle samo co dwie spokojne. Ocenę na poziomie flagi (81% / 75%) poprawiają dopiero potwierdzanie
  i okno 6 s. W pojedynczej sekundzie rozkłady w dużej części na siebie zachodzą.
- **Wzmożony ruch** wymaga zgody 2 z 3 cech. Poprzednia reguła („dowolna z cech”) obejmowała 100% sekund wzmożonych,
  ale tylko 72% zwykłego ruchu było poniżej progu. Teraz jest 84% i 85%: mniej fałszywych alarmów kosztem krótszego alarmu
  w czasie epizodu. Z kalibracją z osobą fałszywych epizodów jest jeszcze mniej ([metoda.md, punkt 6](metoda.md#6-od-cech-do-flag)).
  W panelu to nadal **ostrzeżenie**, a nie alarm.

## 3. Porównanie z osią czasu operatora

### dlugie2 (sala pusta przy starcie)

![Flagi dlugie2](img/11_flagi_dlugie2.png)

*Wykres 11. Wiersze „operator” to oś czasu z wideo (szare: tak, kreskowane: nie wiadomo), wiersze „system” to flagi silnika.
U góry zdarzenia: operator (szare trójkąty) i system (kolorowe znaczniki).*

| flaga | sekund ocenionych | czułość | swoistość | trafność zbalansowana |
|---|---|---|---|---|
| ktoś jest | 150 | 100% (137/137) | 100% (13/13) | **100%** |
| ktoś idzie | 67 | 100% (46/46) | 100% (21/21) | **100%** |
| więcej niż 1 osoba | 150 | 84% (102/122) | 79% (22/28) | **81%** |
| wzmożony ruch | 150 | 75% (12/16) | 90% (121/134) | **83%** |

- Wejście trzech osób do pustej sali (~29 s) zostało rozpoznane jako **„weszło więcej niż jedna osoba”**.
- Siedzenie i leżenie jednej osoby (~82–110 s): obecność trwa, a „ktoś idzie” gaśnie. System odróżnia więc obecność
  bez ruchu od pustej sali.
- Oba epizody wzmożonego ruchu (~128–148 s, ~176–190 s) zostały wykryte; drugi tylko w końcówce (185–190 s), stąd czułość
  75%. Dodatkowe ostrzeżenia pojawiły się przy energicznym ruchu kilku osób (~38–47 s, ~158 s, ~198–200 s).
- Późniejsze wejścia i wyjścia przy osobach w sali są zgłaszane jako „ruch po bezruchu”, zgodnie z założeniem (patrz niżej).

### 1605 (ktoś w sali przy starcie, bez kalibracji)

![Flagi 1605](img/12_flagi_1605.png)

| flaga | sekund ocenionych | czułość | swoistość | trafność zbalansowana |
|---|---|---|---|---|
| ktoś jest | 457 | 93% (399/427) | **7% (2/30)** | **50%** |
| ktoś idzie | 50 | 100% (10/10) | 100% (40/40) | **100%** |
| więcej niż 1 osoba | 457 | 72% (95/132) | 78% (255/325) | **75%** |
| wzmożony ruch | 478 | 100% (4/4) | 96% (454/474) | **98%** |

- **Obecność nie działa bez kalibracji pustej sali.** Na starcie siedziała osoba, więc „tło startowe” objęło ją jako tło.
  Gdy wyszła (~56–95 s), kanał różnił się od tego tła, więc obecność dalej świeciła. To bezpośredni dowód, że
  **kalibracja pustej sali jest warunkiem poprawnej obecności**. Dlatego `scan.py` domyślnie kalibruje 20 s, a panel pokazuje
  pasek kalibracji.
- Flagi oparte na ruchu (ktoś idzie, wzmożony ruch) działają mimo złej podstawy: 100% i 98%. Fałszywych sekund
  wzmożonego ruchu jest 20 (poprzednia reguła: 39). Energia Dopplera jest
  liczona względem szumu, który przy siedzącej osobie jest prawie taki sam jak w pustej sali.

### Podsumowanie

![Trafność](img/09_trafnosc.png)

## 4. Obecność statyczna w różnych miejscach sali

Czy wykrywamy **nieruchomą** osobę? Dla każdej sesji podstawę wyznaczamy z pierwszego nagrania pustej sali, a oceniamy
pozostałe nagrania pustej sali i nagrania z osobą nieruchomo w każdym z sześciu sektorów.

![Obecność statyczna](img/06_obecnosc_statyczna.png)

*Wykres 6. Punkt = 1 sekunda, kreska = mediana. Niebieskie: pusta sala (inne nagranie niż podstawa), pomarańczowe: osoba
w sektorze. Przerywana linia: próg 6×.*

| sesja | pusta sala poniżej progu | osoba powyżej progu | według sektora (a1 / a2 / b1 / b2 / c1 / c2) |
|---|---|---|---|
| lezaki5 | 91% (34 s) | 83% (284 s) | 56 / 88 / 86 / 96 / 100 / 63% |
| lezaki3 | 73% (33 s) | 86% (249 s) | 50 / 72 / 94 / 100 / 100 / 100% |
| lezaki4 | 100% (34 s) | 36% (269 s) | 0 / 0 / 50 / 45 / 100 / 0% |
| sala1 | 81% (16 s) | 37% (185 s) | 12 / 48 / 53 / 38 / 50 / 0% |

Wnioski:

- Obecność statyczna jest liczona na **łączu głównym** TX1 (lewa ściana, środek) → RX1 (prawy dolny róg). Osoba w **c1**,
  tuż przy odbiorniku RX1, zmienia profil o 20–300× szumu i jest wykrywana w 100% sekund w każdej sesji lezaki.
  Osoba w sektorach daleko od tego łącza (zależnie od sesji a1, a2, c2) zmienia profil słabo, często poniżej progu.
  Zgadza się to z fizyką: zaburzenie jest największe w strefie Fresnela łącza i przy samej antenie.
- Rozrzut między sesjami (lezaki4 vs lezaki5, ten sam układ sali) pokazuje, że przy dwóch łączach zasięg obecności
  statycznej zależy od dokładnego ustawienia płytek. **Na żywo pomaga ruch:** wchodząca osoba jest wykryta przez Doppler,
  a potwierdzanie (wyłączenie po 6 s) utrzymuje obecność w krótkich chwilach bezruchu.
- Na tych 20-sekundowych nagraniach sama flaga „ktoś jest” bywa włączona na pierwszych i ostatnich sekundach także
  w pustej sali. Przyczyną jest brzeg okna Dopplera na początku nagrania, a nie profil (patrz `docs/make_figures.py`).
  Na ciągłym strumieniu ten efekt nie występuje (dlugie2: swoistość 100%).

## 5. Mapa stref

![Mapa stref](img/10_mapa_stref.png)

*Wykres 10. Lewa strona: mediana heatmapy RTI dla nagrań z etykietą. Osoba w c1 rozjaśnia dolny pas, a w b2 górny,
czyli łącza, które przecina. Prawa strona: macierz pomyłek modelu stref (klatki co 0,5 s, nagrania lezaki5 nieużywane
w treningu).*

- Trafność ogólna: **73%** (285 klatek). Pusta sala: 100%. Sektory c1 i a1: 98% i 88%.
- Sektor **a2 jest zawsze mylony z b2**, a c2 często z b2. Przy dwóch łączach sąsiednie sektory po tej samej stronie linii
  łącza dają podobny obraz. Więcej łączy (płytek) poprawiłoby rozdzielczość.
- Walidacja krzyżowa przy treningu (`train_zones.py`, zostaw-jedno-powtórzenie) dawała ~70%, czyli wynik na nowych
  nagraniach jest zgodny z oczekiwanym.

## 6. Ograniczenia (świadome)

| ograniczenie | przyczyna | jak sobie radzimy |
|---|---|---|
| obecność wymaga kalibracji pustej sali w tej samej sesji | kanał zależy od ustawienia przedmiotów i płytek; podstawa sprzed 30 min już nie pasowała | domyślna kalibracja 20 s w `scan.py`, pasek kalibracji w panelu, zapis `state/baseline.json` |
| kierunek ruchu (wejście czy wyjście) przy osobach w sali | 2 łącza nie dają kierunku; próba przez zmianę profilu: zły kierunek ~1/3 przypadków | zdarzenie „ruch po bezruchu”; „weszła osoba” tylko do pustej sali |
| liczba osób oparta głównie na energii ruchu | jedna energiczna osoba wygląda jak dwie; bez ruchu dwie osoby blisko siebie albo jedna osoba między łączami są niejednoznaczne | próg energii z kalibracji z osobą, cecha „każde łącze zaburzone” bez ruchu, okno 6 s, potwierdzanie 3/10 s; flaga, a nie licznik |
| osoba nieruchoma > 3 min może zostać uznana za tło | trwała zmiana bez ruchu jest nieodróżnialna od przestawienia mebla | anomalia „zmiana otoczenia” informuje o przestawieniu podstawy |
| słaba obecność statyczna w kątach sali | mało łączy, strefa Fresnela nie obejmuje kątów | ruch (Doppler) wykrywa osobę przy wejściu; więcej płytek |
| walidacja na 2 długich nagraniach z jedną salą | czas hackathonu | progi sprawdzane krzyżowo (dobór na jednym, test na drugim); osie czasu i skrypt w repo do powtórzenia |
