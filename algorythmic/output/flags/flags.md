# Flagi opisowe nagrań

_Wygenerowane przez `algorythmic/flags.py`. ✔ = flaga ustawiona. W nawiasie pewność._

| nagranie | etykieta | nikogo_nie_ma | ktos_jest | wiecej_niz_jedna_osoba | ktos_idzie | idzie_wiecej_niz_jedna | weszla_jedna_osoba | weszlo_wiecej_niz_jedna | oddech | puls |
|---|---|---|---|---|---|---|---|---|---|---|
| A:1305/pusty | pusty | ✔ (w) | · (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | brak | brak |
| A:1305/stoi | stoi | · (w) | ✔ (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | wysoki | standardowy |
| A:1305/siedzi | siedzi | · (w) | ✔ (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | standardowy | brak (nie wykryto) |
| A:1305/chodzi | chodzi | · (w) | ✔ (w) | · (ś) | · (ś) | · (w) | · (w) | · (w) | brak (nie wykryto) | standardowy |
| A:1305/tetno | tetno | · (w) | ✔ (w) | · (ś) | ✔ (ś) | · (ś) | ✔ (n) | · (ś) | nieoznaczalny (ruch) | nieoznaczalny (ruch) |
| A:1305/dwie | dwie | · (w) | ✔ (w) | ✔ (n) | ✔ (w) | ✔ (n) | · (w) | · (w) | nieoznaczalny (ruch) | nieoznaczalny (ruch) |
| A:1305/trzy | trzy | · (w) | ✔ (w) | ✔ (ś) | ✔ (w) | ✔ (ś) | · (w) | · (w) | nieoznaczalny (ruch) | nieoznaczalny (ruch) |
| A:1314/pusty | pusty | ✔ (w) | · (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | brak | brak |
| B:1318/pusty | pusty | ✔ (w) | · (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | brak | brak |
| B:1318/stoi | stoi | · (w) | ✔ (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | standardowy | standardowy |
| B:1318/siedzi | siedzi | · (w) | ✔ (w) | · (ś) | · (ś) | · (w) | · (w) | · (w) | standardowy | standardowy |
| B:1318/chodzi | chodzi | · (w) | ✔ (w) | · (n) | ✔ (w) | · (n) | · (w) | · (w) | nieoznaczalny (ruch) | nieoznaczalny (ruch) |
| B:1318/tetno | tetno | · (w) | ✔ (w) | · (ś) | · (ś) | · (w) | · (w) | · (w) | niski | brak (nie wykryto) |
| B:1318/dwie | dwie | · (w) | ✔ (w) | ✔ (ś) | ✔ (w) | ✔ (ś) | · (w) | · (w) | nieoznaczalny (ruch) | nieoznaczalny (ruch) |
| B:1318/trzy | trzy | · (w) | ✔ (w) | ✔ (ś) | ✔ (w) | ✔ (ś) | · (w) | · (w) | nieoznaczalny (ruch) | nieoznaczalny (ruch) |
| B:1318/wchodzi | wchodzi | · (w) | ✔ (w) | ✔ (n) | ✔ (w) | ✔ (n) | · (n) | ✔ (ś) | nieoznaczalny (ruch) | nieoznaczalny (ruch) |
| B:1341/pusty | pusty | ✔ (w) | · (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | brak | brak |
| B:1341/siedzi | siedzi | · (w) | ✔ (w) | · (ś) | · (w) | · (w) | · (w) | · (w) | brak (nie wykryto) | brak (nie wykryto) |

## Zgodność z etykietami folderów

| flaga | trafne | z | trafność |
|---|---|---|---|
| nikogo_nie_ma | 18 | 18 | 1.0 |
| ktos_jest | 18 | 18 | 1.0 |
| wiecej_niz_jedna_osoba | 18 | 18 | 1.0 |
| ktos_idzie | 16 | 18 | 0.89 |
| idzie_wiecej_niz_jedna | 16 | 18 | 0.89 |
| weszla_jedna_osoba | 17 | 18 | 0.94 |
| weszlo_wiecej_niz_jedna | 18 | 18 | 1.0 |
| oddech | 7 | 10 | 0.7 |
| puls | 7 | 10 | 0.7 |

Niezgodności:

* A:1305/stoi: `oddech` oczekiwane **standardowy**, wyszło **wysoki**
* A:1305/siedzi: `puls` oczekiwane **standardowy**, wyszło **brak (nie wykryto)**
* A:1305/chodzi: `ktos_idzie` oczekiwane **1**, wyszło **0**
* A:1305/tetno: `ktos_idzie` oczekiwane **0**, wyszło **1**
* A:1305/tetno: `weszla_jedna_osoba` oczekiwane **0**, wyszło **1**
* A:1305/trzy: `idzie_wiecej_niz_jedna` oczekiwane **0**, wyszło **1**
* B:1318/tetno: `oddech` oczekiwane **wysoki**, wyszło **niski**
* B:1318/tetno: `puls` oczekiwane **wysoki**, wyszło **brak (nie wykryto)**
* B:1318/trzy: `idzie_wiecej_niz_jedna` oczekiwane **0**, wyszło **1**
* B:1341/siedzi: `oddech` oczekiwane **standardowy**, wyszło **brak (nie wykryto)**
* B:1341/siedzi: `puls` oczekiwane **standardowy**, wyszło **brak (nie wykryto)**

## Szczegóły

### A:1305/pusty (pusty)

Pliki: `20261201_1305/pusty/pusty_osoba1_01_rx1.csv`, `20261201_1305/pusty/pusty_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 4.98 s; # ruch, + epizod, . cisza): `.........`

* **nikogo_nie_ma** = 1 (wysoka): zmiana profilu 2.49× (próg 6.0), aktywne ramki 0, energia 0.78×; głosy 0/4
* **ktos_jest** = 0 (wysoka): zmiana profilu 2.49× (próg 6.0), aktywne ramki 0, energia 0.78×; głosy 0/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 0.78× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 0; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 0.78× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = brak (wysoka): nikogo nie ma
* **puls** = brak (wysoka): nikogo nie ma
* **anomalie**: brak

### A:1305/stoi (stoi)

Pliki: `20261201_1305/stoi/stoi_osoba1_01_rx1.csv`, `20261201_1305/stoi/stoi_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `..................`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 46.61× (próg 6.0), aktywne ramki 0, energia 0.98×; głosy 2/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 46.61× (próg 6.0), aktywne ramki 0, energia 0.98×; głosy 2/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 0.98× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 0; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 0.98× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = wysoki (niska): 28.2/min z STA→rx2 (pik 1.39× pustego, widmo/autokorelacja zgodne=False); rozdzielczość 10 s ≈ ±6/min
* **puls** = standardowy (niska): 64.0/min z STA→rx2 (pik 2.29× pustego); tętno z CSI 2.4 GHz w 10 s jest na granicy wykrywalności
* **anomalie**: brak

### A:1305/siedzi (siedzi)

Pliki: `20261201_1305/siedzi/siedzi_osoba1_01_rx1.csv`, `20261201_1305/siedzi/siedzi_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `..................`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 35.53× (próg 6.0), aktywne ramki 0, energia 0.98×; głosy 1/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 35.53× (próg 6.0), aktywne ramki 0, energia 0.98×; głosy 1/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 0.98× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 0; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 0.98× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = standardowy (średnia): 10.5/min z STA→rx2 (pik 2.63× pustego, widmo/autokorelacja zgodne=True); rozdzielczość 10 s ≈ ±6/min
* **puls** = brak (nie wykryto) (niska): pik w paśmie tętna 0.91× pustego pokoju
* **anomalie**: brak

### A:1305/chodzi (chodzi)

Pliki: `20261201_1305/chodzi/chodzi_osoba1_01_rx1.csv`, `20261201_1305/chodzi/chodzi_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `...............#+.`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 21.56× (próg 6.0), aktywne ramki 0.06, energia 2.13×; głosy 3/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 21.56× (próg 6.0), aktywne ramki 0.06, energia 2.13×; głosy 3/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 2.13× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 1; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (średnia): udział aktywnych ramek Dopplera 0.06 (próg 0.3), prędkość ścieżki p90 0.88 m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 2.13× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = brak (nie wykryto) (niska): najlepszy pik oddechowy tylko 0.33× poziomu pustego pokoju
* **puls** = standardowy (niska): 65.0/min z STA→rx2 (pik 3.51× pustego); tętno z CSI 2.4 GHz w 10 s jest na granicy wykrywalności
* **anomalie**: brak

### A:1305/tetno (tetno)

Pliki: `20261201_1305/tetno/skacze_osoba1_01_rx1.csv`, `20261201_1305/tetno/skacze_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `#+....##+#+##....#`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 129.99× (próg 6.0), aktywne ramki 0.34, energia 3.81×; głosy 4/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 129.99× (próg 6.0), aktywne ramki 0.34, energia 3.81×; głosy 4/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 3.81× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 3; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 1 (średnia): udział aktywnych ramek Dopplera 0.34 (próg 0.3), prędkość ścieżki p90 2.27 m/s
* **idzie_wiecej_niz_jedna** = 0 (średnia): ruch=1 i energia ruchu 3.81× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 1 (niska): cisza, potem trwały ruch od 3.6 s (energia po 4.5×, zmiany kanału []); wszystkie skokowe zmiany kanału (drzwi?): [3.39] s
* **weszlo_wiecej_niz_jedna** = 0 (średnia): cisza, potem trwały ruch od 3.6 s (energia po 4.5×, zmiany kanału []); wszystkie skokowe zmiany kanału (drzwi?): [3.39] s
* **oddech** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo oddechowe
* **puls** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo tętna
* **anomalie**: RSSI zmienione o -5.1 dB względem pustego pokoju – zasłonięta linia widzenia albo ktoś/coś blisko anteny; bardzo szybki ruch (ścieżka p90 2.27 m/s) bez oznak kilku osób – intensywny ruch w miejscu (np. podskoki, ćwiczenia); metadane: nazwa pliku (skacze) ≠ nazwa folderu (tetno)

### A:1305/dwie (dwie)

Pliki: `20261201_1305/dwie/biega_osoba1_01_rx1.csv`, `20261201_1305/dwie/biega_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `#######++.########`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 10.42× (próg 6.0), aktywne ramki 0.82, energia 5.85×; głosy 4/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 10.42× (próg 6.0), aktywne ramki 0.82, energia 5.85×; głosy 4/4
* **wiecej_niz_jedna_osoba** = 1 (niska): energia ruchu 5.85× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 3; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 1 (wysoka): udział aktywnych ramek Dopplera 0.82 (próg 0.3), prędkość ścieżki p90 1.67 m/s
* **idzie_wiecej_niz_jedna** = 1 (niska): ruch=1 i energia ruchu 5.85× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo oddechowe
* **puls** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo tętna
* **anomalie**: metadane: nazwa pliku (biega) ≠ nazwa folderu (dwie)

### A:1305/trzy (trzy)

Pliki: `20261201_1305/trzy/macha_osoba1_01_rx1.csv`, `20261201_1305/trzy/macha_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `######++##########`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 24.43× (próg 6.0), aktywne ramki 0.89, energia 8.94×; głosy 4/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 24.43× (próg 6.0), aktywne ramki 0.89, energia 8.94×; głosy 4/4
* **wiecej_niz_jedna_osoba** = 1 (średnia): energia ruchu 8.94× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 3; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 1 (wysoka): udział aktywnych ramek Dopplera 0.89 (próg 0.3), prędkość ścieżki p90 1.67 m/s
* **idzie_wiecej_niz_jedna** = 1 (średnia): ruch=1 i energia ruchu 8.94× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo oddechowe
* **puls** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo tętna
* **anomalie**: RSSI zmienione o -3.7 dB względem pustego pokoju – zasłonięta linia widzenia albo ktoś/coś blisko anteny; metadane: nazwa pliku (macha) ≠ nazwa folderu (trzy)

### A:1314/pusty (pusty)

Pliki: `20261201_1314/pusty/pusty_osoba1_01_rx1.csv`, `20261201_1314/pusty/pusty_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 4.99 s; # ruch, + epizod, . cisza): `.........`

* **nikogo_nie_ma** = 1 (wysoka): zmiana profilu 3.24× (próg 6.0), aktywne ramki 0, energia 0.92×; głosy 0/4
* **ktos_jest** = 0 (wysoka): zmiana profilu 3.24× (próg 6.0), aktywne ramki 0, energia 0.92×; głosy 0/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 0.92× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 0; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 0.92× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = brak (wysoka): nikogo nie ma
* **puls** = brak (wysoka): nikogo nie ma
* **anomalie**: brak

### B:1318/pusty (pusty)

Pliki: `20261201_1318/pusty/pusty_osoba1_01_rx1.csv`, `20261201_1318/pusty/pusty_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 4.97 s; # ruch, + epizod, . cisza): `.........`

* **nikogo_nie_ma** = 1 (wysoka): zmiana profilu 1.98× (próg 6.0), aktywne ramki 0, energia 0.94×; głosy 1/4
* **ktos_jest** = 0 (wysoka): zmiana profilu 1.98× (próg 6.0), aktywne ramki 0, energia 0.94×; głosy 1/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 0.94× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 0; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 0.94× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = brak (wysoka): nikogo nie ma
* **puls** = brak (wysoka): nikogo nie ma
* **anomalie**: brak

### B:1318/stoi (stoi)

Pliki: `20261201_1318/stoi/stoi_osoba1_01_rx1.csv`, `20261201_1318/stoi/stoi_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.61 s; # ruch, + epizod, . cisza): `.................#`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 48.01× (próg 6.0), aktywne ramki 0, energia 1.7×; głosy 3/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 48.01× (próg 6.0), aktywne ramki 0, energia 1.7×; głosy 3/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 1.7× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 1; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 1.7× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = standardowy (średnia): 10.0/min z STA→rx1 (pik 2.89× pustego, widmo/autokorelacja zgodne=True); rozdzielczość 10 s ≈ ±6/min
* **puls** = standardowy (niska): 63.0/min z STA→rx1 (pik 1.5× pustego); tętno z CSI 2.4 GHz w 10 s jest na granicy wykrywalności
* **anomalie**: brak

### B:1318/siedzi (siedzi)

Pliki: `20261201_1318/siedzi/siedzi_osoba1_01_rx1.csv`, `20261201_1318/siedzi/siedzi_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.61 s; # ruch, + epizod, . cisza): `...#..............`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 194.86× (próg 6.0), aktywne ramki 0.06, energia 2.11×; głosy 3/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 194.86× (próg 6.0), aktywne ramki 0.06, energia 2.11×; głosy 3/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 2.11× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 1; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (średnia): udział aktywnych ramek Dopplera 0.06 (próg 0.3), prędkość ścieżki p90 1.15 m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 2.11× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = standardowy (średnia): 19.3/min z STA→rx1 (pik 2.52× pustego, widmo/autokorelacja zgodne=True); rozdzielczość 10 s ≈ ±6/min
* **puls** = standardowy (niska): 68.0/min z STA→rx1 (pik 3.5× pustego); tętno z CSI 2.4 GHz w 10 s jest na granicy wykrywalności
* **anomalie**: utrata pakietów: 34.1/s zamiast 50/s; przerwa w odbiorze 0.41 s; RSSI zmienione o -3.9 dB względem pustego pokoju – zasłonięta linia widzenia albo ktoś/coś blisko anteny; bardzo duża trwała zmiana kanału (194.86× poziomu pustego) bez ruchu – osoba tuż przy antenie lub przestawione urządzenie/meble

### B:1318/chodzi (chodzi)

Pliki: `20261201_1318/chodzi/chodzi_osoba1_01_rx1.csv`, `20261201_1318/chodzi/chodzi_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `###..########+#+.`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 67.99× (próg 6.0), aktywne ramki 0.66, energia 4.74×; głosy 4/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 67.99× (próg 6.0), aktywne ramki 0.66, energia 4.74×; głosy 4/4
* **wiecej_niz_jedna_osoba** = 0 (niska): energia ruchu 4.74× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 2; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 1 (wysoka): udział aktywnych ramek Dopplera 0.66 (próg 0.3), prędkość ścieżki p90 1.52 m/s
* **idzie_wiecej_niz_jedna** = 0 (niska): ruch=1 i energia ruchu 4.74× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [7.76] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [7.76] s
* **oddech** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo oddechowe
* **puls** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo tętna
* **anomalie**: brak

### B:1318/tetno (tetno)

Pliki: `20261201_1318/tetno/skacze_osoba1_01_rx1.csv`, `20261201_1318/tetno/skacze_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `+.##..............`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 229.44× (próg 6.0), aktywne ramki 0.14, energia 1.87×; głosy 3/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 229.44× (próg 6.0), aktywne ramki 0.14, energia 1.87×; głosy 3/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 1.87× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 2; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (średnia): udział aktywnych ramek Dopplera 0.14 (próg 0.3), prędkość ścieżki p90 1.32 m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 1.87× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [2.88, 4.38] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [2.88, 4.38] s
* **oddech** = niski (niska): 6.3/min z TX2→rx1 (pik 2.36× pustego, widmo/autokorelacja zgodne=False); rozdzielczość 10 s ≈ ±6/min
* **puls** = brak (nie wykryto) (niska): pik w paśmie tętna 0.76× pustego pokoju
* **anomalie**: bardzo duża trwała zmiana kanału (229.44× poziomu pustego) bez ruchu – osoba tuż przy antenie lub przestawione urządzenie/meble; skokowa zmiana kanału bez ruchu w [2.88, 4.38] s (drzwi? przestawienie?); metadane: nazwa pliku (skacze) ≠ nazwa folderu (tetno)

### B:1318/dwie (dwie)

Pliki: `20261201_1318/dwie/macha_osoba1_01_rx1.csv`, `20261201_1318/dwie/macha_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `##################`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 134.21× (próg 6.0), aktywne ramki 0.99, energia 9.81×; głosy 4/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 134.21× (próg 6.0), aktywne ramki 0.99, energia 9.81×; głosy 4/4
* **wiecej_niz_jedna_osoba** = 1 (średnia): energia ruchu 9.81× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 4; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 1 (wysoka): udział aktywnych ramek Dopplera 0.99 (próg 0.3), prędkość ścieżki p90 1.58 m/s
* **idzie_wiecej_niz_jedna** = 1 (średnia): ruch=1 i energia ruchu 9.81× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [2.45, 4.45, 6.05] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [2.45, 4.45, 6.05] s
* **oddech** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo oddechowe
* **puls** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo tętna
* **anomalie**: metadane: nazwa pliku (macha) ≠ nazwa folderu (dwie)

### B:1318/trzy (trzy)

Pliki: `20261201_1318/trzy/przysiady_osoba1_01_rx1.csv`, `20261201_1318/trzy/przysiady_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `###+.+###########`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 150.02× (próg 6.0), aktywne ramki 0.78, energia 7.06×; głosy 4/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 150.02× (próg 6.0), aktywne ramki 0.78, energia 7.06×; głosy 4/4
* **wiecej_niz_jedna_osoba** = 1 (średnia): energia ruchu 7.06× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 4; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 1 (wysoka): udział aktywnych ramek Dopplera 0.78 (próg 0.3), prędkość ścieżki p90 1.21 m/s
* **idzie_wiecej_niz_jedna** = 1 (średnia): ruch=1 i energia ruchu 7.06× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [3.35, 5.85] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [3.35, 5.85] s
* **oddech** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo oddechowe
* **puls** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo tętna
* **anomalie**: metadane: nazwa pliku (przysiady) ≠ nazwa folderu (trzy)

### B:1318/wchodzi (wchodzi)

Pliki: `20261201_1318/wchodzi/biega_osoba1_01_rx1.csv`, `20261201_1318/wchodzi/biega_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `...+##############`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 110.56× (próg 6.0), aktywne ramki 0.75, energia 5.6×; głosy 4/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 110.56× (próg 6.0), aktywne ramki 0.75, energia 5.6×; głosy 4/4
* **wiecej_niz_jedna_osoba** = 1 (niska): energia ruchu 5.6× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 2; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 1 (wysoka): udział aktywnych ramek Dopplera 0.75 (próg 0.3), prędkość ścieżki p90 1.21 m/s
* **idzie_wiecej_niz_jedna** = 1 (niska): ruch=1 i energia ruchu 5.6× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (niska): cisza, potem trwały ruch od 2.1 s (energia po 5.94×, zmiany kanału [4.66, 6.86]); wszystkie skokowe zmiany kanału (drzwi?): [4.66, 6.86] s
* **weszlo_wiecej_niz_jedna** = 1 (średnia): cisza, potem trwały ruch od 2.1 s (energia po 5.94×, zmiany kanału [4.66, 6.86]); wszystkie skokowe zmiany kanału (drzwi?): [4.66, 6.86] s
* **oddech** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo oddechowe
* **puls** = nieoznaczalny (ruch) (wysoka): ruch zagłusza pasmo tętna
* **anomalie**: metadane: nazwa pliku (biega) ≠ nazwa folderu (wchodzi)

### B:1341/pusty (pusty)

Pliki: `20261201_1341/pusty/pusty_osoba1_01_rx1.csv`, `20261201_1341/pusty/pusty_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 4.99 s; # ruch, + epizod, . cisza): `.........`

* **nikogo_nie_ma** = 1 (wysoka): zmiana profilu 1.56× (próg 6.0), aktywne ramki 0, energia 0.78×; głosy 0/4
* **ktos_jest** = 0 (wysoka): zmiana profilu 1.56× (próg 6.0), aktywne ramki 0, energia 0.78×; głosy 0/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 0.78× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 0; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 0.78× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = brak (wysoka): nikogo nie ma
* **puls** = brak (wysoka): nikogo nie ma
* **anomalie**: brak

### B:1341/siedzi (siedzi)

Pliki: `20261201_1341/siedzi/siedzi_osoba1_01_rx1.csv`, `20261201_1341/siedzi/siedzi_osoba1_01_rx2.csv`  
Oś aktywności (co 0.5 s od 0.6 s; # ruch, + epizod, . cisza): `.................`

* **nikogo_nie_ma** = 0 (wysoka): zmiana profilu 41.66× (próg 6.0), aktywne ramki 0, energia 0.79×; głosy 2/4
* **ktos_jest** = 1 (wysoka): zmiana profilu 41.66× (próg 6.0), aktywne ramki 0, energia 0.79×; głosy 2/4
* **wiecej_niz_jedna_osoba** = 0 (średnia): energia ruchu 0.79× pustego (próg 5.2; 1 osoba w ruchu dawała 2–5×), wymiar podprzestrzeni 0; osoby nieruchome obok idącej nie zawsze są widoczne
* **ktos_idzie** = 0 (wysoka): udział aktywnych ramek Dopplera 0 (próg 0.3), prędkość ścieżki p90 None m/s
* **idzie_wiecej_niz_jedna** = 0 (wysoka): ruch=0 i energia ruchu 0.79× (próg 5.2); metoda nie odróżnia 2 idących od 1 idącej + osób poruszających się w miejscu
* **weszla_jedna_osoba** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **weszlo_wiecej_niz_jedna** = 0 (wysoka): brak przejścia cisza→trwały ruch; wszystkie skokowe zmiany kanału (drzwi?): [] s
* **oddech** = brak (nie wykryto) (niska): najlepszy pik oddechowy tylko 0.96× poziomu pustego pokoju
* **puls** = brak (nie wykryto) (niska): pik w paśmie tętna 0.58× pustego pokoju
* **anomalie**: brak
