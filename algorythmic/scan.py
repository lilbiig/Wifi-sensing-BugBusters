#!/usr/bin/env python3
"""Skanowanie sali na żywo: uruchamia strumień z esp_workshop i pokazuje bieżące flagi w terminalu.

    .venv/bin/python scan.py                          # odliczanie esp_workshop: domyślne 10 s
    .venv/bin/python scan.py --delay 5 --calib-s 30   # inne opóźnienie startu i dłuższa kalibracja
    .venv/bin/python scan.py --rx RX1=/dev/ttyUSB0 --rx RX2=/dev/ttyUSB1
    .venv/bin/python scan.py --baseline state/baseline.json   # bez ponownej kalibracji
    .venv/bin/python scan.py --walk-s 0                       # bez kalibracji z osobą (progi domyślne)
    .venv/bin/python scan.py --nagraj                         # + nagranie CSV: dane z odbiorników z flagami (output/)

Przebieg:
 1. Startuje nadawca `esp_workshop` (`./esp.sh stream`, a gdy esp_workshop nie ma własnego .venv –
    ten sam `tools/csi_record.py --stream` uruchomiony bezpośrednio). Jego komunikaty, pytania o porty
    i odliczanie widać w tym terminalu.
 2. Gdy przyjdą pierwsze pakiety UDP, ekran przełącza się na podgląd: kalibracja pustej sali (nikt nie wchodzi),
    potem kalibracja z osobą: program czeka, aż osoba kalibrująca wejdzie do sali i naciśnie Enter (albo przycisk
    w panelu), po czym ta osoba chodzi normalnie po całej sali przez --walk-s s. Potem flagi.
 3. Ctrl+C kończy: zatrzymuje nadawcę, zapisuje kalibrację (state/), raport zmian flag i opcjonalnie nagranie CSV (output/).
"""
import argparse
import math
import os
import re
import shutil
import signal as sig
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import realtime as RT  # noqa: E402
import rt_engine as E  # noqa: E402
from rt_sources import UdpSource, parse_ports  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
ESP = os.path.normpath(os.path.join(ROOT, "..", "esp_workshop"))
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
C = {"rst": "\033[0m", "b": "\033[1m", "dim": "\033[2m", "inv": "\033[7m",
     "green": "\033[38;5;42m", "cyan": "\033[38;5;45m", "yellow": "\033[38;5;220m", "mag": "\033[38;5;177m",
     "red": "\033[38;5;203m", "grey": "\033[38;5;244m", "bar": "\033[48;5;236m"}
TILES = [("nikogo_nie_ma", "NIKOGO NIE MA", "green"), ("ktos_jest", "KTOŚ JEST", "cyan"),
         ("ktos_idzie", "KTOŚ IDZIE", "yellow"), ("wzmozony_ruch", "WZMOŻONY RUCH", "red"),
         ("wiecej_niz_jedna_osoba", "WIĘCEJ NIŻ 1 OSOBA", "mag"), ("idzie_wiecej_niz_jedna", "IDZIE WIĘCEJ NIŻ 1", "mag")]


# ------------------------------------------------------------------ nadawca (esp_workshop)
def sender_command(args):
    extra = ["--stream-port", str(args.udp_port)]
    if args.delay is not None:
        extra += ["--countdown", str(args.delay)]
    for rx in args.rx:
        extra += ["--rx", rx]
    if args.no_identify:
        extra.append("--no-identify")
    if os.path.exists(os.path.join(ESP, ".venv", "bin", "python")) and not args.direct:
        return ["bash", os.path.join(ESP, "esp.sh"), "stream", "--"] + extra, "esp.sh stream"
    conf = {}
    with open(os.path.join(ESP, "csi.conf")) as fh:
        for line in fh:
            m = re.match(r'\s*([A-Z_]+)=("?)([^"#\n]*)\2', line)
            if m:
                conf[m.group(1)] = m.group(3).strip()
    cmd = [sys.executable, os.path.join(ESP, "tools", "csi_record.py"), "--stream",
           "--layout", os.path.join(ESP, os.environ.get("LAYOUT", "layout.json")),
           "-b", conf.get("CONSOLE_BAUD", "921600"), "--data", os.path.join(ESP, "data")]
    return cmd + extra, "tools/csi_record.py --stream"


class Sender:
    """Proces nadawcy. W fazie startu jego wyjście idzie na ekran, potem tylko do logu i paska statusu."""

    def __init__(self, cmd, log_path):
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        self.log = open(log_path, "ab")
        self.passthrough, self.status, self.tail = True, "", deque(maxlen=12)
        self.proc = subprocess.Popen(cmd, cwd=ESP, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        buf = ""
        while True:
            chunk = self.proc.stdout.read(1024)
            if not chunk:
                break
            self.log.write(chunk)
            self.log.flush()
            if self.passthrough:
                sys.stdout.buffer.write(chunk)
                sys.stdout.flush()
            buf += chunk.decode("utf-8", errors="replace")
            parts = re.split(r"[\r\n]", buf)
            buf = parts[-1]
            for p in parts[:-1]:
                p = ANSI.sub("", p).strip()
                if p:
                    self.tail.append(p)
                    if "LIVE" in p:
                        self.status = p
            if "LIVE" in buf:
                self.status = ANSI.sub("", buf).strip()

    def alive(self):
        return self.proc.poll() is None

    def stop(self):
        if self.alive():
            self.proc.send_signal(sig.SIGINT)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
        self.log.close()


# ------------------------------------------------------------------ podgląd
def bar(frac, width, color, marks=()):
    n = max(0, min(width, int(round(frac * width))))
    s = ["█" if i < n else "·" for i in range(width)]
    for m in marks:
        k = min(width - 1, max(0, int(round(m * width))))
        s[k] = "│" if k >= n else "┃"
    return C[color] + "".join(s[:n]) + C["grey"] + "".join(s[n:]) + C["rst"]


def fit(line, width):
    """Przycina linię do `width` widocznych znaków (kody kolorów ANSI się nie liczą)."""
    out, n, i = [], 0, 0
    while i < len(line):
        m = ANSI.match(line, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        if n >= width:
            break
        out.append(line[i])
        n += 1
        i += 1
    return "".join(out) + C["rst"]


def logscale(x, lo, hi):
    if not x or x <= lo:
        return 0.0
    return min(1.0, math.log(x / lo) / math.log(hi / lo))


class Dashboard:
    def __init__(self, calib_s, report_path, panel=None, walk_s=0.0):
        self.calib_s, self.report_path, self.panel, self.walk_s = calib_s, report_path, panel, walk_s
        self.since, self.prev_flags = {}, {}
        self.changes, self.events = deque(maxlen=7), deque(maxlen=6)
        self.rates, self.prev_counts = {}, {}
        self.started = False
        self.drawn = 0                     # ile linii zajmuje poprzednia klatka (rysowana w bieżącym oknie)

    def enter(self):
        sys.stdout.write("\033[?25l\n")   # ukryj kursor; podgląd rysowany pod dotychczasowym wyjściem
        sys.stdout.flush()
        self.started = True

    def leave(self):
        if self.started:
            sys.stdout.write("\033[?25h\n")
            sys.stdout.flush()
            self.started = False

    def update(self, out, eng):
        t = out["t"]
        for l in eng.links.values():
            self.rates[l.name] = l.n_total - self.prev_counts.get(l.name, l.n_total)
            self.prev_counts[l.name] = l.n_total
        if out.get("mode", "").startswith(("kalibracja", "identyfikacja")):
            return
        on = tuple(k for k in RT.STATE_FLAGS if out["flags"].get(k))
        for k in RT.STATE_FLAGS:
            v = bool(out["flags"].get(k))
            if self.prev_flags.get(k) != v:
                self.since[k] = t
                self.prev_flags[k] = v
        if on != self.prev_flags.get("_set"):
            self.changes.appendleft((t, ", ".join(RT.NAMES[k] for k in on) or "–"))
            self.prev_flags["_set"] = on
        for ev in out["events"]:
            self.events.appendleft((t, RT.NAMES.get(ev["event"], ev["event"])))

    def render(self, out, eng, src, sender, waiting=False):
        size = shutil.get_terminal_size((100, 30))
        W, H = max(20, size.columns - 1), max(8, size.lines - 1)
        now = out["t"] if out else time.time()
        L = []
        mode = (out or {}).get("mode") or "czekam na dane"
        title = f" CSI · flagi na żywo   {datetime.fromtimestamp(now):%H:%M:%S}"
        right = f"podstawa: {mode.split(',')[0]} "
        L.append(C["inv"] + C["b"] + title + " " * max(1, W - len(title) - len(right)) + right + C["rst"])
        links = "   ".join(f"{name} {C['b']}{self.rates.get(name, 0):3d}{C['rst']}/s" for name in
                           [l.name for l in eng.links.values()]) or "rozpoznaję łącza…"
        silent = [rx for rx, ts in src.last.items() if time.time() - ts > 2]
        L.append(f" łącza: {links}" + (f"   {C['red']}brak danych z {', '.join(silent)}{C['rst']}" if silent else ""))
        L.append("")
        if waiting or not out:
            L += [f"  {C['yellow']}Czekam na strumień z esp_workshop ({src.describe()})…{C['rst']}"]
        elif mode.startswith("identyfikacja"):
            L += [f"  {C['yellow']}Rozpoznaję nadajnik i odbiorniki…{C['rst']}"]
        elif mode.startswith("kalibracja pustej"):
            left = float(re.search(r"([\d.]+) s", mode).group(1)) if re.search(r"([\d.]+) s", mode) else 0
            done = 1 - left / max(self.calib_s, 1)
            L += [f"  {C['b']}{C['yellow']}KALIBRACJA PUSTEJ SALI{C['rst']}  – nie wchodź do sali",
                  f"  {bar(done, min(50, W - 20), 'yellow')}  zostało {left:.0f} s", ""]
        elif mode.startswith("kalibracja: czekam"):
            L += [f"  {C['b']}{C['yellow']}KALIBRACJA Z OSOBĄ{C['rst']}  – sala pusta skalibrowana",
                  f"  Wejdź do sali (jedna osoba) i naciśnij {C['b']}Enter{C['rst']} albo przycisk w panelu,",
                  f"  potem chodź normalnie po całej sali przez {self.walk_s:.0f} s.  {C['grey']}'p' + Enter pomija ten krok{C['rst']}", ""]
        elif mode.startswith("kalibracja z osobą"):
            k = out.get("kalibracja") or {}
            left = k.get("zostalo", 0)
            L += [f"  {C['b']}{C['yellow']}KALIBRACJA Z OSOBĄ{C['rst']}  – chodź normalnie po całej sali (tylko jedna osoba)",
                  f"  {bar(1 - left / max(self.walk_s, 1), min(50, W - 20), 'yellow')}  zostało {left:.0f} s"
                  f"   {C['grey']}sekund chodu: {k.get('chod_s', 0)} (potrzeba {E.WALK_MIN_S}){C['rst']}", ""]
        elif mode.startswith("kalibracja"):
            L += [f"  {C['yellow']}Zbieram tło (brak kalibracji pustej sali)…{C['rst']}"]
        else:
            colw = (W - 4) // 2
            for i in range(0, len(TILES), 2):
                row = "  "
                for key, label, col in TILES[i:i + 2]:
                    on = bool(out["flags"].get(key))
                    since = self.since.get(key)
                    dur = f"od {RT.elapsed(now, since)}" if on and since else ""
                    txt = (f"{C[col]}{C['b']}● {label}{C['rst']} {C['grey']}{dur}{C['rst']}" if on
                           else f"{C['grey']}○ {label.lower()}{C['rst']}")
                    pad = colw - len(ANSI.sub("", txt))
                    row += txt + " " * max(1, pad)
                L.append(row)
            f = out.get("features") or {}
            bw = max(8, min(40, W - 42))
            L += ["",
                  f"  ruch            {bar(f.get('active_fraction') or 0, bw, 'yellow', (E.T_PRESENCE_ACTIVE, E.T_MOVING_ACTIVE))}"
                  f"  {100 * (f.get('active_fraction') or 0):3.0f}% czasu",
                  f"  energia ruchu   {bar(logscale(f.get('energy_ratio_6s'), 1, 40), bw, 'mag', (logscale(eng.t_multi, 1, 40), logscale(eng.t_wzm_e, 1, 40)))}"
                  f"  {f.get('energy_ratio_6s') or 0:5.1f}× pustej sali (próg >1 os. {eng.t_multi:.1f}×)",
                  f"  zmiana kanału   {bar(logscale(f.get('dev_ratio'), 1, 200), bw, 'cyan', (logscale(E.T_PRESENCE_DEV, 1, 200),))}"
                  f"  {f.get('dev_ratio') or 0:5.0f}× szumu"]
        L += ["", f" {C['b']}Ostatnie zmiany flag{C['rst']}"]
        L += [f"  {C['grey']}{datetime.fromtimestamp(t):%H:%M:%S}{C['rst']}  {txt}" for t, txt in self.changes] or [f"  {C['grey']}–{C['rst']}"]
        L += ["", f" {C['b']}Zdarzenia{C['rst']}"]
        L += [f"  {C['grey']}{datetime.fromtimestamp(t):%H:%M:%S}{C['rst']}  {C['yellow']}{txt}{C['rst']}" for t, txt in self.events] or [f"  {C['grey']}–{C['rst']}"]
        an = (out or {}).get("anomalies") or []
        L += ["", f" {C['b']}Anomalie{C['rst']}"] + ([f"  {C['red']}⚠ {a}{C['rst']}" for a in an] or [f"  {C['grey']}brak{C['rst']}"])
        if self.panel:
            bl = self.panel.snapshot()["bloki"].values()
            alarms = [b["tytul"] for b in bl if b["status"] == "ALARM"]
            warns = [b["tytul"] for b in bl if b["status"] == "OSTRZEŻENIE"]
            L += ["", f" {C['b']}Panel{C['rst']} {C['grey']}{self.panel.address}{C['rst']}  "
                  + (f"{C['red']}{C['b']}ALARM: {', '.join(alarms)}{C['rst']}  " if alarms else "")
                  + (f"{C['yellow']}ostrzeżenie: {', '.join(warns)}{C['rst']}" if warns else "")
                  + ("" if alarms or warns else f"{C['green']}czuwanie{C['rst']}")]
        st = sender.status if sender.alive() else f"{C['red']}nadawca esp_workshop zakończył działanie{C['rst']}"
        L += ["", C["grey"] + f" esp_workshop: {st}"[:W] + C["rst"],
              C["grey"] + f" Ctrl+C kończy · raport: {os.path.relpath(self.report_path, ROOT)}"[:W] + C["rst"]]
        if len(L) > H:                     # bez przewijania: zostaw nagłówek i stopkę, utnij środek
            L = L[:H - 2] + L[-2:]
        L = [fit(l, W) + "\033[K" for l in L]
        up = f"\033[{self.drawn}F" if self.drawn else "\r"
        sys.stdout.write(up + "\n".join(L) + "\033[J")
        self.drawn = len(L) - 1
        sys.stdout.flush()


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--delay", type=int, default=None, help="opóźnienie startu strumienia w esp_workshop [s] (domyślnie jego 10 s)")
    ap.add_argument("--calib-s", type=float, default=None, help="kalibracja pustej sali [s] (domyślnie 20, z --baseline 0)")
    ap.add_argument("--baseline", help="wczytaj zapisaną kalibrację zamiast kalibrować")
    ap.add_argument("--nagraj", nargs="?", const="", default=None, metavar="PLIK.csv",
                    help="nagrywaj dane z odbiorników z bieżącymi flagami do CSV (domyślnie output/nagranie_<data>.csv)")
    ap.add_argument("--walk-s", type=float, default=20.0,
                    help="kalibracja z osobą po kalibracji pustej sali: tyle sekund chodzi jedna osoba (0 = bez niej)")
    ap.add_argument("--rx", action="append", default=[], metavar="RX1=PORT", help="port odbiornika dla esp_workshop")
    ap.add_argument("--no-identify", action="store_true", help="esp_workshop: nie rozpoznawaj płytek po MAC (bez resetu)")
    ap.add_argument("--udp-port", type=int, default=5001, help="port RX1 (RX2 = +1)")
    ap.add_argument("--direct", action="store_true", help="uruchom csi_record.py bezpośrednio zamiast esp.sh")
    ap.add_argument("--no-sender", action="store_true", help="nie uruchamiaj esp_workshop (nadawca działa osobno)")
    ap.add_argument("--panel", nargs="?", type=int, const=8000, default=None, metavar="PORT",
                    help="panel alarmowy w przeglądarce (domyślnie port 8000)")
    ap.add_argument("--bez-przegladarki", action="store_true", help="panel: nie otwieraj przeglądarki")
    ap.add_argument("--godziny-zamkniecia", default="", metavar="22:00-06:00,...", help="panel: godziny zamknięcia strefy")
    ap.add_argument("--okno-karty", type=float, default=20.0, metavar="S", help="panel: ile sekund po odbiciu karty liczy się wejście (domyślnie 20; wykrycie 2 osób trwa 6–10 s od wejścia w strefę łącza)")
    from panel import add_show_args
    add_show_args(ap)
    args = ap.parse_args()

    calib = args.calib_s if args.calib_s is not None else (0.0 if args.baseline else 20.0)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = os.path.join(ROOT, "output", f"scan_{stamp}_raport.txt")
    msgs = deque(maxlen=5)
    eng = E.Engine(log=msgs.append,
                   baseline_path=args.baseline, calib_s=calib,
                   baseline_out=os.path.join(ROOT, "state", "baseline.json") if calib else None,
                   walk_s=args.walk_s if calib else 0.0)
    src = UdpSource(parse_ports(None, args.udp_port))      # nasłuch przed startem nadawcy
    rec = None
    if args.nagraj is not None:
        from recorder import CsvRecorder
        rec = CsvRecorder(args.nagraj or os.path.join(ROOT, "output", f"nagranie_{stamp}.csv"))
    printer = RT.Printer(quiet=True)
    panel = None
    from panel import shows_from_args
    if args.panel or shows_from_args(args):
        from panel import Panel
        panel = Panel(args.panel or 8000, card_window=args.okno_karty,
                      closed_hours=[h for h in args.godziny_zamkniecia.split(",") if h],
                      open_browser=not args.bez_przegladarki, shows=shows_from_args(args))
        print(panel.describe(), flush=True)
        if rec:
            panel.on_card = lambda t, ident: rec.mark("karta" + (f":{ident}" if ident else ""))
    dash = Dashboard(calib, report_path, panel, args.walk_s if calib else 0.0)

    if args.no_sender:
        class _Idle:
            status, alive, stop, passthrough = "nadawca uruchomiony osobno", (lambda self: True), (lambda self: None), False
        sender = _Idle()
    else:
        cmd, how = sender_command(args)
        print(f"\033[1mUruchamiam esp_workshop ({how})\033[0m – po odliczaniu ekran przełączy się na podgląd flag.\n", flush=True)
        sender = Sender(cmd, os.path.join(ROOT, "state", "esp_stream.log"))

    stop = {"flag": False}
    sig.signal(sig.SIGINT, lambda *_: stop.update(flag=True))
    next_hop, out, got, asked = None, None, 0, False
    try:
        for t, pkt, _ in src:
            if stop["flag"]:
                break
            if dash.started:                  # potwierdzenie kalibracji z osobą z terminala (Enter / 'p' + Enter)
                if eng.walk_phase == "czekam" and not asked:
                    asked = True
                    RT.flush_keys()
                RT.read_walk_key(eng)
            if not sender.alive() and not dash.started:
                print("\n\033[31mesp_workshop zakończył działanie przed wysłaniem danych.\033[0m")
                return 1
            if pkt is not None:
                got += 1
                if got == 20 and not dash.started:            # strumień ruszył -> podgląd
                    sender.passthrough = False
                    dash.enter()
                eng.ingest(pkt)
                if rec:
                    rec.packet(src.last_fields)
                if panel:
                    panel.packet(pkt)
            if got == 0:
                continue
            next_hop = t + E.HOP_S if next_hop is None else next_hop
            while t >= next_hop:
                out = eng.step(next_hop)
                printer(out)
                if rec:
                    rec.decision(out)
                if panel:
                    for block, text, level in panel.update(out, eng):
                        printer.line(out["t"], f"{level} [{block}] {text}")
                dash.update(out, eng)
                if dash.started:
                    dash.render(out, eng, src, sender)
                next_hop += E.HOP_S
    finally:
        dash.leave()
        sender.stop()
        if panel:
            panel.close()
        if rec:
            rec.close()
        if printer.lines:
            RT.write_report(report_path, printer, eng, ["strumień na żywo (esp_workshop)"])
        print("\nKoniec skanowania.")
        for m in msgs:
            print(f"  {m}")
        if printer.lines:
            print(f"  raport zmian flag: {os.path.relpath(report_path, ROOT)}")
        if rec:
            print(f"  nagranie CSV (dane z odbiorników + flagi): {os.path.relpath(rec.path, ROOT)} ({rec.rows} pakietów)")
        if calib and eng.calib_done:
            print("  kalibracja: state/baseline.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
