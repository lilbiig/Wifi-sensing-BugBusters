#!/usr/bin/env python3
"""Flagi CSI w czasie rzeczywistym (z płytek) albo w symulowanym czasie rzeczywistym (z nagrań).

  # odtwarzanie: wszystkie nagrania z katalogów, chronologicznie, sklejone w jeden strumień
  .venv/bin/python realtime.py replay ../esp_workshop/data/20261201_1318 ../esp_workshop/data/20261201_1341
  .venv/bin/python realtime.py replay ../esp_workshop/data/sala1 --speed 0      # najszybciej jak się da
  .venv/bin/python realtime.py replay data.csv --speed 2 --changes-only

  # na żywo: odbiorniki na USB (porty wykrywane same albo --rx RX1=PORT)
  .venv/bin/python realtime.py live
  .venv/bin/python realtime.py live --rx RX1=/dev/ttyUSB0 --rx RX2=/dev/ttyUSB1 -b 921600

Historia (podstawa) = ostatnie 5 minut, zapisywana do --state (w trybie live domyślnie state/live_state.json).
Bez historii podstawa buduje się na bieżąco z dotychczasowych chwil (tryb "tło startowe").
"""
import argparse
import json
import os
import signal as sig
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import flags as FL  # noqa: E402
import rt_engine as E  # noqa: E402
from rt_sources import ReplaySource, SerialSource  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
TTY = sys.stdout.isatty()
B, G, Y, R, D, N = ("\033[1m", "\033[32m", "\033[33m", "\033[31m", "\033[2m", "\033[0m") if TTY else ("",) * 6
SHORT = {"nikogo_nie_ma": "NIKOGO", "ktos_jest": "KTOŚ_JEST", "wiecej_niz_jedna_osoba": ">1_OSOBA",
         "ktos_idzie": "IDZIE", "idzie_wiecej_niz_jedna": ">1_IDZIE", "wzmozony_ruch": "WZMOŻONY_RUCH",
         "weszla_jedna_osoba": "WESZŁA_1", "weszlo_wiecej_niz_jedna": "WESZŁO_>1"}


def fmt(out, truth=None):
    on = [k for k in E.FLAG_NAMES if out["flags"].get(k)]
    flags = " ".join((G if k == "nikogo_nie_ma" else Y if k in ("wzmozony_ruch",) or k.startswith("weszl") else B)
                     + SHORT[k] + N for k in on) or "–"
    mode = f"{D}[{out.get('mode')}{'' if out.get('ref_s') is None else ' ' + str(out['ref_s']) + 's'}]{N}"
    an = f" | {R}⚠ " + "; ".join(out["anomalies"]) + N if out["anomalies"] else ""
    tr = f" {D}(prawda: {truth}){N}" if truth else ""
    return f"{out['time']} {mode} {flags}{an}{tr}"


def signature(out):
    return (tuple(k for k in E.FLAG_NAMES if out["flags"].get(k)), tuple(sorted(a.split(" (")[0][:40] for a in out["anomalies"])),
            out.get("mode"))


def run(source, eng, args, truth_of=None):
    log = open(args.log, "a") if args.log else None
    stats = defaultdict(lambda: {"n": 0, "flags": Counter(), "events": [],
                                 "anomalies": Counter()})
    next_hop, last_sig, current = None, None, None
    stop = {"flag": False}
    sig.signal(sig.SIGINT, lambda *_: stop.update(flag=True))
    try:
        for t, pkt, name in source:
            if stop["flag"]:
                break
            if next_hop is None:
                next_hop = t + E.HOP_S
            while t >= next_hop:
                out = eng.step(next_hop)
                truth = truth_of(next_hop - E.DOP_LAG_S - 0.5) if truth_of else None
                for ev in out["events"]:
                    when = E.datetime.fromtimestamp(ev["t"]).strftime("%H:%M:%S.%f")[:-5]
                    print(f"{out['time']} {Y}{B}ZDARZENIE{N} {ev['event']}{' (korekta)' if ev.get('update') else ''} "
                          f"– ruch od {when}, energia {ev['energy_after']}×, skoki kanału {len(ev['doors'])}"
                          + (", wcześniej pusto" if ev.get("from_empty") else ""))
                s = signature(out)
                if not args.changes_only or s != last_sig or out.get("mode_changed"):
                    print(fmt(out, truth), flush=True)
                last_sig = s
                if log:
                    log.write(json.dumps({**out, "truth": truth}, ensure_ascii=False, default=str) + "\n")
                if truth and out.get("mode") in ("kalibracja", "identyfikacja łączy"):
                    stats[truth]["calib"] = stats[truth].get("calib", 0) + 1
                elif truth:
                    st = stats[truth]
                    st["n"] += 1
                    st["flags"].update(k for k, v in out["flags"].items() if v)
                    st["events"] += [e["event"] for e in out["events"]]
                    st["anomalies"].update(a.split(" (")[0][:60] for a in out["anomalies"])
                next_hop += E.HOP_S
            if pkt is not None:
                eng.ingest(pkt)
                current = name
    finally:
        eng.save_state()
        if log:
            log.close()
    return stats


def summary(stats, order):
    print(f"\n{B}Podsumowanie odtwarzania{N} (udział sekund z flagą; oczekiwane wg etykiety folderu: ✓ zgodne, ✗ niezgodne)\n")
    cols = ["ktos_jest", "wiecej_niz_jedna_osoba", "ktos_idzie", "idzie_wiecej_niz_jedna", "wzmozony_ruch"]
    print(f"{'nagranie':28s} {'s':>4s} " + " ".join(f"{SHORT[c]:>14s}" for c in cols) + "  zdarzenia")
    for name in order:
        st = stats.get(name)
        if not st:
            continue
        if not st["n"]:
            print(f"{name:28s} {st.get('calib', 0):4d}  (całe w kalibracji – brak jeszcze podstawy)")
            continue
        lab = name.split("/")[-1].split("#")[0]
        exp = FL.EXPECTED.get(lab, {"ktos_jest": 1, "wiecej_niz_jedna_osoba": 0, "ktos_idzie": 0,
                                   "idzie_wiecej_niz_jedna": 0})   # strefy (a1, b2, ...): 1 osoba stoi
        cells = []
        for c in cols:
            share = st["flags"][c] / st["n"]
            mark = ""
            if c in exp:
                mark = "✓" if (share >= 0.5) == bool(exp[c]) else "✗"
            cells.append(f"{100 * share:12.0f}%{mark or ' '}")
        ev = ", ".join(st["events"]) or "–"
        print(f"{name:28s} {st['n']:4d} " + " ".join(cells) + f"  {ev}")


NAMES_PL = {"nikogo_nie_ma": "nikogo nie ma", "ktos_jest": "ktoś jest", "wiecej_niz_jedna_osoba": "więcej niż jedna osoba",
            "ktos_idzie": "ktoś idzie", "idzie_wiecej_niz_jedna": "idzie więcej niż jedna osoba",
            "wzmozony_ruch": "wzmożony ruch", "weszla_jedna_osoba": "weszła jedna osoba",
            "weszlo_wiecej_niz_jedna": "weszło więcej niż jedna osoba"}
STATE_FLAGS = ["nikogo_nie_ma", "ktos_jest", "wiecej_niz_jedna_osoba", "ktos_idzie", "idzie_wiecej_niz_jedna",
               "wzmozony_ruch"]


def make_report(paths, out_path, args):
    """Raport zmian flag: 'godzina  czas mm:ss  zmieniły się flagi na: …' (tylko potwierdzone zmiany)."""
    src = ReplaySource(paths, speed=0, order="time", keep_gaps=True)
    eng = E.Engine(sta_mac=args.sta_mac, state_path=args.state, hist_s=args.history, log=lambda s: None)
    t_first = src.timeline[0][0]
    clock = lambda t: E.datetime.fromtimestamp(t).strftime("%H:%M:%S")  # noqa: E731

    def el(t):
        d = max(0, int(round(t - t_first)))
        return f"{d // 3600:d}:{d % 3600 // 60:02d}:{d % 60:02d}" if d >= 3600 else f"{d // 60:02d}:{d % 60:02d}"

    lines, prev_flags, prev_anoms, prev_mode = [], None, None, None
    dur = Counter()
    last_t = None
    next_hop = None
    for t, pkt, _ in src:
        if next_hop is None:
            next_hop = t + E.HOP_S
        while t >= next_hop:
            out = eng.step(next_hop)
            mode = out.get("mode")
            if mode != prev_mode:
                lines.append(f"{clock(next_hop)}  czas {el(next_hop)}  podstawa: {mode}")
                prev_mode = mode
            if mode not in ("kalibracja", "identyfikacja łączy"):
                flags = tuple(k for k in STATE_FLAGS if out["flags"].get(k))
                anoms = tuple(out.get("anomaly_keys", []))
                for ev in out["events"]:
                    lines.append(f"{clock(next_hop)}  czas {el(next_hop)}  zdarzenie: "
                                 f"{NAMES_PL[ev['event']]}{' (korekta)' if ev.get('update') else ''} "
                                 f"(ruch od {clock(ev['t'])})")
                if flags != prev_flags:
                    lines.append(f"{clock(next_hop)}  czas {el(next_hop)}  zmieniły się flagi na: "
                                 + ", ".join(NAMES_PL[k] for k in flags))
                    prev_flags = flags
                if anoms != prev_anoms:
                    txt = "; ".join(out["anomalies"]) if out["anomalies"] else "brak"
                    lines.append(f"{clock(next_hop)}  czas {el(next_hop)}  anomalie: {txt}")
                    prev_anoms = anoms
                for k in flags:
                    dur[k] += E.HOP_S
                dur["_decided"] += E.HOP_S
            last_t = next_hop
            next_hop += E.HOP_S
        if pkt is not None:
            eng.ingest(pkt)

    total = dur.pop("_decided", 0)
    head = [f"Raport flag CSI – {', '.join(os.path.relpath(f, ROOT) for r in src.recs for f in r['files'])}",
            f"Początek {E.datetime.fromtimestamp(t_first).strftime('%Y-%m-%d %H:%M:%S')}, długość {el(last_t)}, "
            f"łącza: {', '.join(l.name for l in eng.links.values())} (główne {eng.primary})",
            "Potwierdzanie (kolejne sekundy włącz/wyłącz): " + ", ".join(
                f"{k} {v['on']}/{v['off']}" for k, v in E.DEBOUNCE.items()),
            "Flaga zmienia się dopiero, gdy surowy wynik utrzyma się przez tyle kolejnych sekund; "
            "decyzje mają ok. 1–2 s opóźnienia (Doppler).", ""]
    tail = ["", f"Podsumowanie (z {total:.0f} s z decyzją):"] + [
        f"  {NAMES_PL[k]:32s} {dur[k]:6.0f} s  ({100 * dur[k] / max(total, 1):.0f}%)" for k in STATE_FLAGS]
    with open(out_path, "w") as fh:
        fh.write("\n".join(head + lines + tail) + "\n")
    return out_path, len(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    rp = sub.add_parser("replay", help="symulowany czas rzeczywisty z nagrań")
    rp.add_argument("paths", nargs="+", help="katalogi sesji/aktywności albo pliki CSV")
    rp.add_argument("--speed", type=float, default=1.0, help="1 = czas rzeczywisty, 2 = 2× szybciej, 0 = bez czekania")
    rp.add_argument("--order", choices=["time", "given"], default="time")
    rp.add_argument("--keep-gaps", action="store_true", help="zachowaj prawdziwe przerwy między nagraniami")
    rp.add_argument("--state", default=None, help="plik historii (domyślnie brak – start od zera)")
    rp.add_argument("--no-truth", action="store_true", help="nie pokazuj etykiety nagrania")
    rr = sub.add_parser("report", help="raport zmian flag z nagrania (plik tekstowy)")
    rr.add_argument("paths", nargs="+")
    rr.add_argument("--out", help="plik wynikowy (domyślnie output/realtime/<nazwa>_raport.txt)")
    rr.add_argument("--state", default=None)
    lp = sub.add_parser("live", help="czas rzeczywisty z odbiorników USB")
    lp.add_argument("--rx", action="append", default=[], metavar="RX1=PORT")
    lp.add_argument("-b", "--baud", type=int, default=921600)
    lp.add_argument("--state", default=os.path.join(ROOT, "state", "live_state.json"))
    for p in (rp, lp, rr):
        p.add_argument("--changes-only", action="store_true", help="wypisuj tylko zmiany flag i zdarzenia")
        p.add_argument("--log", help="dopisuj pełne wyniki (JSONL) do pliku")
        p.add_argument("--sta-mac", help="MAC nadajnika (domyślnie wykrywany)")
        p.add_argument("--history", type=float, default=E.HIST_S, help="długość historii [s] (domyślnie 300)")
    args = ap.parse_args()

    eng = E.Engine(sta_mac=args.sta_mac, state_path=args.state, hist_s=args.history,
                   log=lambda s: print(f"{D}{s}{N}", flush=True))
    if args.mode == "report":
        name = os.path.splitext(os.path.basename(args.paths[0].rstrip("/")))[0]
        out = args.out or os.path.join(ROOT, "output", "realtime", f"{name}_raport.txt")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        path, n = make_report(args.paths, out, args)
        print(f"Zapisano {path} ({n} wpisów)")
        return
    if args.mode == "replay":
        src = ReplaySource(args.paths, speed=args.speed, order=args.order, keep_gaps=args.keep_gaps)
        print(f"{D}# odtwarzanie: {src.describe()}, prędkość {'max' if args.speed == 0 else f'{args.speed}×'}{N}")
        for t0, t1, name in src.timeline:
            print(f"{D}#   {E.datetime.fromtimestamp(t0).strftime('%H:%M:%S')}–"
                  f"{E.datetime.fromtimestamp(t1).strftime('%H:%M:%S')}  {name}{N}")
        def truth_of(t):
            for t0, t1, name in src.timeline:
                if t0 - 0.5 <= t <= t1 + 0.5:
                    return name
            return None
        stats = run(src, eng, args, truth_of=None if args.no_truth else truth_of)
        if not args.no_truth:
            summary(stats, [n for _, _, n in src.timeline])
    else:
        pm = dict(x.split("=", 1) for x in args.rx)
        src = SerialSource(pm, args.baud)
        print(f"{D}# na żywo: {src.describe()}; historia: {args.state}; Ctrl+C kończy{N}")
        run(src, eng, args)
        print(f"{D}# historia zapisana w {args.state}{N}")


if __name__ == "__main__":
    main()
