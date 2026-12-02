# Metoda analizy danych

Ten dokument opisuje krok po kroku, jak silnik (`rt_engine.py` + `dsp.py`) zamienia surowe CSI na flagi.
Wszystkie wykresy pochodzą z prawdziwych nagrań i są liczone tym samym kodem co tryb na żywo
(`docs/make_figures.py`). Szare tło na wykresach oznacza przedziały, w których według osi czasu spisanej przez operatora
warunek był prawdziwy.

- [1. Wstępne przetwarzanie amplitudy](#1-wstępne-przetwarzanie-amplitudy)
- [2. Dwa zjawiska: zmiana statyczna i ruch](#2-dwa-zjawiska-zmiana-statyczna-i-ruch)
- [3. Ruch: spektrogram Dopplera](#3-ruch-spektrogram-dopplera)
- [4. Obecność statyczna: profil kanału](#4-obecność-statyczna-profil-kanału)
- [5. Podstawa (punkt odniesienia)](#5-podstawa-punkt-odniesienia)
- [6. Od cech do flag](#6-od-cech-do-flag)
- [7. Potwierdzanie (debounce)](#7-potwierdzanie-debounce)
- [8. Zdarzenia: wejścia i wyjścia](#8-zdarzenia-wejścia-i-wyjścia)
- [9. Anomalie](#9-anomalie)
- [10. Mapa stref (esp_workshop)](#10-mapa-stref-esp_workshop)
- [11. Opóźnienia](#11-opóźnienia)

---

## 1. Wstępne przetwarzanie amplitudy

Z każdego pakietu bierzemy amplitudę `|H_k|` na ważnych podnośnych `k`. Zanim cokolwiek policzymy, trzeba usunąć
dwa zakłócenia, które z obecnością człowieka nie mają nic wspólnego:

1. **Automatyczna regulacja wzmocnienia (AGC).** Odbiornik co jakiś czas zmienia wzmocnienie, a nadajnik moc.
   Wtedy cały wektor amplitud skacze w górę albo w dół (panel 1 i pionowe kreski w panelu 2). Dzielimy więc każdy pakiet
   przez jego RMS po podnośnych: `a_k = |H_k| / sqrt(mean_k |H_k|²)` (`dsp.normalized_amp`). Zostaje **kształt**
   widma, a skala znika.
2. **Pojedyncze impulsy** (zakłócenia, uszkodzone pakiety). Filtr Hampela (`dsp.hampel`, okno ±5 pakietów, 3σ według MAD)
   zastępuje medianą każdą próbkę, która odstaje od mediany okna o więcej niż 3 odporne odchylenia (panel 4, czerwone punkty).

![Przetwarzanie CSI](img/01_przetwarzanie_csi.png)

*Wykres 1. Nagranie dlugie2, 28 s wokół wejścia trzech osób (przerywana linia). W surowej amplitudzie (2) dominują skoki AGC.
Po normalizacji i filtrze (3) widać stabilny wzór pustej sali, a po wejściu szybko zmieniające się prążki: to ruch.*

## 2. Dwa zjawiska: zmiana statyczna i ruch

| zjawisko | co się dzieje w kanale | cecha | wykorzystanie |
|---|---|---|---|
| **zmiana statyczna** | osoba (także nieruchoma) przesłania lub odbija część ścieżek, więc średni kształt widma po podnośnych jest inny niż w pustej sali | `dev_ratio` = różnica kształtu profilu względem pustej sali, w jednostkach szumu pustej sali | ktoś jest |
| **ruch** | poruszające się ciało zmienia długość ścieżek odbitych, więc amplituda oscyluje z częstotliwością Dopplera `f = v/λ` | energia widma ≥ 1 Hz, udział aktywnych ramek, częstotliwość f85 | ktoś idzie, liczba osób, wzmożony ruch, wejścia |

## 3. Ruch: spektrogram Dopplera

Co sekundę, dla łącza głównego (`Engine._record`):

1. Bierzemy ostatnie **8 s** pakietów, normalizujemy je i filtrujemy (punkt 1).
2. Robimy resampling na równą siatkę **40 Hz** (`dsp.resample`; pakiety ESP32 przychodzą nierówno, średnio ~50/s).
3. Stosujemy filtr górnoprzepustowy Butterwortha **0,5 Hz** (3. rząd, bez przesunięcia fazy: `sosfiltfilt`). Usuwa on składową
   stałą, czyli profil statyczny, i bardzo wolne dryfy.
4. **PCA**: 3 pierwsze składowe po podnośnych. Ruch zmienia wiele podnośnych naraz, a w pierwszych składowych
   skupia się wspólna zmienność, więc PCA zbiera sygnał ruchu z ~52 podnośnych i odrzuca szum pojedynczych podnośnych.
5. Liczymy spektrogram każdej składowej: okno 32 próbki (0,8 s), krok 4 próbki (0,1 s), i sumujemy gęstości mocy składowych.
6. Dla każdej ramki (co 0,1 s):
   - **energia ruchu** `E` = suma mocy w paśmie ≥ 1 Hz,
   - **f85** = częstotliwość, poniżej której leży 85% energii pasma,
   - **prędkość zmiany ścieżki** = `f85 · λ`, gdzie `λ = c / 2,472 GHz ≈ 12,1 cm` (tylko diagnostyka),
   - **energia górnego pasma** `Eh` = suma mocy w paśmie ≥ 13 Hz (zmiana ścieżki > 1,6 m/s).
7. Do historii trafiają ramki z przedziału `[t−2 s, t−1 s]`, czyli ~10 na sekundę. Ostatniej sekundy nie bierzemy,
   bo na brzegu okna filtr jest niewiarygodny.

![Doppler](img/02_doppler.png)

*Wykres 2. Nagranie dlugie2. U góry spektrogram: w ciszy (pusta sala na początku, siedzenie i leżenie ~84–110 s) widmo jest puste, przy chodzeniu energia
wypełnia pasmo 1–8 Hz. W środku energia każdej ramki względem pustej sali: w pustej sali ~1×, przy ruchu 10–100×.
Ramkę uznajemy za **aktywną**, gdy przekracza 4×. Na dole energia górnego pasma (≥ 13 Hz) względem pustej sali: przy
zwykłym chodzeniu 1–3×, w okresach wzmożonego ruchu (pomarańczowe tło) więcej, bo szybkie ruchy rąk i ciała dają
wysokie częstotliwości Dopplera. Silnik używa mediany z 4 s (przerywana linia: próg bez kalibracji z osobą).*

**Szum szerokopasmowy.** Zakłócenia radiowe albo niestabilny odbiornik podnoszą widmo Dopplera **równo w całym paśmie**
(w próbie 12 m z 2 grudnia: 5–15× pustej sali od 1 do 20 Hz, przy stojących osobach, włączane i wyłączane skokowo).
Człowiek daje widmo opadające z częstotliwością (przy 1,25 Hz 14–72×, przy 20 Hz ~1×). Bez korekty stojąca osoba
dawała „ktoś idzie” w 94% sekund. Dlatego szacujemy poziom szumu jako tę część nadwyżki górnego pasma, której ruch człowieka nie tłumaczy:
`n = max(0, (hi − 1) − 0,2·(lo − 1)) / 0,8`, gdzie `hi` i `lo` to mediany z 4 s energii pasma ≥ 13 Hz i 1–6,5 Hz
względem pustej sali (u człowieka nadwyżka górnego pasma to ≤ ~0,1 nadwyżki pasma chodu, przy szumie obie są równe).
`n` odejmujemy od energii każdej ramki przed liczeniem `af`, `er4` i `er6` dla ruchu, liczby osób i wzmożenia, a przy
szumie bez ruchu zgłaszamy anomalię `szum_szerokopasmowy`. **Obecność i „pewnie pusto” liczymy z energii bez korekty:**
drobne ruchy siedzącej osoby (pisanie na laptopie, gesty) też dają płaskie widmo i korekta je wycinała. W teście
z 2 grudnia (06:40, 9 m) „ktoś jest” spadło przez to z 510 do 188 s, a sekundy uznane za puste wchłaniały osobę do
podstawy pustej sali. Odejmowanie całej nadwyżki górnego pasma też usuwało szum, ale zaniżało energię kilku idących
osób (1605: „więcej niż 1” 0,69 → 0,48).

Z ramek liczymy cechy decyzji (`Engine.step`):

| cecha | definicja | okno |
|---|---|---|
| `hi_ratio` | mediana `Eh / Eh_pustej` (szybkie składowe) | 4 s |
| `noise` (n) | szum szerokopasmowy z `hi_ratio` i energii pasma 1–6,5 Hz (wyżej) | 4 s / 6 s |
| `active_fraction` (af) | udział ramek z `E / E_pustej − n > 4` | 4 s |
| `energy_ratio_4s` (er4) | mediana `E / E_pustej − n` | 4 s |
| `energy_ratio_6s` (er6) | mediana `E / E_pustej − n` | 6 s |
| `path_speed_p90` | 90. percentyl `f85·λ` z ramek aktywnych (gdy jest ich ≥ 3) | 4 s |
| `rel_to_typical_motion` | `er4` / mediana `er4` z sekund ruchu w historii 5 min (gdy jest ich ≥ 20) | 5 min |

Mediana (a nie średnia) sprawia, że pojedynczy impuls energii nie podnosi liczby osób.

## 4. Obecność statyczna: profil kanału

**Profil** to średnia znormalizowana amplituda po podnośnych z ostatniej sekundy. Porównujemy go z profilem pustej sali
przez współczynnik korelacji Pearsona, bo liczy się kształt, a nie poziom:

```
dev = (1 − corr(profil z ostatnich 2 s, profil pustej sali)) / szum_podstawy
```

`szum_podstawy` mierzy, jak bardzo profil pustej sali różni się sam od siebie. W podstawie bierzemy pary kolejnych sekund
i każdą porównujemy z medianą **pozostałych** rekordów, tak jak w decyzji. `szum = max(p90, 1,5 × mediana)`.
`dev = 6` oznacza więc, że zmiana kształtu jest 6 razy większa niż typowa zmienność pustej sali.

![Profil statyczny](img/03_profil_statyczny.png)

*Wykres 3. sala1: średni profil łącza głównego dla pustej sali i dla osoby stojącej w trzech sektorach. Osoba w c1
(przy odbiorniku RX1 łącza głównego) zmienia kształt profilu ~7× bardziej niż osoba w a1 (przy nadajniku, z boku linii łącza). Siła zmiany zależy
od miejsca, co widać też w [walidacji](walidacja.md#4-obecność-statyczna-w-różnych-miejscach-sali).*

Ten sam wskaźnik dla każdego łącza (`dev1s_<łącze>`), stosunek zmienności `mi_<łącze>` i zmiana RSSI są liczone diagnostycznie
i trafiają do `out["features"]`. Wykorzystują je anomalie.

## 5. Podstawa (punkt odniesienia)

Wszystkie progi są względne: liczy się „ile razy więcej niż w pustej sali”. Dlatego kluczowa jest **podstawa**
(`Engine.reference`), wybierana w tej kolejności:

| tryb | skąd | kiedy |
|---|---|---|
| **pusty pokój (kalibracja)** | pierwsze `--calib-s` sekund (domyślnie 20 s na żywo) albo plik `--baseline` | zalecany; sala pusta na starcie |
| **pusty pokój** | ≥ 8 s z historii, w których silnik pewnie orzekł „pusto” (`dev < 3`, `af < 0,05`, `er4 < 1,3`) | po wyjściu wszystkich osób podstawa sama się odświeża |
| **tło startowe** | najspokojniejsze 70% sekund z historii, które nie były oznaczone jako obecność | bez kalibracji; flagi znaczą wtedy „zmiana względem tego, co było” |
| **z pamięci** | ostatnia wyznaczona podstawa | gdy przez 5 min nikt nie wyszedł i historia nie daje pustej sali |

Odporność podstawy:

- **Spójna większość** (`_consistent`): odrzucane są rekordy, których profil odstaje od mediany o więcej niż
  3× medianę odchyleń. Chroni to np. przed osobą wychodzącą z sali w pierwszych sekundach kalibracji.
- Ostatnie 2 s (`EXCL_S`) nie wchodzą do podstawy, żeby bieżąca zmiana nie „zjadła” sama siebie.
- Rekordy z obecnością nie wchodzą do podstawy, więc nieruchoma osoba nie znika po chwili.
- **Zmiana otoczenia:** gdy obecność bez żadnego ruchu trwa ≥ 180 s, silnik uznaje, że zmieniło się otoczenie
  (np. przestawiono krzesło), a nie że ktoś siedzi zupełnie nieruchomo. Przestawia wtedy podstawę i zgłasza anomalię.

Podstawa nie przenosi się między sesjami: kalibracja z innej sesji tej samej sali (30 min wcześniej) dawała stałą obecność.
Dlatego każda sesja zaczyna się od kalibracji.

## 6. Od cech do flag

Surowe wyniki w każdej sekundzie:

```
obecność   = dev > 6  lub  af ≥ 0,15  lub  er4 ≥ 1,6        (af, er4 bez odejmowania szumu)
ruch       = af ≥ 0,30
wiele_osób = er6 ≥ T_multi                  (domyślnie 5,2; z kalibracji z osobą: 1,1 × p90 energii chodu jednej osoby)
             [lub bez_ruchu*: dev_min ≥ 2 × mediana z chodu – wyłączone, STATIC_MULTI = False]
wzmożony   = ruch  i  głosy ≥ 2:  szybkie = hi_ratio − (hi_bez_ruchu − 1) ≥ 1,2 × hi_ratio chodu z kalibracji  → 2 głosy
                                                                             (bez kalibracji ≥ 3)
                                  er6 ≥ 1,5 × T_multi                                                   → 1 głos
                                  rel ≥ 2                                                               → 1 głos
```

Flagi po potwierdzaniu (punkt 7):

```
ktoś jest          = obecność* lub ruch*
nikogo nie ma      = nie (ktoś jest)
ktoś idzie         = ruch*
więcej niż 1 osoba = ktoś jest i wiele_osób*
idzie więcej niż 1 = ktoś idzie i więcej niż 1 osoba
wzmożony ruch      = ktoś idzie i wzmożony*
```
(`*` = stan po potwierdzaniu)

Jak dobrano progi:

- `T_ACTIVE_E = 4` i `T_PRESENCE_ENERGY = 1,6`: energia ramek w pustej sali to z definicji mediana 1× i mieści się zwykle
  w 0,5–2× ([wykres 2](img/02_doppler.png), pierwsze ~25 s). Ramka aktywna musi wyraźnie wyjść poza ten zakres, a mediana
  z 4 s już przy 1,6× oznacza, że coś się dzieje.
- `T_MOVING_ACTIVE = 0,30`: rozdziela sekundy bez ruchu (af ≈ 0) i z chodzeniem (af 0,4–1,0), patrz [wykres 5](img/05_rozklady_cech.png).
- `T_MULTI_ENERGY = 5,2` i `T_WZM_*`: dobrane na nagraniach krótkich z etykietami i sprawdzone krzyżowo na dwóch długich
  nagraniach (dobór na jednym, test na drugim).

- **Kalibracja z osobą.** Energia jednej idącej osoby względem pustej sali zależy od ustawienia płytek. Przy łączu
  12–13 m (dlugie2, 1605) mediana wynosi ~5×. Przy łączu ~4 m wynosi ~7× (więcej osób: ~15×), a w sali `lezaki` (5 × 4 m) ~14×.
  Krótkie łącze daje silniejszy sygnał, więc szum pustej sali jest niższy, a każda osoba jest blisko linii nadajnik–odbiornik.
  Stały próg 5,2 dobrany przy 12 m zaznaczał więc przy 4 m „więcej niż 1 osoba” w ~¾ sekund chodu jednej osoby.
  Dlatego po kalibracji pustej sali silnik czeka na osobę kalibrującą, która przez 20 s chodzi po sali, i ustawia
  `T_multi = 1,1 × p90` jej energii. Regułę sprawdziłem, symulując 20-sekundowe kalibracje na fragmentach z jedną idącą
  osobą. Trafność (średnia z czułości i swoistości) w sekundach z ruchem:

  | nagranie | próg stały 5,2 | próg z kalibracji |
  |---|---|---|
  | łącze ~4 m (historia z testu na żywo) | 59% | 82% |
  | dlugie2 (12 m) | 68% | 77% |
  | 1605 (12 m) | 56% | 58% |

  Na nagraniu `pokaz` (jedna osoba, sala `lezaki`) fałszywe „więcej niż 1 osoba” spadło z 36/36 do 0/36 sekund po
  kalibracji, a fałszywy „wzmożony ruch” z 8 do 0.

- **Więcej niż 1 osoba bez ruchu – wyłączone.** Opis poniżej dotyczy reguły, która działała na dlugie2, 1605 i ~4 m,
  ale na trzech próbach w jednej sali z 2 grudnia (12 / 9 / 5 m) jedna stojąca osoba zaburzała oba łącza tak samo jak
  dwie (AUC `dev_min_links` 0,30 / – / 0,23; fałszywe „więcej niż 1” przy jednej stojącej osobie w 24% i 65% sekund przy
  9 i 5 m). Przy krótkich, bliskich łączach jedna osoba jest blisko obu. Kod zostaje (`STATIC_MULTI = True` włącza);
  przy długich, rozstawionych łączach z siedzącymi osobami (1605) reguła pomagała: „więcej niż 1” 0,50 → 0,71.
  Energia Dopplera nie widzi stojących ludzi, więc gdy wszyscy się zatrzymają,
  sama energia mówi „jedna osoba albo nikt nie idzie”. Z cech statycznych najspójniej działa **zmiana profilu na najmniej
  zaburzonym łączu** (`dev_min_links`): jedna nieruchoma osoba zaburza głównie łącze, przy którym jest, a kilka osób
  rozproszonych po sali zaburza wszystkie łącza. AUC dla 1 osoby i kilku osób bez ruchu (1 = idealny podział, 0,5 = losowy):

  | cecha | dlugie2 (12 m) | 1605 (12 m) | ~4 m |
  |---|---|---|---|
  | zmiana profilu najmniej zaburzonego łącza | 0,84 | 0,92 | 0,77 |
  | zmiana profilu łącza głównego | 0,61 | 0,60 | 0,74 |
  | drobne drgania w sekundzie (`mi`), energia resztkowa | 0,93–1,00 | 0,33–0,70 | 0,00–0,11 |

  Drobne drgania i energia działają niespójnie: przy 4 m odwrotnie, bo 4 osoby stały w bezruchu. Skala `dev_min_links`
  zależy od ustawienia (mediana dla jednej osoby: 0,1–15), dlatego próg pochodzi z kalibracji z osobą:
  2 × mediana `dev_min_links` podczas jej chodu. Bez kalibracji z osobą ta cecha jest wyłączona. Cecha ma własne
  potwierdzanie (3 s), zanim trafi do flagi. Trafność „więcej niż 1 osoba” w sekundach bez ruchu: 1605 50% → 84%,
  ~4 m 72% → 85% (symulacja na historii z testu na żywo), dlugie2 bez zmiany (tylko 8 + 8 takich sekund). Ograniczenie: przy
  dwóch łączach jedna osoba stojąca między nimi też zaburza oba, więc to „prawdopodobnie więcej niż 1”, a nie liczenie.
- **Wzmożony ruch: szybkie składowe (od 2 grudnia).** Na próbach 12 / 9 / 5 m energia i jej wzrost względem typowego
  ruchu nie odróżniały wzmożonego ruchu od chodu (AUC 0,1–0,75, w różnych próbach odwrotnie), a prędkość f85·λ przy
  wzmożeniu wręcz spadała (energię dominuje pasmo 1–3 Hz). We wszystkich pięciu epizodach rosła natomiast energia
  górnego pasma ≥ 13 Hz – 2–5 s po początku, z ~1× do 3–10× – i opadała 2–4 s po końcu. Względem chodu jednej osoby
  z kalibracji: chód ~1×, wzmożenie 2–3× (AUC 1,00 przy 9 i 5 m; dlugie2 0,96). Głos „szybkie składowe” waży 2, więc
  wystarcza sam; od `hi_ratio` odejmujemy poziom z sekund bez ruchu z ostatnich 2 min, żeby stały szum (próba 12 m)
  nie był wzmożeniem. Symulacja na pięciu nagraniach (wykrycie wszystkich prawdziwych epizodów w każdym wariancie
  poza ostatnim):

  | próg (× chód z kalibracji), potwierdzanie | trafność średnio | fałszywe epizody (5 nagrań) |
  |---|---|---|
  | 1,2×, 3 s | 0,93 | 20 |
  | 1,2×, 4 s | 0,89 | 15 |
  | **1,2×, 5 s** | 0,85 | **8** |
  | 1,5×, 3 s | 0,85 (9 m: 0,59) | 12 |

  Szybkie składowe rosną też z liczbą idących osób (kilka osób spokojnie = więcej energii w każdym paśmie), stąd
  ostrożne potwierdzanie 5 s. Udział górnego pasma w energii („nachylenie widma”, niezależny od liczby osób) rozdzielał
  słabiej (AUC 0,88–0,99).
- **Wzmożony ruch: 2 z 3 cech (do 2 grudnia).** Dawniej wystarczała jedna cecha (energia ≥ 10× **albo** prędkość p90 ≥ 1,8 m/s **albo**
  rel ≥ 2,5). Energia rośnie jednak z liczbą osób, więc kilka osób idących spokojnie dawało alarm. Teraz alarm wymaga
  zgody dwóch z trzech cech: energii ≥ 1,5 × próg „więcej niż 1”, mediany prędkości ≥ chód z kalibracji + 0,15 m/s
  i energii ≥ 2× typowego ruchu z 5 min. Na tych samych danych (dlugie2 i 1605 przez silnik, ~4 m w symulacji):

  | | prawdziwe epizody wykryte | fałszywe epizody | fałszywe sekundy |
  |---|---|---|---|
  | stara reguła | 4 z 4 | 10 (dlugie2 4, 1605 2, 4 m 4) | 74 |
  | 2 z 3, potwierdzanie 3 s | 4 z 4 | 2 (dlugie2 2) | 18 |

  Cena: alarm trwa krócej niż cały epizod (część sekund epizodu nie ma alarmu). Bez kalibracji z osobą reguła „2 z 3”
  nie jest lepsza od starej, bo prędkość i energia jednej osoby nie są znane.

Rozkłady cech i progi pokazuje [walidacja.md](walidacja.md).

![Cechy w czasie](img/04_cechy_dlugie2.png)

*Wykres 4. Cztery cechy decyzji przez całe nagranie dlugie2 (czas danych; oś operatora przesunięta o 14 s). Kreskowane tło
oznacza przedziały, dla których operator nie podał danego stanu. Zmiana profilu (u góry) jest poniżej progu prawie wyłącznie
w pustej sali na początku. Udział ramek aktywnych opada do zera, gdy jedna osoba siedzi i leży (~84–94 s, ~102–110 s). Energia z 6 s przekracza 5,2× w okresach z 2–3 osobami.
Na dole liczba zgodnych cech wzmożenia (bez kalibracji z osobą): 2–3 w obu epizodach wzmożonego ruchu (~128–148 s,
w drugim ~176–190 s dopiero od ~183 s), ale też w kilku chwilach energicznego ruchu kilku osób poza nimi.*

## 7. Potwierdzanie (debounce)

Pojedyncza sekunda może być błędna (impuls, chwilowe zakłócenie). Stan flagi zmienia się dopiero wtedy, gdy surowy wynik
utrzyma się przez **N kolejnych sekund** (`rt_engine.Debounce`). Osobne N obowiązuje dla włączenia i wyłączenia.
Wartości są w [`debounce.json`](../debounce.json):

| wynik | włącz | wyłącz | uzasadnienie |
|---|---|---|---|
| obecność | 2 s | 6 s | nieruchoma osoba daje krótkie przerwy w obecności; wyłączenie musi być ostrożne |
| ruch | 2 s | 2 s | ruch ma wyraźny sygnał |
| więcej osób | 3 s | 10 s | energia kilku osób faluje (ktoś przystaje); 10 s usuwa migotanie |
| wzmożony ruch | 5 s | 2 s | włączenie ostrożne, bo krótki zryw to jeszcze nie bieg (cecha „szybkie składowe” jest czuła) |
| więcej osób bez ruchu (cecha) | 3 s | 3 s | osobno, zanim trafi do „więcej osób” (cecha wyłączona, `STATIC_MULTI`) |
| anomalia | 3 s | 6 s | poza zdarzeniami jednorazowymi (skok kanału, zmiana otoczenia, brak pakietów), które działają od razu |

Reguła doboru: N = najdłuższy chwilowy błąd w krótkich nagraniach z etykietami + 1. Następnie korekta na długich nagraniach
z osią czasu: `wiele_osob.off` z 2 na 10 i `wzmozony.on` z 2 na 4, a po zmianie reguły wzmożonego ruchu na „2 z 3”
z 4 na 3 (krótsze, zgodne zrywy muszą wystarczyć, bo zgoda dwóch cech jest rzadsza niż jednej). Po zmianie na cechę
„szybkie składowe” `wzmozony.on` z 3 na 5: na pięciu nagraniach z osią czasu fałszywe epizody 20 → 8, wszystkie
prawdziwe nadal wykryte (alarm zaczyna się ~8 s po początku epizodu).

![Potwierdzanie](img/07_potwierdzanie.png)

*Wykres 7. Nagranie 1605: surowy wynik (szary) i potwierdzona flaga (niebieski). Flaga ruchu idzie za surowym wynikiem
z 1–2 s opóźnienia. Flaga więcej osób skleja krótkie epizody (np. ~15–18 s) i nie migocze w przerwach krótszych niż 10 s.
Wiersz obecności pokazuje, jak włączenie po 2 s i wyłączenie po 6 s skleja przerwy. W tym nagraniu nie było jednak
kalibracji pustej sali, więc obecność świeci także wtedy, gdy według operatora sala była pusta (~56–95 s). To znane
ograniczenie, opisane w [walidacji](walidacja.md#3-porównanie-z-osią-czasu-operatora).*

## 8. Zdarzenia: wejścia i wyjścia

**Wejście** (`detect_entry`, `Engine._entries`):

- Ramki z ostatnich 25 s dzielimy na przedziały po 0,5 s. Dla każdego liczymy udział ramek aktywnych.
- Przedział jest **cichy**, gdy udział < 0,15, a **aktywny**, gdy ≥ 0,5. Pojedyncza dziura w ruchu jest domykana.
- Wejście to ≥ 1,5 s ciszy, a potem ≥ 3 s ruchu.
- Zdarzenie dotyczy więcej niż jednej osoby, gdy mediana energii po wejściu wynosi ≥ 5,2× albo w tym czasie wystąpiły
  ≥ 2 skoki kanału (drzwi). Gdy w ciągu 15 s okaże się, że osób jest więcej, zdarzenie jest korygowane.
- **Weszła jedna osoba / weszło więcej** zgłaszamy tylko wtedy, gdy przed epizodem sala była pusta: ≥ 75% sekund
  z `[t−5 s, t−0,5 s]` oznaczonych jako pusto/niepewne. Każde inne przejście z ciszy w ruch to **ruch po bezruchu**.
  Przy osobach w sali z dwóch łączy nie da się wiarygodnie odróżnić wejścia od wyjścia ani od wstania z krzesła.
  Sprawdzaliśmy zmianę profilu przed i po epizodzie: kierunek był zły mniej więcej co trzeci raz.

**Wszyscy wyszli:** obecność zgasła, a ostatni ruch był najwyżej 20 s wcześniej.

![Wejścia](img/08_wejscia.png)

*Wykres 8. Pierwsze 140 s nagrania dlugie2 na osi 0,5 s. Po ~19 s ciszy pierwszy epizod ruchu daje zdarzenie
„weszło więcej niż jedna osoba” (operator: wejście 3 osób). Kolejne przejścia z ciszy w ruch przy osobach w sali są
zgłaszane jako „ruch po bezruchu”.*

## 9. Anomalie

Sprawdzane co sekundę (`Engine._anomalies`), potwierdzane jak flagi (3/6 s):

| klucz | warunek | typowa przyczyna |
|---|---|---|
| `spadek_pakietow` | pakietów/s na łączu głównym < 60% typowej liczby z podstawy | zakłócenia, przeciążenie, odsunięty nadajnik |
| `brak_pakietow_<łącze>` | łącze pomocnicze milczy > 5 s | odłączony odbiornik |
| brak pakietów na łączu głównym | > 2 s bez pakietu (zgłaszane od razu, `mode` się nie zmienia) | odłączony RX1 albo nadajnik |
| `rssi_podstawa` | RSSI łącza głównego różni się od podstawy o ≥ 3 dB | ktoś przy antenie, przestawiona płytka |
| `rssi_nagla` | RSSI różni się o ≥ 4 dB od mediany z ostatniej minuty | nagłe zasłonięcie |
| `obcy_nadawcy` | > 30% pakietów z ostatnich 5 s od nadawców spoza łączy | inne sieci na kanale |
| `skok_kanalu` | skokowa zmiana profilu (korelacja 1,25 s przed i po) > 10× p99 podstawy, bez ruchu | drzwi, przestawienie przedmiotu |
| `duza_zmiana_kanalu` | `dev > 100` bez ruchu | ktoś tuż przy antenie, przestawione urządzenie |
| `ruch_poza_lacze_<łącze>` | łącze pomocnicze widzi zmienność > 2× podstawy, a główne nie widzi ruchu | ruch poza strefą łącza głównego |
| `zmiana_otoczenia` | 180 s obecności bez ruchu, więc podstawa jest przestawiana | trwała zmiana otoczenia |

## 10. Mapa stref (esp_workshop)

Mapa stref w kamerze K7 to kod `esp_workshop/tools/live_map.py` (klasa `Live`), wywoływany bez zmian przez `zones.py`
i `pokaz.py`:

- **RTI (radio tomographic imaging):** dla każdego łącza liczony jest wynik zaburzenia względem pustej sali
  (z-score przesunięcia średniej i zmienności amplitudy w oknie 2 s). Łącze zaburzone „zapala” elipsę Fresnela
  wokół linii nadajnik–odbiornik. Suma elips daje heatmapę sali.
- **Model stref:** las losowy (`train_zones.py`, scikit-learn) na cechach wszystkich łączy, uczony na `lezaki2`–`lezaki4`.
  Wskazuje jedną z 6 stref A1–C2 albo „pusto”. Wynik jest wygładzany w czasie.
- Podstawa pustej sali pochodzi z nagrania `pusty` tej samej sesji albo z pierwszych sekund nagrania
  (`zones.baseline_from_rows`, ta sama matematyka co `Live.calibrate_live`).
- **W pokazie** (`pokaz.py`) klatki są liczone co 0,12 s z kroczącego okna 2 s. Wynik każdego łącza to mediana
  z 3 ostatnich klatek, więc pojedyncza szpilka nie zapala mapy.
- **W panelu** strefa świeci tylko wtedy, gdy:
  - mapa przekracza próg aktywacji (zapala się powyżej 4,5, gaśnie po 2 s poniżej 3,6; szum pustej sali sięga ~3,3);
  - heatmapa świeci w tej strefie (średnio ≥ 60% maksimum);
  - zmiana strefy utrzymała się chwilę: 0,25 s dla strefy sąsiedniej, 1,5 s dla odległej.

  Wartości dobrano na nagraniu pokazowym, porównując strefę po filtrach z pozycją osoby odczytaną z filmu.
  Klatka opisuje ostatnie 2 s, więc panel pokazuje ją 0,75 s wcześniej względem filmu (kompensacja opóźnienia okna).

  Dzięki temu nie ma jednoklatkowych „skoków” na drugi koniec sali (szczegóły: [panel.md](moduly/panel.md#strona-webpanelhtml)).

Trafność modelu na nagraniach spoza treningu podaje [walidacja.md](walidacja.md#5-mapa-stref).

## 11. Opóźnienia

| element | opóźnienie |
|---|---|
| ramki Dopplera z `[t−2, t−1]` | 1–2 s |
| okno cechy (4 s / 6 s) | do połowy okna, zanim mediana się przestawi |
| potwierdzanie | 2–4 s przy włączeniu, 2–10 s przy wyłączeniu |
| razem: „ktoś idzie” po rozpoczęciu chodzenia | zwykle 3–5 s |
