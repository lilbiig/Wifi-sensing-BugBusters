#!/usr/bin/env python3
"""Nagrywanie sesji CSI z etykietami — z JEDNEGO lub WIELU odbiorników naraz.

Domyślne etykiety to strefy z layout.json (A1, B1, ... + "pusty"), czyli dane do
nauki lokalizacji. Można podać własne (--labels), np. liczbę osób: "0os,1os,2os,3os".

Dla każdego nagrania: komunikat głosowy -> odliczanie -> N sekund -> sygnał końca.
Zapis:
    data/<sesja>/<etykieta>/<etykieta>_<osoba>_<NN>.csv   (pc_time,label,person,rep,rx,link,<CSI_DATA…>)
    data/<sesja>/labels.csv     (jedna linia na nagranie, pkt/s per łącze)
    data/<sesja>/session.json   (parametry + KOPIA layout.json — geometria w chwili nagrania)

Uruchamiaj przez:  ./esp.sh record   (albo ./esp.sh record -- --duration 20 --person ania)

Tryb strumieniowy (--stream, albo ./esp.sh stream): ciągłe czytanie bez etykiet i powtórzeń.
Jednocześnie zapis do data/stream_<data_godzina>/live/live_stream_01.csv (format nagrań, do analizy;
--session NAZWA = inna sesja, --no-save = bez zapisu).
Każdy pakiet idzie od razu jako JEDNA linia CSV (te same kolumny co w plikach, bez nagłówka)
w osobnym datagramie UDP — każdy odbiornik na swój port:
    RX1 -> 127.0.0.1:5001, RX2 -> 127.0.0.1:5002, ...   (--stream-port, --stream-ports, --stream-host)
Odbiór po drugiej stronie: tools/stream_reader.py (CSV z nagłówkiem na stdout/do pliku) albo własny
socket UDP. Nagrywanie nigdy nie czeka na odbiorcę — gdy nikt nie słucha, pakiety po prostu przepadają.
"""
import argparse
import copy
import csv
import json
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from audio import Audio  # noqa: E402
from csi_common import (CSI_HEADER, MultiReader, default_layout_path, line_mac, line_rssi,  # noqa: E402
                        link_id, links, load_layout, mac_map, parse_amp, receivers, resolve_receivers,
                        survey)

B, G, Y, R, C, N = ("\033[1m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m") \
    if sys.stdout.isatty() else ("",) * 6


def motion_bar(value, scale=4.0, width=16):
    n = min(width, int(value / scale * width))
    color = G if n < width / 3 else (Y if n < 2 * width / 3 else R)
    return color + "█" * n + N + "·" * (width - n)


def slug(s):
    s = s.strip().lower()
    for a, b in zip("ąćęłńóśźż", "acelnoszz"):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9_]+", "_", s).strip("_")


# ---------------------------------------------------------------- nagranie
def record_one(reader, audio, args, ctx, label, person, rep):
    sess_dir, macs, track = ctx["dir"], ctx["macs"], ctx["track"]
    label_dir = os.path.join(sess_dir, label)
    os.makedirs(label_dir, exist_ok=True)
    fname = f"{label}_{person}_{rep:02d}.csv"
    path = os.path.join(label_dir, fname)

    spoken = ctx["spoken"].get(label, label.replace("_", " "))
    audio.say(f"{spoken}. Start za {args.countdown}", wait=True)
    for i in range(args.countdown, 0, -1):
        print(f"\r  {B}{label}{N} — start za {i}…   ", end="", flush=True)
        audio.sound("Tink")
        time.sleep(1)
    reader.get_all()
    audio.sound("Ping")

    rows = []
    per = {l: {"n": 0, "sec": 0, "prev": None, "acc": 0.0, "k": 0, "hist": [], "rssi": []} for l in track}
    t_start = time.time()
    t_sec = t_start
    while time.time() - t_start < args.duration:
        if reader.errors:
            raise RuntimeError(f"Błąd portu: {reader.errors}")
        time.sleep(0.05)
        for t, rx, line in reader.get_all():
            mac = line_mac(line)
            lk = link_id(macs, mac, rx)
            rows.append((t, rx, lk, line))
            s = per.get(lk)
            if s is None:
                continue
            s["n"] += 1; s["sec"] += 1
            r = line_rssi(line)
            if r is not None:
                s["rssi"].append(r)
            a = parse_amp(line)
            if a and s["prev"]:
                s["acc"] += sum(abs(x - y) for x, y in zip(a, s["prev"])) / len(a); s["k"] += 1
            s["prev"] = a
        now = time.time()
        if now - t_sec >= 1:
            left = args.duration - (now - t_start)
            parts = []
            for l in track:
                s = per[l]
                mv = s["acc"] / s["k"] if s["k"] else 0.0
                s["hist"].append(mv)
                parts.append(f"{l} {s['sec']:3d}/s {motion_bar(mv)}")
                s["sec"] = 0; s["acc"] = 0.0; s["k"] = 0
            print(f"\r  {B}● REC {label}{N} {left:4.1f}s  " + "  ".join(parts) + "  ", end="", flush=True)
            t_sec = now
    dur = time.time() - t_start
    audio.sound("Glass")

    with open(path, "w", newline="") as f:
        f.write("pc_time,label,person,rep,rx,link," + CSI_HEADER + "\n")
        for t, rx, lk, line in rows:
            f.write(f"{t:.6f},{label},{person},{rep},{rx},{lk},{line}\n")

    info = {"file": os.path.relpath(path, sess_dir), "label": label, "person": person, "rep": rep,
            "start": datetime.fromtimestamp(t_start).isoformat(timespec="seconds"),
            "duration_s": round(dur, 2), "foreign_packets": len(rows) - sum(per[l]["n"] for l in track)}
    for l in track:
        s = per[l]
        info[f"{l}_pkt_s"] = round(s["n"] / dur, 1)
        info[f"{l}_rssi"] = round(sum(s["rssi"]) / len(s["rssi"]), 1) if s["rssi"] else ""
        info[f"{l}_motion"] = round(sum(s["hist"]) / len(s["hist"]), 3) if s["hist"] else ""
    lp = os.path.join(sess_dir, "labels.csv")
    new = not os.path.exists(lp)
    with open(lp, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(info))
        if new:
            w.writeheader()
        w.writerow(info)

    worst = min(info[f"{l}_pkt_s"] for l in track) if track else 0
    status = f"{G}OK{N}" if worst >= args.min_rate else f"{R}MAŁO PAKIETÓW na którymś łączu{N}"
    print(f"\r  ✔ {fname}: " + ", ".join(f"{l} {info[f'{l}_pkt_s']}/s" for l in track) + f"  {status}" + " " * 30)


def undo_last(sess_dir):
    lp = os.path.join(sess_dir, "labels.csv")
    if not os.path.exists(lp):
        return None
    with open(lp) as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return None
    last = rows.pop()
    try:
        os.remove(os.path.join(sess_dir, last["file"]))
    except FileNotFoundError:
        pass
    with open(lp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(last))
        w.writeheader()
        w.writerows(rows)
    return last


def counts(sess_dir, person):
    lp = os.path.join(sess_dir, "labels.csv")
    c = {}
    if os.path.exists(lp):
        with open(lp) as f:
            for r in csv.DictReader(f):
                if r["person"] == person:
                    c[r["label"]] = max(c.get(r["label"], 0), int(r["rep"]))
    return c


# ---------------------------------------------------------------- strumień UDP
def stream_ports(args, rx_ids):
    """{rx_id: port}: --stream-ports RX1=5001,RX2=5002 albo kolejne od --stream-port."""
    out = {rx: args.stream_port + i for i, rx in enumerate(rx_ids)}
    for item in filter(None, (args.stream_ports or "").split(",")):
        try:
            rx, p = item.split("=", 1)
            out[rx.strip()] = int(p)
        except ValueError:
            sys.exit(f"Złe --stream-ports '{item}' (np. RX1=5001,RX2=5002)")
    if len(set(out.values())) != len(out):
        sys.exit(f"Dwa odbiorniki na tym samym porcie: {out}")
    return out


def open_stream_file(args, lay, port_map, targets, label, person):
    """Plik zapisu strumienia w formacie nagrań: data/<sesja>/<label>/<label>_<osoba>_<NN>.csv
    (kolejny wolny numer, więc --session z istniejącą sesją dopisuje nowy plik zamiast nadpisywać)."""
    session = slug(args.session) if args.session else "stream_" + datetime.now().strftime("%Y%m%d_%H%M")
    sess_dir = os.path.join(args.data, session)
    lab = slug(label) or "live"
    who = slug(person) or "stream"
    os.makedirs(os.path.join(sess_dir, lab), exist_ok=True)
    nn = 1
    while os.path.exists(os.path.join(sess_dir, lab, f"{lab}_{who}_{nn:02d}.csv")):
        nn += 1
    path = os.path.join(sess_dir, lab, f"{lab}_{who}_{nn:02d}.csv")
    f = open(path, "w", buffering=1 << 20)
    f.write("pc_time,label,person,rep,rx,link," + CSI_HEADER + "\n")
    meta_path = os.path.join(sess_dir, "session.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {"created": datetime.now().isoformat()}
    meta.update({"mode": "stream", "baud": args.baud, "ports": port_map, "labels": sorted(set(meta.get("labels", [])) | {label}),
                 "links": links(lay), "stream_targets": {rx: f"udp://{args.stream_host}:{p}" for rx, p in targets.items()},
                 "layout": {k: v for k, v in copy.deepcopy(lay).items() if not k.startswith("_")},
                 "people": sorted(set(meta.get("people", [])) | {person})})
    for k in ("WIFI_CHANNEL", "PACKET_RATE", "WIFI_SSID"):
        if os.environ.get(k):
            meta[k] = os.environ[k]
    json.dump(meta, open(meta_path, "w"), indent=2, ensure_ascii=False)
    return f, path, sess_dir


def close_stream_file(f, path, sess_dir, label, person, t_start, per_link, expected):
    """Zamyka plik i dopisuje wiersz do labels.csv (jak przy zwykłym nagraniu)."""
    f.close()
    dur = max(time.time() - t_start, 1e-6)
    info = {"file": os.path.relpath(path, sess_dir), "label": label, "person": person, "rep": 0,
            "start": datetime.fromtimestamp(t_start).isoformat(timespec="seconds"), "duration_s": round(dur, 2),
            "foreign_packets": sum(s["n"] for l, s in per_link.items() if l not in expected)}
    for l in expected:
        s = per_link.get(l, {"n": 0, "rssi": 0})
        info[f"{l}_pkt_s"] = round(s["n"] / dur, 1)
        info[f"{l}_rssi"] = round(s["rssi"] / s["n"], 1) if s["n"] else ""
    lp = os.path.join(sess_dir, "labels.csv")
    fields = list(info)
    if os.path.exists(lp):
        with open(lp, newline="") as fh:
            fields = next(csv.reader(fh), fields) or fields
    with open(lp, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore", restval="")
        if os.path.getsize(lp) == 0:
            w.writeheader()
        w.writerow(info)
    return dur


def stream(args, lay):
    import socket
    cli = dict(x.split("=", 1) for x in args.rx)
    port_map = resolve_receivers(lay, cli, identify=not args.no_identify)
    reader = MultiReader(port_map, args.baud)
    macs = mac_map(lay)
    # kolejność portów wg layout.json (RX1 -> 5001, RX2 -> 5002), niezależnie od kolejności wykrycia płytek
    order = [n["id"] for n in receivers(lay) if n["id"] in port_map]
    targets = stream_ports(args, order + [r for r in port_map if r not in order])
    print("Sprawdzam nadajniki (2 s)…")
    time.sleep(0.5)
    for (rx, mac), r in sorted(survey(reader, 2.0).items(), key=lambda x: -x[1]):
        print(f"  {rx} ← {mac} ({macs.get(mac, '?? nieznany')}): {r:.0f} pkt/s")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    label, person = args.stream_label, args.person or "-"
    print(f"\n{B}Strumień CSV przez UDP{N} (Ctrl+C kończy):")
    for rx, port in targets.items():
        print(f"  {rx} ({port_map[rx]})  →  udp://{args.stream_host}:{port}")
    print(f"  kolumny: pc_time,label,person,rep,rx,link,{CSI_HEADER}")
    print(f"  odbiór:  .venv/bin/python tools/stream_reader.py --port {next(iter(targets.values()))}")
    print("  zapis:   " + ("wyłączony (--no-save)" if args.no_save else
                         f"{args.data}/{slug(args.session) if args.session else 'stream_<data_godzina>'}/  (wyłączenie: --no-save)"))
    print()
    for i in range(args.countdown, 0, -1):          # opóźnienie startu (--countdown)
        print(f"\r  Start strumienia za {i} s…   ", end="", flush=True)
        time.sleep(1)
    if args.countdown > 0:
        print("\r  Start strumienia.            ", flush=True)
    reader.get_all()                                  # odrzuć to, co zebrało się w trakcie odliczania
    out = None                                        # plik otwierany dopiero teraz: Ctrl+C w odliczaniu nic nie zapisuje
    if not args.no_save:
        out, out_path, sess_dir = open_stream_file(args, lay, port_map, targets, label, person)
        print(f"  Zapis do: {out_path}")
    sent = {rx: 0 for rx in targets}
    sec = {rx: 0 for rx in targets}
    errors = 0
    per_link = {}                                     # statystyki do labels.csv
    t_start = t_sec = time.time()
    try:
        while True:
            if reader.errors:
                raise RuntimeError(f"Błąd portu: {reader.errors}")
            batch = reader.get_all()
            if not batch:
                time.sleep(0.005)
            for t, rx, line in batch:
                lk = link_id(macs, line_mac(line), rx)
                row = f"{t:.6f},{label},{person},0,{rx},{lk},{line}"
                if out:
                    out.write(row + "\n")
                    s = per_link.setdefault(lk, {"n": 0, "rssi": 0})
                    s["n"] += 1; s["rssi"] += line_rssi(line) or 0
                try:
                    sock.sendto(row.encode("ascii", errors="replace"), (args.stream_host, targets[rx]))
                    sent[rx] += 1; sec[rx] += 1
                except OSError:
                    errors += 1  # np. chwilowo pełny bufor — nie zatrzymujemy nagrywania
            now = time.time()
            if now - t_sec >= 1:
                if out:
                    out.flush()                       # na dysku najwyżej 1 s za strumieniem (Ctrl+C/awaria)
                parts = [f"{rx}→:{targets[rx]} {sec[rx] / (now - t_sec):3.0f}/s" for rx in targets]
                print(f"\r  {B}● LIVE{N}  " + "   ".join(parts) + f"   wysłano: {sum(sent.values())}"
                      + (f"  zapis: {out.tell() / 1e6:.1f} MB" if out else "")
                      + (f"  {R}błędy: {errors}{N}" if errors else "") + "   ", end="", flush=True)
                sec = {rx: 0 for rx in targets}
                t_sec = now
    except KeyboardInterrupt:
        pass
    finally:
        reader.stop()
        sock.close()
        print(f"\nKoniec strumienia. Wysłano: " + ", ".join(f"{rx}={n}" for rx, n in sent.items()))
        if out:
            dur = close_stream_file(out, out_path, sess_dir, label, person, t_start, per_link, links(lay))
            print(f"Zapisano {sum(sent.values())} linii ({dur:.0f} s): {out_path}\n"
                  f"  analiza: ./esp.sh analyze {sess_dir}   |   ./esp.sh filters (folder {os.path.basename(sess_dir)})")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--layout", default=default_layout_path())
    ap.add_argument("--rx", action="append", default=[], metavar="RX1=PORT", help="port odbiornika (można wiele)")
    ap.add_argument("-b", "--baud", type=int, default=921600)
    ap.add_argument("--data", default="data")
    ap.add_argument("--session", default=None, help="nazwa sesji (domyślnie data_godzina); istniejąca = dopisywanie")
    ap.add_argument("--person", default=None)
    ap.add_argument("--labels", default=None, help="etykiety po przecinku (domyślnie: pusty + strefy z układu)")
    ap.add_argument("--duration", type=float, default=20, help="długość nagrania [s]")
    ap.add_argument("--countdown", type=int, default=10,
                    help="opóźnienie startu nagrywania/strumienia [s] (domyślnie 10)")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--auto", action="store_true", help="cały plan bez Enter (przerwa = --pause)")
    ap.add_argument("--pause", type=float, default=6)
    ap.add_argument("--min-rate", type=float, default=10)
    ap.add_argument("--no-identify", action="store_true", help="nie rozpoznawaj portów po MAC (bez resetu płytek)")
    ap.add_argument("--no-sound", action="store_true")
    g = ap.add_argument_group("tryb strumieniowy (UDP + zapis do pliku)")
    g.add_argument("--stream", action="store_true", help="ciągle wysyłaj linie CSV przez UDP zamiast nagrywać")
    g.add_argument("--stream-host", default="127.0.0.1", help="adres odbiorcy (domyślnie ten komputer)")
    g.add_argument("--stream-port", type=int, default=5001, help="port pierwszego odbiornika, kolejne +1")
    g.add_argument("--stream-ports", default=None, metavar="RX1=5001,RX2=5002", help="porty ręcznie")
    g.add_argument("--stream-label", default="live", help="wartość kolumny label w strumieniu")
    g.add_argument("--no-save", action="store_true",
                   help="tylko UDP, bez zapisu (domyślnie zapis do data/stream_<data>/ albo --session)")
    args = ap.parse_args()

    lay = load_layout(args.layout)
    if args.stream:
        return stream(args, lay)
    zones = [z["id"] for z in lay["zones_list"]]
    labels = [slug(x) for x in args.labels.split(",")] if args.labels else ["pusty"] + [z.lower() for z in zones]
    spoken = {z.lower(): f"strefa {z[0]} {z[1:]}" for z in zones}
    spoken["pusty"] = "wszyscy wychodzą, pusto"

    session = slug(args.session) if args.session else datetime.now().strftime("%Y%m%d_%H%M")
    sess_dir = os.path.join(args.data, session)
    os.makedirs(sess_dir, exist_ok=True)

    cli = dict(x.split("=", 1) for x in args.rx)
    port_map = resolve_receivers(lay, cli, identify=not args.no_identify)
    print("Odbiorniki: " + ", ".join(f"{r}={p}" for r, p in port_map.items()))
    reader = MultiReader(port_map, args.baud)

    # --- które łącza śledzimy
    macs = mac_map(lay)
    print("Sprawdzam nadajniki (4 s)…")
    time.sleep(1.0)
    rates = survey(reader, 4.0)
    for (rx, mac), r in sorted(rates.items(), key=lambda x: -x[1]):
        name = macs.get(mac, "?? nieznany")
        ph = getattr(survey, "phy", {}).get((rx, mac), "")
        print(f"  {rx} ← {mac} ({name}): {r:.0f} pkt/s" + (f"   prędkość nadawania: {ph}" if ph else ""))
    expected = links(lay)
    seen = {link_id(macs, m, rx) for (rx, m), r in rates.items() if r >= 2}
    track = [l for l in expected if l in seen]
    missing = [l for l in expected if l not in seen]
    if missing:
        unknown = [f"{rx}←{m}" for (rx, m), r in rates.items() if r >= 2 and m not in macs]
        print(f"{Y}Brak danych z łączy: {', '.join(missing)}{N}")
        if unknown:
            print(f"  Widzę nieprzypisane nadajniki: {', '.join(unknown)}\n"
                  f"  Przypisz je: ./esp.sh assign TX1 <MAC>  (albo ./esp.sh register przy podłączonej płytce)")
            # tymczasowo śledź nieznane silne MAC-i, żeby nagranie i tak było użyteczne
            track += [link_id(macs, m, rx) for (rx, m), r in rates.items() if r >= 5 and m not in macs]
        if input("Kontynuować? [t/N] ").lower() not in ("t", "y"):
            reader.stop(); return
    if not track:
        print(f"{R}Brak jakichkolwiek danych CSI.{N}"); reader.stop(); return

    person = slug(args.person or input("Kto jest w strefie (imię)? [osoba1]: ") or "osoba1")

    meta_path = os.path.join(sess_dir, "session.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {"created": datetime.now().isoformat()}
    lay_copy = {k: v for k, v in copy.deepcopy(lay).items() if not k.startswith("_")}
    meta.update({"baud": args.baud, "duration_s": args.duration, "labels": labels, "links": track,
                 "ports": port_map, "layout": lay_copy,
                 "people": sorted(set(meta.get("people", [])) | {person})})
    for k in ("WIFI_CHANNEL", "PACKET_RATE", "WIFI_SSID"):
        if os.environ.get(k):
            meta[k] = os.environ[k]
    json.dump(meta, open(meta_path, "w"), indent=2, ensure_ascii=False)

    audio = Audio(not args.no_sound)
    ctx = {"dir": sess_dir, "macs": macs, "track": track, "spoken": spoken}
    print(f"\n{B}Sesja:{N} {sess_dir}   {B}osoba:{N} {person}   {B}nagranie:{N} {args.duration:g}s   "
          f"{B}łącza:{N} {', '.join(track)}")

    def next_planned():
        c = counts(sess_dir, person)
        for r in range(1, args.reps + 1):
            for a in labels:
                if c.get(a, 0) < r:
                    return a
        return None

    try:
        if args.auto:
            print(f"Tryb automatyczny: {len(labels) * args.reps} nagrań. Ctrl+C przerywa.")
            while (a := next_planned()) is not None:
                record_one(reader, audio, args, ctx, a, person, counts(sess_dir, person).get(a, 0) + 1)
                audio.say("przejdź dalej")
                time.sleep(args.pause)
            audio.say("koniec sesji")
            return
        while True:
            c = counts(sess_dir, person)
            nxt = next_planned()
            print(f"\n{B}Etykiety{N} (osoba: {person}, nagrane/plan):")
            for i, a in enumerate(labels, 1):
                mark = f"{C}← następna{N}" if a == nxt else ""
                print(f"  {i:2d}) {a:<10} {c.get(a, 0)}/{args.reps} {mark}")
            print(f"  {B}Enter{N}=następna  {B}nr{N}=wybierz  {B}+nazwa{N}=nowa  {B}o{N}=osoba  "
                  f"{B}u{N}=usuń ostatnie  {B}q{N}=koniec")
            cmd = input("> ").strip()
            if cmd == "q":
                break
            if cmd == "u":
                last = undo_last(sess_dir)
                print(f"  usunięto {last['file']}" if last else "  nic do usunięcia")
                continue
            if cmd == "o":
                person = slug(input("Nowa osoba: ") or person)
                meta["people"] = sorted(set(meta["people"]) | {person})
                json.dump(meta, open(meta_path, "w"), indent=2, ensure_ascii=False)
                continue
            if cmd.startswith("+"):
                label = slug(cmd[1:])
                if not label:
                    continue
                if label not in labels:
                    labels.append(label)
            elif cmd == "":
                if nxt is None:
                    print("  Plan wykonany! Wybierz numer, żeby nagrać więcej, albo q.")
                    continue
                label = nxt
            elif cmd.isdigit() and 1 <= int(cmd) <= len(labels):
                label = labels[int(cmd) - 1]
            else:
                print("  ?")
                continue
            record_one(reader, audio, args, ctx, label, person, counts(sess_dir, person).get(label, 0) + 1)
    except KeyboardInterrupt:
        print("\nPrzerwano (bieżące nagranie nie zostało zapisane).")
    finally:
        reader.stop()
        print(f"\nDane: {sess_dir}/  →  ./esp.sh analyze {sess_dir}  →  ./esp.sh train {sess_dir}")


if __name__ == "__main__":
    main()
