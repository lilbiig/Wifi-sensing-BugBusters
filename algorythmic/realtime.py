#!/usr/bin/env python3
"""Flagi CSI w czasie rzeczywistym (strumień z esp_workshop) albo z zadanego pliku.

  # na żywo: odbiera strumień UDP z `esp_workshop/esp.sh stream` (RX1 -> :5001, RX2 -> :5002),
  # kalibruje pustą salę (domyślnie 20 s), potem wykrywa; Ctrl+C kończy.
  # Wszystko naraz (uruchomienie esp_workshop + estetyczny podgląd): .venv/bin/python scan.py
  .venv/bin/python realtime.py live
  .venv/bin/python realtime.py live --udp-ports RX1=6001,RX2=6002 --calib-s 30
  .venv/bin/python realtime.py live --baseline state/baseline.json        # bez ponownej kalibracji
  # po kalibracji pustej sali: osoba kalibrująca wchodzi, naciska Enter (albo przycisk w panelu) i chodzi
  # przez --walk-s s (domyślnie 20; 0 = bez tej części) – z tego progi "więcej niż 1 osoba" i "wzmożony ruch"

  # z pliku jako strumień (1 = tempo rzeczywiste, 0 = bez czekania)
  .venv/bin/python realtime.py replay nagranie.csv --speed 0 --changes-only

  # raport zmian flag z pliku -> output/<nazwa>_raport.txt
  .venv/bin/python realtime.py report nagranie.csv --calib-s 20
"""
import argparse
import json
import os
import select
import signal as sig
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rt_engine as E  # noqa: E402
from rt_sources import ReplaySource, UdpSource, parse_ports  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
TTY = sys.stdout.isatty()
B, G, Y, R, D, N = ("\033[1m", "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m") if TTY else ("",) * 6
STATE_FLAGS = ["nikogo_nie_ma", "ktos_jest", "wiecej_niz_jedna_osoba", "ktos_idzie", "idzie_wiecej_niz_jedna",
               "wzmozony_ruch"]
NAMES = {"nikogo_nie_ma": "nikogo nie ma", "ktos_jest": "ktoś jest", "wiecej_niz_jedna_osoba": "więcej niż jedna osoba",
         "ktos_idzie": "ktoś idzie", "idzie_wiecej_niz_jedna": "idzie więcej niż jedna osoba",
         "wzmozony_ruch": "wzmożony ruch", "weszla_jedna_osoba": "weszła jedna osoba",
         "weszlo_wiecej_niz_jedna": "weszło więcej niż jedna osoba", "wszyscy_wyszli": "wszyscy wyszli",
         "ruch_po_bezruchu": "ruch po bezruchu – ktoś wstał, wszedł albo wyszedł"}
WARMUP = ("identyfikacja łączy", "kalibracja")


def clock(t):
    return E.datetime.fromtimestamp(t).strftime("%H:%M:%S")


def elapsed(t, t0):
    d = max(0, int(round(t - t0)))
    return f"{d // 3600:d}:{d % 3600 // 60:02d}:{d % 60:02d}" if d >= 3600 else f"{d // 60:02d}:{d % 60:02d}"


class Printer:
    """Wypisuje na konsolę co sekundę (albo tylko zmiany) i zbiera wpisy raportu zmian flag."""

    def __init__(self, changes_only=False, quiet=False, log=None):
        self.changes_only, self.quiet = changes_only, quiet
        self.log = open(log, "a") if log else None
        self.t0, self.prev, self.lines, self.dur = None, {}, [], Counter()

    def line(self, t, text):
        self.lines.append(f"{clock(t)}  czas {elapsed(t, self.t0)}  {text}")
        if self.quiet:
            return
        print(f"{clock(t)}  {text}", flush=True)

    def __call__(self, out):
        t = out["t"]
        self.t0 = t if self.t0 is None else self.t0
        if self.log:
            self.log.write(json.dumps(out, ensure_ascii=False, default=str) + "\n")
        mode = out.get("mode") or ""
        if mode.split(",")[0] != self.prev.get("mode"):
            self.line(t, f"{D}podstawa: {mode}{N}")
            self.prev["mode"] = mode.split(",")[0]
        if mode.startswith(WARMUP):
            if not self.changes_only and not self.quiet and mode.startswith(("kalibracja pustej", "kalibracja z osobą")):
                print(f"{D}{clock(t)}  {mode}{N}", flush=True)
            return
        flags = tuple(k for k in STATE_FLAGS if out["flags"].get(k))
        anoms = tuple(out.get("anomaly_keys", []))
        for ev in out["events"]:
            self.line(t, f"{Y}{B}zdarzenie: {NAMES.get(ev['event'], ev['event'])}{N}"
                         f"{' (korekta)' if ev.get('update') else ''} (ruch od {clock(ev['t'])})")
        changed = flags != self.prev.get("flags")
        if changed:
            self.lines.append(f"{clock(t)}  czas {elapsed(t, self.t0)}  zmieniły się flagi na: "
                              + ", ".join(NAMES[k] for k in flags))
        if anoms != self.prev.get("anoms"):
            self.lines.append(f"{clock(t)}  czas {elapsed(t, self.t0)}  anomalie: "
                              + ("; ".join(out["anomalies"]) or "brak"))
        if not self.quiet and (changed or anoms != self.prev.get("anoms") or not self.changes_only):
            txt = " ".join((G if k == "nikogo_nie_ma" else Y if k == "wzmozony_ruch" else B) + NAMES[k].upper() + N
                           for k in flags) or "–"
            an = f" | {R}⚠ " + "; ".join(out["anomalies"]) + N if out["anomalies"] else ""
            print(f"{clock(t)}  {txt}{an}", flush=True)
        self.prev.update(flags=flags, anoms=anoms)
        for k in flags:
            self.dur[k] += E.HOP_S
        self.dur["_decided"] += E.HOP_S

    def close(self):
        if self.log:
            self.log.close()


def flush_keys():
    """Odrzuca klawisze naciśnięte wcześniej, żeby stary Enter nie potwierdził kalibracji z osobą."""
    try:
        import termios
        if sys.stdin and sys.stdin.isatty():
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except (ImportError, OSError, ValueError):
        pass


def read_walk_key(eng):
    """Kalibracja z osobą: czy w terminalu naciśnięto Enter (dalej) albo 'p' + Enter (pomiń)? Bez blokowania."""
    if eng.walk_phase not in ("czekam", "osoba") or not sys.stdin or not sys.stdin.isatty():
        return
    try:
        if not select.select([sys.stdin], [], [], 0)[0]:
            return
        line = sys.stdin.readline().strip().lower()
    except (OSError, ValueError):
        return
    if line.startswith("p"):
        eng.walk_skip()
    elif eng.walk_phase == "czekam":
        eng.walk_continue()


def run(source, eng, printer, panel=None, keys=False, recorder=None):
    """Główna pętla: pakiety -> silnik, co HOP_S decyzja (-> opcjonalnie panel alarmowy). Ctrl+C kończy.
    keys: czytaj z terminala potwierdzenie kalibracji z osobą (tryb na żywo).
    recorder: recorder.CsvRecorder – każdy pakiet z odbiorników zapisywany do CSV z bieżącymi flagami (tryb na żywo)."""
    stop = {"flag": False}
    sig.signal(sig.SIGINT, lambda *_: stop.update(flag=True))
    next_hop, asked = None, False
    try:
        for t, pkt, _ in source:
            if stop["flag"]:
                break
            if keys:
                if eng.walk_phase == "czekam" and not asked:
                    asked = True
                    flush_keys()
                    print(f"{Y}{B}KALIBRACJA Z OSOBĄ: wejdź do sali i naciśnij Enter (albo przycisk w panelu), potem chodź "
                          f"normalnie po całej sali przez {eng.walk_s:.0f} s. 'p' + Enter pomija ten krok.{N}", flush=True)
                read_walk_key(eng)
            next_hop = t + E.HOP_S if next_hop is None else next_hop
            while t >= next_hop:
                out = eng.step(next_hop)
                printer(out)
                if recorder:
                    recorder.decision(out)
                if panel:
                    for block, text, level in panel.update(out, eng):
                        printer.line(out["t"], f"{R if level == 'ALARM' else Y}{B}{level} [{block}] {text}{N}")
                next_hop += E.HOP_S
            if pkt is not None:
                eng.ingest(pkt)
                if recorder:
                    recorder.packet(getattr(source, "last_fields", None))
                if panel:
                    panel.packet(pkt)
    finally:
        printer.close()
        if recorder:
            recorder.close()
        if panel:
            panel.close()


def write_report(path, printer, eng, sources):
    total = printer.dur.pop("_decided", 0)
    head = [f"Raport flag CSI – {', '.join(sources)}",
            f"Łącza: {', '.join(l.name for l in eng.links.values())} (główne {eng.primary})",
            "Potwierdzanie (kolejne sekundy włącz/wyłącz): " + ", ".join(f"{k} {v['on']}/{v['off']}" for k, v in E.DEBOUNCE.items()),
            "Flaga zmienia się, gdy surowy wynik utrzyma się przez tyle kolejnych sekund; do tego ok. 1–2 s opóźnienia detekcji ruchu.", ""]
    tail = ["", f"Podsumowanie (z {total:.0f} s z decyzją):"] + [
        f"  {NAMES[k]:32s} {printer.dur[k]:6.0f} s  ({100 * printer.dur[k] / max(total, 1):.0f}%)" for k in STATE_FLAGS]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as fh:
        fh.write("\n".join(head + [l.replace(B, "").replace(Y, "").replace(D, "").replace(N, "") for l in printer.lines] + tail) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    lp = sub.add_parser("live", help="na żywo ze strumienia UDP esp_workshop (./esp.sh stream)")
    lp.add_argument("--udp-port", type=int, default=5001, help="port RX1, kolejne odbiorniki +1 (jak --stream-port)")
    lp.add_argument("--udp-ports", default=None, metavar="RX1=5001,RX2=5002", help="porty ręcznie")
    lp.add_argument("--udp-host", default="127.0.0.1", help="adres nasłuchu (0.0.0.0 = strumień z innego komputera)")
    rp = sub.add_parser("replay", help="plik odtwarzany jak strumień na żywo")
    rp.add_argument("paths", nargs="+", help="pliki CSV albo katalogi z nagraniami")
    rp.add_argument("--speed", type=float, default=1.0, help="1 = tempo rzeczywiste, 0 = bez czekania")
    rr = sub.add_parser("report", help="raport zmian flag z pliku")
    rr.add_argument("paths", nargs="+")
    rr.add_argument("--out", help="plik wynikowy (domyślnie output/<nazwa>_raport.txt)")
    lp.add_argument("--nagraj", nargs="?", const="", default=None, metavar="PLIK.csv",
                    help="nagrywaj dane z odbiorników z bieżącymi flagami do CSV (domyślnie output/nagranie_<data>.csv)")
    for p, calib, save in ((lp, 20.0, os.path.join(ROOT, "state", "baseline.json")), (rp, 0.0, None), (rr, 0.0, None)):
        p.add_argument("--calib-s", type=float, default=None,
                       help=f"kalibracja: przez tyle sekund od startu sala jest pusta (domyślnie {calib:.0f}, "
                            f"a z --baseline 0; 0 = bez kalibracji)")
        p.set_defaults(calib_default=calib)
        p.add_argument("--baseline", help="wczytaj zapisaną kalibrację pustej sali zamiast kalibrować")
        p.add_argument("--save-baseline", default=save, help="gdzie zapisać kalibrację")
        p.add_argument("--walk-s", type=float, default=None,
                       help="kalibracja z osobą po kalibracji pustej sali: tyle sekund chodzi jedna osoba "
                            f"(domyślnie {20 if p is lp else 0}; 0 = bez niej, progi domyślne)")
        if p is not lp:
            p.add_argument("--walk-start", type=float, default=None, metavar="S",
                           help="nagranie: w której sekundzie od startu osoba kalibrująca zaczyna chodzić "
                                "(domyślnie zaraz po kalibracji pustej sali)")
        p.add_argument("--history", type=float, default=E.HIST_S, help="długość historii [s]")
        p.add_argument("--sta-mac", help="MAC nadajnika (domyślnie wykrywany)")
        p.add_argument("--changes-only", action="store_true", help="wypisuj tylko zmiany")
        p.add_argument("--log", help="dopisuj pełne wyniki co sekundę (JSONL)")
        p.add_argument("--panel", nargs="?", type=int, const=8000, default=None, metavar="PORT",
                       help="panel alarmowy w przeglądarce (domyślnie port 8000)")
        p.add_argument("--bez-przegladarki", action="store_true", help="panel: nie otwieraj przeglądarki")
        p.add_argument("--godziny-zamkniecia", default="", metavar="22:00-06:00,...",
                       help="panel: godziny, w których strefa jest zamknięta")
        p.add_argument("--okno-karty", type=float, default=20.0, metavar="S", help="panel: ile sekund po odbiciu karty liczy się wejście (domyślnie 20; wykrycie 2 osób trwa 6–10 s od wejścia w strefę łącza)")
        if p is not rr:
            from panel import add_show_args
            add_show_args(p)
    args = ap.parse_args()

    calib = args.calib_s if args.calib_s is not None else (0.0 if args.baseline else args.calib_default)
    say = lambda s: print(f"{D}{s}{N}", flush=True)  # noqa: E731
    walk = (args.walk_s if args.walk_s is not None else (20.0 if args.mode == "live" else 0.0)) if calib else 0.0
    walk_auto = None if args.mode == "live" else (args.walk_start if args.walk_start is not None else 0.0)
    eng = E.Engine(sta_mac=args.sta_mac, hist_s=args.history, log=say,
                   baseline_path=args.baseline, calib_s=calib, baseline_out=args.save_baseline if calib else None,
                   walk_s=walk, walk_auto_s=walk_auto)

    panel = None
    if args.panel and args.mode != "report":
        from panel import Panel
        from panel import shows_from_args
        panel = Panel(args.panel, card_window=args.okno_karty, closed_hours=[h for h in args.godziny_zamkniecia.split(",") if h],
                      open_browser=not args.bez_przegladarki, shows=shows_from_args(args))
        say("# " + panel.describe())

    if args.mode == "live":
        src = UdpSource(parse_ports(args.udp_ports, args.udp_port), args.udp_host)
        say(f"# na żywo: {src.describe()} (nadawca: esp_workshop/esp.sh stream); Ctrl+C kończy")
        if calib:
            print(f"{Y}{B}KALIBRACJA: sala musi być pusta przez pierwsze {calib:.0f} s (liczone od rozpoznania łączy)"
                  + (f", potem jedna osoba wchodzi, potwierdza i chodzi przez {walk:.0f} s" if walk else "") + f".{N}", flush=True)
        rec = None
        if args.nagraj is not None:
            from recorder import CsvRecorder
            rec = CsvRecorder(args.nagraj or os.path.join(ROOT, "output", f"nagranie_{E.datetime.now():%Y%m%d_%H%M%S}.csv"))
            say(f"# nagrywanie danych z odbiorników z flagami: {os.path.relpath(rec.path, ROOT)}")
            if panel:
                panel.on_card = lambda t, ident: rec.mark("karta" + (f":{ident}" if ident else ""))
        run(src, eng, Printer(args.changes_only, log=args.log), panel, keys=True, recorder=rec)
        if rec:
            say(f"# nagranie zapisane: {os.path.relpath(rec.path, ROOT)} ({rec.rows} pakietów)")
    elif args.mode == "replay":
        src = ReplaySource(args.paths, speed=args.speed)
        say(f"# odtwarzanie: {src.describe()}, tempo {'max' if args.speed == 0 else f'{args.speed}×'}")
        run(src, eng, Printer(args.changes_only, log=args.log), panel)
    else:
        src = ReplaySource(args.paths, speed=0, keep_gaps=True)
        pr = Printer(quiet=True, log=args.log)
        run(src, eng, pr)
        name = os.path.splitext(os.path.basename(args.paths[0].rstrip("/")))[0]
        out = args.out or os.path.join(ROOT, "output", f"{name}_raport.txt")
        write_report(out, pr, eng, [os.path.relpath(f, ROOT) for r in src.recs for f in r["files"]])
        print(f"Zapisano {out} ({len(pr.lines)} wpisów)")


if __name__ == "__main__":
    main()
