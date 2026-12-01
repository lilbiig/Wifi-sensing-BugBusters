#!/usr/bin/env python3
"""Nagrywanie sesji CSI z etykietami aktywności (siedzi, stoi, skacze, biega...).

Port szeregowy jest otwarty przez całą sesję (bez resetu płytki). Dla każdego
nagrania: komunikat głosowy -> odliczanie -> N sekund nagrania -> sygnał końca.

Struktura wyników:
    data/<sesja>/<aktywnosc>/<aktywnosc>_<osoba>_<NN>.csv
    data/<sesja>/labels.csv      (jedna linia na nagranie: plik, etykieta, osoba, pkt/s, ...)
    data/<sesja>/session.json    (parametry sesji)

Uruchamiaj przez:  ./esp.sh record   (albo ./esp.sh record -- --duration 15 --person ania)
"""
import argparse
import csv
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime

try:
    import serial
except ImportError:
    sys.exit("Brak pyserial — uruchom przez ./esp.sh record")

DEFAULT_ACTIVITIES = "pusty,siedzi,stoi,chodzi,skacze,biega,macha,przysiady"
CSI_HEADER = ("type,role,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,"
              "aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,secondary_channel,"
              "local_timestamp,ant,sig_len,rx_state,real_time_set,real_timestamp,len,CSI_DATA")
ARR_RE = re.compile(r"\[([^\]]*)\]")

B, G, Y, R, C, N = ("\033[1m", "\033[32m", "\033[33m", "\033[31m", "\033[36m", "\033[0m") \
    if sys.stdout.isatty() else ("",) * 6


# ---------------------------------------------------------------- dźwięk
class Audio:
    """macOS: say (głos Zosia) + dźwięki systemowe. Linux: spd-say / espeak-ng + paplay,
    a jeśli ich brak — dzwonek terminala."""
    LINUX_SOUNDS = {"Tink": "audio-volume-change", "Ping": "bell", "Glass": "complete"}

    def __init__(self, enabled):
        self.enabled = enabled
        self.tts = None
        self.player = None
        if not enabled:
            return
        if sys.platform == "darwin" and shutil.which("say"):
            out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
            self.tts = ["say"] + (["-v", "Zosia"] if "Zosia" in out else [])
            self.player = "afplay"
        else:
            if shutil.which("spd-say"):
                self.tts = ["spd-say", "-w", "-l", "pl"]
            elif shutil.which("espeak-ng"):
                self.tts = ["espeak-ng", "-v", "pl"]
            elif shutil.which("espeak"):
                self.tts = ["espeak", "-v", "pl"]
            if shutil.which("paplay") and os.path.isdir("/usr/share/sounds/freedesktop/stereo"):
                self.player = "paplay"

    def say(self, text, wait=False):
        if not (self.enabled and self.tts):
            return
        p = subprocess.Popen(self.tts + [text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if wait:
            p.wait()

    def sound(self, name):
        if not self.enabled:
            return
        if self.player == "afplay":
            path = f"/System/Library/Sounds/{name}.aiff"
        elif self.player == "paplay":
            path = f"/usr/share/sounds/freedesktop/stereo/{self.LINUX_SOUNDS.get(name, 'bell')}.oga"
        else:
            print("\a", end="", flush=True)
            return
        subprocess.Popen([self.player, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- serial w tle
class Reader(threading.Thread):
    """Czyta port bez przerwy, żeby bufor się nie przepełnił. Linie CSI -> kolejka."""

    def __init__(self, port, baud):
        super().__init__(daemon=True)
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, baud, 0.5
        self.ser.dtr = self.ser.rts = False  # bez resetu płytki
        self.ser.open()
        self.q = queue.Queue()
        self.running = True
        self.error = None

    def run(self):
        while self.running:
            try:
                raw = self.ser.readline()
            except Exception as e:  # odłączona płytka itp.
                self.error = e
                break
            if raw.startswith(b"CSI_DATA"):
                self.q.put((time.time(), raw.decode("ascii", errors="replace").strip()))

    def drain(self):
        n = 0
        while True:
            try:
                self.q.get_nowait()
                n += 1
            except queue.Empty:
                return n

    def stop(self):
        self.running = False
        self.ser.close()


def amplitudes(line):
    m = ARR_RE.search(line)
    if not m:
        return None
    v = [int(x) for x in m.group(1).split()]
    return [math.hypot(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)]


def motion_bar(value, scale=4.0, width=30):
    n = min(width, int(value / scale * width))
    color = G if n < width / 3 else (Y if n < 2 * width / 3 else R)
    return color + "█" * n + N + "·" * (width - n)


# ---------------------------------------------------------------- nagranie
def record_one(reader, audio, args, sess_dir, label, person, rep):
    label_dir = os.path.join(sess_dir, label)
    os.makedirs(label_dir, exist_ok=True)
    fname = f"{label}_{person}_{rep:02d}.csv"
    path = os.path.join(label_dir, fname)

    audio.say(f"{label.replace('_', ' ')}. Start za {args.countdown}", wait=True)
    for i in range(args.countdown, 0, -1):
        print(f"\r  {B}{label}{N} — start za {i}…   ", end="", flush=True)
        audio.sound("Tink")
        time.sleep(1)
    reader.drain()
    audio.sound("Ping")

    rows, prev, motion_acc, motion_n = [], None, 0.0, 0
    sec_pkts, rssi_all = 0, []
    t_start = time.time()
    t_sec = t_start
    motion_hist = []
    while True:
        now = time.time()
        if now - t_start >= args.duration:
            break
        if reader.error:
            raise RuntimeError(f"Błąd portu: {reader.error}")
        try:
            t, line = reader.q.get(timeout=0.2)
        except queue.Empty:
            t, line = None, None
        if line:
            rows.append((t, line))
            if args.mac and line.split(",", 3)[2] != args.mac:
                continue
            sec_pkts += 1
            try:
                rssi_all.append(int(line.split(",", 4)[3]))
            except (ValueError, IndexError):
                pass
            a = amplitudes(line)
            if a and prev and len(a) == len(prev):
                motion_acc += sum(abs(x - y) for x, y in zip(a, prev)) / len(a)
                motion_n += 1
            prev = a
        if now - t_sec >= 1:
            mv = motion_acc / motion_n if motion_n else 0.0
            motion_hist.append(mv)
            left = args.duration - (now - t_start)
            print(f"\r  {B}● REC {label}{N} {left:4.1f}s  {sec_pkts:3d} pkt/s  ruch {motion_bar(mv)} {mv:4.2f}  ",
                  end="", flush=True)
            sec_pkts, motion_acc, motion_n = 0, 0.0, 0
            t_sec = now
    t_end = time.time()
    audio.sound("Glass")

    with open(path, "w", newline="") as f:
        f.write("pc_time,label,person,rep," + CSI_HEADER + "\n")
        for t, line in rows:
            f.write(f"{t:.6f},{label},{person},{rep},{line}\n")

    dur = t_end - t_start
    own = [r for r in rows if not args.mac or r[1].split(",", 3)[2] == args.mac]
    info = {
        "file": os.path.relpath(path, sess_dir), "label": label, "person": person, "rep": rep,
        "start": datetime.fromtimestamp(t_start).isoformat(timespec="seconds"),
        "duration_s": round(dur, 2), "packets": len(own), "foreign_packets": len(rows) - len(own),
        "pkt_per_s": round(len(own) / dur, 1) if dur else 0,
        "rssi_mean": round(sum(rssi_all) / len(rssi_all), 1) if rssi_all else "",
        "motion_mean": round(sum(motion_hist) / len(motion_hist), 3) if motion_hist else "",
    }
    lp = os.path.join(sess_dir, "labels.csv")
    new = not os.path.exists(lp)
    with open(lp, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(info))
        if new:
            w.writeheader()
        w.writerow(info)

    ok = info["pkt_per_s"] >= args.min_rate
    status = f"{G}OK{N}" if ok else f"{R}MAŁO PAKIETÓW — sprawdź nadajnik{N}"
    print(f"\r  ✔ {fname}: {info['packets']} pkt, {info['pkt_per_s']} pkt/s, "
          f"RSSI {info['rssi_mean']}, ruch {info['motion_mean']}  {status}" + " " * 20)
    return path, info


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


def slug(s):
    s = s.strip().lower()
    for a, b in zip("ąćęłńóśźż", "acelnoszz"):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9_]+", "_", s).strip("_")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-p", "--port", required=True)
    ap.add_argument("-b", "--baud", type=int, default=921600)
    ap.add_argument("--data", default="data", help="katalog główny danych")
    ap.add_argument("--session", default=None, help="nazwa sesji (domyślnie data_godzina); istniejąca = dopisywanie")
    ap.add_argument("--person", default=None, help="kto wykonuje aktywność")
    ap.add_argument("--activities", default=DEFAULT_ACTIVITIES, help="lista etykiet po przecinku")
    ap.add_argument("--duration", type=float, default=10, help="długość jednego nagrania [s]")
    ap.add_argument("--countdown", type=int, default=3)
    ap.add_argument("--reps", type=int, default=3, help="planowana liczba powtórzeń każdej aktywności")
    ap.add_argument("--auto", action="store_true", help="cały plan bez naciskania Enter (przerwa = --pause)")
    ap.add_argument("--pause", type=float, default=5, help="przerwa między nagraniami w trybie --auto [s]")
    ap.add_argument("--location", default="", help="opis ustawienia (np. 'sala 1, płytki 3 m')")
    ap.add_argument("--min-rate", type=float, default=10)
    ap.add_argument("--mac", default=None, help="MAC nadajnika (domyślnie wykrywany: najczęstszy)")
    ap.add_argument("--no-sound", action="store_true")
    args = ap.parse_args()

    activities = [slug(a) for a in args.activities.split(",") if a.strip()]
    session = slug(args.session) if args.session else datetime.now().strftime("%Y%m%d_%H%M")
    sess_dir = os.path.join(args.data, session)
    os.makedirs(sess_dir, exist_ok=True)

    person = slug(args.person or input("Kto wykonuje aktywności (imię)? [osoba1]: ") or "osoba1")
    location = args.location or input("Opis ustawienia (pokój, odległość płytek) [Enter = pomiń]: ")

    meta_path = os.path.join(sess_dir, "session.json")
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {"created": datetime.now().isoformat()}
    meta.update({"port": args.port, "baud": args.baud, "duration_s": args.duration,
                 "activities": activities, "location": location or meta.get("location", ""),
                 "people": sorted(set(meta.get("people", [])) | {person})})
    for k in ("WIFI_CHANNEL", "PACKET_RATE", "WIFI_SSID"):
        if os.environ.get(k):
            meta[k] = os.environ[k]
    json.dump(meta, open(meta_path, "w"), indent=2, ensure_ascii=False)

    audio = Audio(not args.no_sound)
    reader = Reader(args.port, args.baud)
    reader.start()

    print(f"\n{B}Sesja:{N} {sess_dir}   {B}osoba:{N} {person}   {B}nagranie:{N} {args.duration:g}s")
    print("Sprawdzam, czy płyną dane CSI (3 s)…")
    time.sleep(0.5); reader.drain(); time.sleep(3)
    macs = {}
    while True:
        try:
            _, line = reader.q.get_nowait()
        except queue.Empty:
            break
        m = line.split(",", 3)[2]
        macs[m] = macs.get(m, 0) + 1
    n = sum(macs.values())
    if macs:
        print("Nadawcy: " + ", ".join(f"{m} ({c / 3:.0f}/s)" for m, c in sorted(macs.items(), key=lambda x: -x[1])))
    args.mac = args.mac or (max(macs, key=macs.get) if macs else None)
    if args.mac:
        print(f"Nadajnik: {args.mac}  (statystyki liczą tylko jego pakiety; w plikach zapisywane jest wszystko)")
    if n == 0:
        print(f"{R}Brak linii CSI_DATA.{N} Czy to port ODBIORNIKA? Czy nadajnik jest zasilony? Baud={args.baud}?")
        if input("Kontynuować mimo to? [t/N] ").lower() not in ("t", "y"):
            reader.stop(); return
    else:
        rate = macs.get(args.mac, 0) / 3
        print(f"{G}OK{N}: ~{rate:.0f} pkt/s od nadajnika" + (f"  {Y}(mało — zmień kanał / przybliż płytki){N}" if rate < 15 else ""))

    # plan: każda aktywność po kolei, `reps` razy (przeplatane — mniej wpływu dryfu)
    plan = [a for _ in range(args.reps) for a in activities]

    def next_planned():
        c = counts(sess_dir, person)
        done = {a: c.get(a, 0) for a in activities}
        for r in range(1, args.reps + 1):
            for a in activities:
                if done[a] < r:
                    return a
        return None

    try:
        if args.auto:
            print(f"\nTryb automatyczny: {len(plan)} nagrań, przerwa {args.pause:g}s. Ctrl+C przerywa.")
            while (a := next_planned()) is not None:
                rep = counts(sess_dir, person).get(a, 0) + 1
                record_one(reader, audio, args, sess_dir, a, person, rep)
                audio.say("przerwa")
                time.sleep(args.pause)
            audio.say("koniec sesji")
            return

        while True:
            c = counts(sess_dir, person)
            nxt = next_planned()
            print(f"\n{B}Aktywności{N} (osoba: {person}, nagrane/plan):")
            for i, a in enumerate(activities, 1):
                mark = f"{C}← następna{N}" if a == nxt else ""
                print(f"  {i:2d}) {a:<14} {c.get(a, 0)}/{args.reps} {mark}")
            print(f"  {B}Enter{N}=nagraj następną  {B}nr{N}=wybierz  {B}+nazwa{N}=nowa aktywność  "
                  f"{B}o{N}=zmień osobę  {B}u{N}=usuń ostatnie  {B}q{N}=koniec")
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
                a = slug(cmd[1:])
                if not a:
                    continue
                if a not in activities:
                    activities.append(a)
                    meta["activities"] = activities
                    json.dump(meta, open(meta_path, "w"), indent=2, ensure_ascii=False)
                label = a
            elif cmd == "":
                if nxt is None:
                    print("  Plan wykonany! Wybierz numer, żeby nagrać więcej, albo q.")
                    continue
                label = nxt
            elif cmd.isdigit() and 1 <= int(cmd) <= len(activities):
                label = activities[int(cmd) - 1]
            else:
                print("  ?")
                continue
            rep = counts(sess_dir, person).get(label, 0) + 1
            record_one(reader, audio, args, sess_dir, label, person, rep)
    except KeyboardInterrupt:
        print("\nPrzerwano (bieżące nagranie nie zostało zapisane).")
    finally:
        reader.stop()
        print(f"\nDane: {sess_dir}/  →  analiza: ./esp.sh analyze {sess_dir}")


if __name__ == "__main__":
    main()
