# Kalibracja potwierdzania flag

Sesje: 20261201_1305, 20261201_1318, 20261201_1341, sala1 (bez `sala1/pusty` – w pobliżu były 2 osoby). Pominięte pierwsze 2 s każdego nagrania (opóźnienie Dopplera po zmianie aktywności).

**Chwilowy błąd** = seria błędnych surowych wyników otoczona poprawnymi w obrębie jednego nagrania. **Systematyczny** = trwa do końca nagrania (debounce go nie usunie).

| grupa flag | chwilowe fałszywe alarmy [s] | chwilowe zaniki [s] | systematyczne (FA / zanik) [s] | N włącz | N wyłącz |
|---|---|---|---|---|---|
| obecnosc | – | [1, 1, 1, 2, 2, 4, 4, 4, 16] | – / [1, 1, 2, 3, 8, 9] | 2 | 6 |
| ruch | [1] | – | – / [1, 7] | 2 | 2 |
| wiele_osob | [2] | – | – / – | 3 | 2 |
| wzmozony | (brak etykiet – jak ruch) | | | 2 | 2 |
| anomalia | (brak etykiet – najdłuższe z powyższych) | | | 3 | 6 |

## Odsetek błędnych sekund: surowo vs po potwierdzaniu

| grupa flag | sekund | błędne surowo | błędne po potwierdzeniu |
|---|---|---|---|
| obecnosc | 322 | 52 (16%) | 27 (8%) |
| ruch | 298 | 9 (3%) | 10 (3%) |
| wiele_osob | 298 | 2 (1%) | 0 (0%) |

Potwierdzone błędy, które zostają, to głównie błędy systematyczne (cały fragment nagrania) oraz opóźnienie przy prawdziwej zmianie stanu (flaga zmienia się N sekund po fakcie).
