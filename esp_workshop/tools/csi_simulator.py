#!/usr/bin/env python3
"""Symulator odbiorników CSI — do testów bez płytek (UPROSZCZONA fizyka, nie zastępuje pomiarów!).

Człowiek w punkcie p zaburza łącze TX–RX tym mocniej, im bliżej jest linii łącza
(elipsa Fresnela) + słabszy wpływ w całym pokoju (odbicia). Wzór zaburzenia po podnośnych
zależy od pozycji (to daje "odcisk palca" strefy).

  # 1) wirtualne porty szeregowe, osoba chodzi po strefach wg harmonogramu
  csi_simulator.py serve --layout layout.json [--schedule "pusty:15,A1:10,C2:10"] [--rate 40]
     -> wypisuje porty, np. RX1=/dev/ttys005 ; potem: ./esp.sh live -- --rx RX1=/dev/ttys005 -b 115200 --no-identify

  # 2) od razu gotowa sesja nagrań (format jak ./esp.sh record) do testu analyze/train
  csi_simulator.py session --layout layout.json --out data/sym --reps 3 --duration 20
"""
import argparse
import json
import math
import os
import random
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csi_common import CSI_HEADER, links, load_layout, node, receivers  # noqa: E402

NULL_SC = [0] + list(range(27, 38))


class World:
    def __init__(self, lay, seed=1):
        self.lay = lay
        self.rng = np.random.default_rng(seed)
        self.links = links(lay)
        self.base = {}
        for l in self.links:
            b = self.rng.uniform(8, 28, 64)
            b[NULL_SC] = 0
            self.base[l] = b
        self.mac = {n["id"]: (n.get("mac") or "02:00:00:00:00:%02X" % i) for i, n in enumerate(lay["nodes"])}
        self.phase = self.rng.uniform(0, 2 * math.pi, 64)

    def geom(self, l):
        t, r = (node(self.lay, x) for x in l.split(">"))
        return (t["x"], t["y"]), (r["x"], r["y"])

    def amp(self, l, p, t, moving):
        b = self.base[l]
        if p is None:
            infl = 0.0
            pat = 0
        else:
            (tx, ty), (rx, ry) = self.geom(l)
            e = math.hypot(p[0] - tx, p[1] - ty) + math.hypot(p[0] - rx, p[1] - ry) - math.hypot(tx - rx, ty - ry)
            infl = 0.85 * math.exp(-(e / 0.7) ** 2) + 0.12
            sc = np.arange(64)
            pat = np.sin(2 * math.pi * (sc * 0.07 + p[0] * 0.45 + p[1] * 0.8) + self.phase)
        a = b * (1 + infl * 0.35 * pat)
        if p is not None:
            a = a + infl * (2.5 if moving else 0.8) * self.rng.normal(0, 1, 64) * (b > 0)
        a = a + self.rng.normal(0, 0.35, 64) * (b > 0)
        return np.clip(a, 0, None)

    def line(self, l, a, role="AP"):
        tx = l.split(">")[0]
        vals = []
        for v in a:
            vals += [int(round(v * 0.6)), int(round(v * 0.8))]
        rssi = -45 - int(self.rng.integers(0, 6))
        return (f"CSI_DATA,{role},{self.mac[tx]},{rssi},11,1,7,0,0,0,0,0,0,0,-95,0,6,0,{int(time.time() * 1e6) % 10**9},"
                f"0,0,0,0,0.0,128,[{' '.join(map(str, vals))} ]")


def zone_center(lay, zid):
    z = next(q for q in lay["zones_list"] if q["id"].lower() == zid.lower())
    return ((z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2), z


def wander(lay, zid, rng, t):
    """Pozycja osoby w strefie: powolne krążenie + drobne ruchy."""
    if zid in (None, "pusty"):
        return None
    (cx, cy), z = zone_center(lay, zid)
    rx, ry = (z["x1"] - z["x0"]) * 0.3, (z["y1"] - z["y0"]) * 0.3
    return (cx + rx * math.sin(t * 0.7) + rng.normal(0, 0.05), cy + ry * math.cos(t * 0.5) + rng.normal(0, 0.05))


def cmd_session(lay, args):
    W = World(lay, args.seed)
    rng = np.random.default_rng(args.seed + 7)
    labels = ["pusty"] + [z["id"].lower() for z in lay["zones_list"]]
    os.makedirs(args.out, exist_ok=True)
    rows_labels = []
    t0 = 1.8e9
    for person in args.people.split(","):
        for rep in range(1, args.reps + 1):
            for lab in labels:
                d = os.path.join(args.out, lab); os.makedirs(d, exist_ok=True)
                fn = f"{lab}_{person}_{rep:02d}.csv"
                with open(os.path.join(d, fn), "w") as f:
                    f.write("pc_time,label,person,rep,rx,link," + CSI_HEADER + "\n")
                    n = int(args.duration * args.rate)
                    for i in range(n):
                        t = i / args.rate
                        p = wander(lay, lab, rng, t + rep * 10)
                        for l in W.links:
                            if rng.random() < 0.1:  # gubione pakiety
                                continue
                            rx = l.split(">")[1]
                            ts = t0 + t + rng.uniform(0, 0.004)
                            f.write(f"{ts:.6f},{lab},{person},{rep},{rx},{l},{W.line(l, W.amp(l, p, t, True))}\n")
                t0 += args.duration + 5
                rows_labels.append(fn)
    lay_copy = {k: v for k, v in lay.items() if not k.startswith("_")}
    json.dump({"links": W.links, "layout": lay_copy, "simulated": True}, open(os.path.join(args.out, "session.json"), "w"),
              indent=2, ensure_ascii=False)
    print(f"✔ Symulowana sesja: {args.out} ({len(rows_labels)} nagrań, łącza {', '.join(W.links)})")


def cmd_serve(lay, args):
    W = World(lay, args.seed)
    rng = np.random.default_rng(args.seed + 3)
    ptys = {}
    for r in receivers(lay):
        m, s = os.openpty()
        ptys[r["id"]] = (m, r["role"].upper())
        print(f"{r['id']}={os.ttyname(s)}", flush=True)
    sched = [(x.split(":")[0], float(x.split(":")[1])) for x in args.schedule.split(",")]
    print(f"MAC nadajników: " + ", ".join(f"{n['id']}={W.mac[n['id']]}" for n in lay["nodes"] if n["role"] == "sta"),
          flush=True)
    t0 = time.time()
    total = sum(d for _, d in sched)
    cur = None
    while args.time <= 0 or time.time() - t0 < args.time:
        t = time.time() - t0
        tt = t % total if args.loop else min(t, total - 1e-3)
        acc = 0
        for zid, d in sched:
            acc += d
            if tt < acc:
                break
        if zid != cur:
            cur = zid
            print(f"[{t:6.1f}s] osoba: {zid}", flush=True)
        p = wander(lay, zid, rng, t)
        for l in W.links:
            rx = l.split(">")[1]
            m, role = ptys[rx]
            if rng.random() > 0.1:
                try:
                    os.write(m, (W.line(l, W.amp(l, p, t, True), role) + "\n").encode())
                except OSError:
                    pass
        time.sleep(1 / args.rate)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--layout", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "layout.json"))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rate", type=float, default=40, help="pakiety/s na łącze")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("session"); s.add_argument("--out", required=True); s.add_argument("--reps", type=int, default=3)
    s.add_argument("--duration", type=float, default=20); s.add_argument("--people", default="sym1,sym2")
    v = sub.add_parser("serve"); v.add_argument("--schedule", default="pusty:20,A1:10,B1:10,C1:10,C2:10,B2:10,A2:10")
    v.add_argument("--time", type=float, default=0, help="czas działania [s], 0 = bez końca")
    v.add_argument("--loop", action="store_true")
    args = ap.parse_args()
    lay = load_layout(args.layout)
    {"session": cmd_session, "serve": cmd_serve}[args.cmd](lay, args)


if __name__ == "__main__":
    main()
