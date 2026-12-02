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
| więcej niż 1 osoba (gdy ktoś idzie) | mediana energii 6 s ≥ 5,2× | 45% (85 s) | 77% (190 s) |
| wzmożony ruch (gdy ktoś idzie) | ≥ 2 głosy wzmożenia (bez kalibracji z osobą) | 90% (264 s) | 70% (20 s) |

Wnioski:

- **Obecność i chodzenie są rozdzielone prawie idealnie.** Rozkłady leżą po dwóch stronach progu, z zapasem rzędu
  dziesiątek razy (skala logarytmiczna). Są to zjawiska fizycznie silne: osoba w sali zmienia kształt kanału
  10–300× bardziej niż wynosi szum pustej sali, a chodzenie daje aktywne ramki Dopplera przez większość czasu.
- **Liczba osób jest cechą najsłabszą.** Energia ruchu rośnie z liczbą chodzących osób, ale jedna szybko chodząca osoba
  blisko łącza daje tyle samo co dwie spokojne. Ocenę na poziomie flagi (81% / 70%) poprawiają dopiero potwierdzanie
  i okno 6 s. W pojedynczej sekundzie rozkłady w dużej części na siebie zachodzą.
- **Wzmożony ruch** (od 2 grudnia: głos „szybkie składowe” waży 2, energia i wzrost względem typowego ruchu po 1).
  Bez kalibracji z osobą próg szybkich składowych to stałe 3× pustej sali: 90% zwykłego ruchu poniżej progu, 70% sekund
  wzmożonych powyżej. Z kalibracją z osobą próg wynika z chodu jednej osoby i jest czulszy (próby 9 i 5 m: wszystkie
  epizody, 0 fałszywych), ale przy kilku osobach idących energicznie daje więcej ostrzeżeń
  ([metoda.md, punkt 6](metoda.md#6-od-cech-do-flag)). W panelu to nadal **ostrzeżenie**, a nie alarm.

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
| wzmożony ruch | 150 | 31% (5/16) | 100% (134/134) | **66%** |

- Wejście trzech osób do pustej sali (~29 s) zostało rozpoznane jako **„weszło więcej niż jedna osoba”**.
- Siedzenie i leżenie jednej osoby (~82–110 s): obecność trwa, a „ktoś idzie” gaśnie. System odróżnia więc obecność
  bez ruchu od pustej sali.
- Wzmożony ruch bez kalibracji z osobą (próg stały): ostrzeżenie tylko w pierwszym epizodzie (~128–130 i 139–145 s),
  drugi (~176–190 s) pominięty, za to bez fałszywych ostrzeżeń (wcześniej 13 fałszywych sekund przy energicznym ruchu
  kilku osób). Z kalibracją z osobą (7 s chodu jednej osoby wyciętych z nagrania) wykryte są oba epizody, ale ostrzeżenie
  świeci też przy energicznym chodzie trzech osób (~37–47, 61–69, 150–169, 190–209 s).
- Późniejsze wejścia i wyjścia przy osobach w sali są zgłaszane jako „ruch po bezruchu”, zgodnie z założeniem (patrz niżej).

### 1605 (ktoś w sali przy starcie, bez kalibracji)

![Flagi 1605](img/12_flagi_1605.png)

| flaga | sekund ocenionych | czułość | swoistość | trafność zbalansowana |
|---|---|---|---|---|
| ktoś jest | 457 | 93% (399/427) | **7% (2/30)** | **50%** |
| ktoś idzie | 50 | 100% (10/10) | 100% (40/40) | **100%** |
| więcej niż 1 osoba | 457 | 62% (82/132) | 78% (255/325) | **70%** |
| wzmożony ruch | 478 | 100% (4/4) | 98% (465/474) | **99%** |

- **Obecność nie działa bez kalibracji pustej sali.** Na starcie siedziała osoba, więc „tło startowe” objęło ją jako tło.
  Gdy wyszła (~56–95 s), kanał różnił się od tego tła, więc obecność dalej świeciła. To bezpośredni dowód, że
  **kalibracja pustej sali jest warunkiem poprawnej obecności**. Dlatego `scan.py` domyślnie kalibruje 20 s, a panel pokazuje
  pasek kalibracji.
- Flagi oparte na ruchu (ktoś idzie, wzmożony ruch) działają mimo złej podstawy: 100% i 99%. Fałszywych sekund
  wzmożonego ruchu jest 9 (reguła „2 z 3”: 20, starsza: 39). Energia Dopplera jest
  liczona względem szumu, który przy siedzącej osobie jest prawie taki sam jak w pustej sali.

### Próby 12 / 9 / 5 m (2 grudnia: ta sama sala, zmieniana tylko odległość nadajnik–odbiorniki)

Trzy próby, każda z kalibracją pustej sali i z osobą: `output/nagranie_20261202_034741.csv` (~12 m), `…_035425.csv`
(~9 m), `…_040057.csv` (~5 m), nagrane z `scan.py --nagraj`. Oś czasu operatora pochodzi z jednego filmu; czas filmu
przeliczony na czas danych przez chwilę rozpoczęcia kalibracji z osobą (odstępy między próbami na filmie i w danych
zgadzają się co do 1 s). Wykluczone sekundy: 2 s przed i 5 s po każdej zmianie danej flagi (opóźnienie silnika).
Odtworzenie nagrania tym samym silnikiem daje te same flagi co na żywo (538 z 539 sekund).

Trafność zbalansowana (czułość / swoistość), flagi zapisane na żywo → silnik po poprawkach z 2 grudnia:

| flaga | 12 m | 9 m | 5 m |
|---|---|---|---|
| ktoś idzie | 0,45 (0,86/0,04) → **0,85** (0,86/0,84) | 0,87 → 0,87 | 0,92 → 0,92 |
| więcej niż 1 osoba | 0,81 (1,00/0,62) → 0,70 (0,39/1,00) | 0,59 (0,68/0,50) → **0,80** (0,60/1,00) | 0,52 (0,69/0,36) → 0,54 (0,38/0,71) |
| wzmożony ruch | 0,36, 0 z 1 epizodu, 5 fałszywych → 0,96, 1 z 1, 2 fałszywe | 0,50, 0 z 2 → **0,83**, 2 z 2, 0 fałszywych | 0,75, 1 z 2 → 0,67, **2 z 2**, 0 fałszywych (alarm krótszy niż epizod) |

Te same zmiany na starszych nagraniach (kalibracja z osobą symulowana z sekund chodu jednej osoby według osi czasu;
w dlugie2 było ich tylko 7):

| nagranie | flaga | silnik sprzed sesji | przed 2 grudnia, z kalibracją z osobą | po zmianach, bez kalibracji z osobą | po zmianach, z kalibracją z osobą |
|---|---|---|---|---|---|
| dlugie2 | wzmożony ruch | 0,94 (6 alarmów, 4 fałszywe) | 0,72 (4, 1) | 0,66 (2, 0) | 0,83 (5, 3) |
| dlugie2 | więcej niż 1 | 0,72 | 0,66 | 0,72 | 0,65 |
| 1605 | wzmożony ruch | 0,99 (2, 1) | 0,50 (0, 0) | 0,99 (2, 1) | 0,98 (4, 3) |
| 1605 | więcej niż 1 | 0,64 | 0,69 | 0,64 | 0,50 (z regułą bez ruchu: 0,71) |

Ruch i obecność na dlugie2 i 1605 bez zmian (1,00 / 0,90 i 1,00 / 0,43).

Co pokazały te dane:

- **12 m: zakłócenie radiowe.** Od 2:22 na filmie do końca próby, w ~80% sekund po kalibracji, widmo Dopplera jest
  podniesione **równo** 5–15× w całym paśmie 1–20 Hz na obu łączach, także gdy wszyscy stoją, i włącza się/wyłącza
  skokowo (np. 3:54 i 5:13). RSSI i liczba pakietów się nie zmieniają. Stary silnik brał to za chodzenie („ktoś idzie”
  przy stojącej osobie w 94% sekund) i za kilka osób (stąd czułość 1,00 przy „więcej niż 1”: przypadkowa). Po
  odjęciu szumu (metoda, punkt 3) stojąca osoba daje „ktoś idzie” w 9% sekund, a „więcej niż 1” przy dwóch stojących
  osobach już się nie świeci (tego energia nie widzi). Wyników 12 m nie da się więc porównać z 9 i 5 m.
- **Więcej niż 1 osoba w ruchu** działa przy 9 m (0,87). Przy 5 m chód jednej osoby w kalibracji dawał 20–46× pustej
  sali, a dwie osoby później 20–50×: przy krótkim łączu jedna osoba blisko płytek dominuje i żadna reguła progu nie
  rozdziela tych przypadków (sprawdzone: p50/p75/p90 × 0,8–1,4, średnio 0,57–0,66).
- **Więcej niż 1 osoba bez ruchu** (zmiana profilu każdego łącza) świeciła przy jednej stojącej osobie w 24% (9 m)
  i 65% (5 m) sekund, tak samo często jak przy dwóch – wyłączona (`STATIC_MULTI = False`). Z nią „więcej niż 1”:
  12 m 0,65, 9 m 0,59 (swoistość 0,50), 5 m 0,52 (swoistość 0,36), 1605 0,71; bez niej: 0,70 / 0,80 / 0,54 / 0,50.
  Średnio podobnie, ale bez niej fałszywych „więcej niż 1” prawie nie ma (swoistość 0,71–1,00), a nie wykrywa ona
  siedzącej grupy (1605). Przy długich, rozstawionych łączach i siedzących osobach warto ją włączyć.
- **Wzmożony ruch:** energia i jej wzrost względem typowego ruchu nie rozdzielały wzmożenia od chodu (AUC 0,1–0,75,
  odwrotnie w różnych próbach). Rozdziela je energia górnego pasma ≥ 13 Hz (szybkie ruchy) względem chodu z kalibracji:
  AUC 1,00 przy 9 i 5 m (chód ~1×, wzmożenie 2–3×).
- **Obecność** była prawdziwa przez cały czas prób (zawsze ktoś w sali), więc te próby nie mówią nic o fałszywej
  obecności w pustej sali.

### Test 2 grudnia, 06:40 (~9 m: obecność, potem wejścia na kartę)

`output/nagranie_20261202_064038.csv`, bez osi czasu (opis operatora: najpierw wejścia i wyjścia z nieruchomym
staniem w sali, potem na zmianę 1 i 2 osoby po odbiciu karty; przez cały test z kartą jedna osoba siedziała przy laptopie).

- **Obecność:** silnik z odejmowaniem szumu także w obecności dawał „ktoś jest” tylko przez 188 s (gasło kilka sekund
  po wejściu nieruchomej osoby). Po zmianie (obecność z energii bez korekty) 510 s – tyle co przed 2 grudnia.
- Kalibracja z osobą w tym nagraniu jest pominięta w ocenie (nieudane nagranie); działały progi domyślne.
- **Wejścia:** odcinki ruchu dzielą się na słabe (szczyt energii 3,2–3,9×) i silne (9–23×); flaga „więcej niż 1”
  włączała się 6–14 s od początku silnego odcinka, stąd okno karty 20 s (`--okno-karty`). Bez znaczników kart nie da
  się sprawdzić, które odcinki to wejścia dwóch osób.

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
| liczba osób oparta wyłącznie na energii ruchu | jedna energiczna osoba wygląda jak dwie; przy krótkim łączu (5 m) jedna osoba blisko płytek daje tyle co dwie; stojących osób energia nie widzi, a zmiana profilu przy krótkich łączach jest dla jednej i dwóch osób taka sama | próg energii z kalibracji z osobą, okno 6 s, potwierdzanie 3/10 s; flaga „prawdopodobnie więcej niż 1” do sprawdzenia kamerą, a nie licznik |
| zakłócenia radiowe (szum szerokopasmowy) | obce źródło albo niestabilny odbiornik podnosi całe widmo Dopplera | odejmowanie nadwyżki górnego pasma od energii ruchu, anomalia `szum_szerokopasmowy` (flagi ruchu mniej pewne) |
| osoba nieruchoma > 3 min może zostać uznana za tło | trwała zmiana bez ruchu jest nieodróżnialna od przestawienia mebla | anomalia „zmiana otoczenia” informuje o przestawieniu podstawy |
| słaba obecność statyczna w kątach sali | mało łączy, strefa Fresnela nie obejmuje kątów | ruch (Doppler) wykrywa osobę przy wejściu; więcej płytek |
| walidacja na 2 długich nagraniach z jedną salą | czas hackathonu | progi sprawdzane krzyżowo (dobór na jednym, test na drugim); osie czasu i skrypt w repo do powtórzenia |
