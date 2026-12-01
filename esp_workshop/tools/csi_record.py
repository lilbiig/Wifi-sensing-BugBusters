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
                        link_id, links, load_layout, mac_map, parse_amp, resolve_receivers, survey)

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
    ap.add_argument("--countdown", type=int, default=3)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--auto", action="store_true", help="cały plan bez Enter (przerwa = --pause)")
    ap.add_argument("--pause", type=float, default=6)
    ap.add_argument("--min-rate", type=float, default=10)
    ap.add_argument("--no-identify", action="store_true", help="nie rozpoznawaj portów po MAC (bez resetu płytek)")
    ap.add_argument("--no-sound", action="store_true")
    args = ap.parse_args()

    lay = load_layout(args.layout)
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
        print(f"  {rx} ← {mac} ({name}): {r:.0f} pkt/s")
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
