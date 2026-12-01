#!/usr/bin/env python3
"""Zarządzanie układem pomieszczenia (layout.json).

    layout_tool.py show                       # tabela + rysunek layout.png
    layout_tool.py register --port P [--role sta] [--node TX1]   # MAC płytki -> węzeł
    layout_tool.py assign TX1 AA:BB:CC:DD:EE:FF                  # ręczne przypisanie MAC
    layout_tool.py use layouts/1tx_2rx.json                      # skopiuj szablon do layout.json
"""
import argparse
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csi_common import (default_layout_path, links, load_layout, node, read_mac, receivers,  # noqa: E402
                        save_layout, transmitters)


def draw(lay, out, scores=None, ax=None):
    """Plan pomieszczenia: strefy, węzły, łącza (z pasem ~strefy Fresnela)."""
    import matplotlib
    if ax is None:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    own = ax is None
    if own:
        fig, ax = plt.subplots(figsize=(8, 8 * lay["room"]["height_m"] / lay["room"]["width_m"] + 0.6))
    W, H = lay["room"]["width_m"], lay["room"]["height_m"]
    ax.add_patch(Rectangle((0, 0), W, H, fill=False, lw=2, color="black"))
    for z in lay["zones_list"]:
        ax.add_patch(Rectangle((z["x0"], z["y0"]), z["x1"] - z["x0"], z["y1"] - z["y0"],
                               fill=False, ls="--", lw=0.8, color="gray"))
        ax.text((z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2, z["id"], ha="center", va="center",
                color="gray", fontsize=14, alpha=0.6)
    for l in links(lay):
        t, r = (node(lay, x) for x in l.split(">"))
        ax.plot([t["x"], r["x"]], [t["y"], r["y"]], color="tab:orange", lw=8, alpha=0.15, solid_capstyle="round")
        ax.plot([t["x"], r["x"]], [t["y"], r["y"]], color="tab:orange", lw=1.5)
        ax.text((t["x"] + r["x"]) / 2, (t["y"] + r["y"]) / 2, l, fontsize=8, color="tab:orange",
                ha="center", va="bottom")
    for n in lay["nodes"]:
        rx = n["role"] != "sta"
        ax.plot(n["x"], n["y"], marker="s" if rx else "^", ms=14, color="tab:blue" if rx else "tab:red")
        ax.annotate(f"{n['id']} ({n['role']})" + ("" if n.get("mac") else "\nMAC ?"), (n["x"], n["y"]),
                    textcoords="offset points", xytext=(0, 12), ha="center", fontsize=9)
    ax.set_xlim(-0.5, W + 0.5); ax.set_ylim(-0.5, H + 0.5)
    ax.set_aspect("equal"); ax.set_xlabel("x [m]"); ax.set_ylabel("y [m]")
    ax.set_title(f"{lay['room'].get('name', '')}  —  ▲ nadajnik  ■ odbiornik  — łącze")
    if own:
        fig.tight_layout(); fig.savefig(out, dpi=110); plt.close(fig)


def cmd_show(lay, args):
    print(f"Układ: {lay['_path']}  pokój {lay['room']['width_m']}×{lay['room']['height_m']} m")
    for n in lay["nodes"]:
        print(f"  {n['id']:<5} {n['role']:<8} ({n['x']:.1f}, {n['y']:.1f})  MAC={n.get('mac') or '— (./esp.sh register)'}")
    print("Łącza: " + ", ".join(links(lay)))
    print("Strefy: " + ", ".join(z["id"] for z in lay["zones_list"]))
    out = os.path.join(os.path.dirname(lay["_path"]), "layout.png")
    draw(lay, out)
    print(f"Rysunek: {out}")


def cmd_register(lay, args):
    print(f"Odczytuję MAC z {args.port}…")
    mac = read_mac(args.port)
    if not mac:
        sys.exit("Nie udało się odczytać MAC (port zajęty? płytka podłączona?)")
    print(f"MAC płytki: {mac}")
    cands = [n for n in lay["nodes"] if (not args.role or n["role"] == args.role or
                                         (args.role in ("ap", "passive") and n["role"] in ("ap", "passive")))]
    already = [n for n in lay["nodes"] if n.get("mac") == mac]
    if args.node:
        target = node(lay, args.node)
    elif len(cands) == 1:
        target = cands[0]
    else:
        print("Którym węzłem z układu jest ta płytka?")
        for i, n in enumerate(cands, 1):
            mark = " ← obecnie ta płytka" if n in already else (" (ma już MAC)" if n.get("mac") else "")
            print(f"  {i}) {n['id']} ({n['role']}, x={n['x']}, y={n['y']}){mark}")
        print("  Enter) pomiń")
        k = input("> ").strip()
        if not k:
            return
        target = cands[int(k) - 1]
    for n in already:
        n["mac"] = None
    target["mac"] = mac
    save_layout(lay)
    print(f"✔ {target['id']} = {mac}  (zapisano w {lay['_path']}). Podpisz płytkę markerem: {target['id']}")


def cmd_assign(lay, args):
    n = node(lay, args.node)
    n["mac"] = args.mac.upper()
    save_layout(lay)
    print(f"✔ {n['id']} = {n['mac']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layout", default=default_layout_path())
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    r = sub.add_parser("register"); r.add_argument("--port", required=True); r.add_argument("--role"); r.add_argument("--node")
    a = sub.add_parser("assign"); a.add_argument("node"); a.add_argument("mac")
    u = sub.add_parser("use"); u.add_argument("template")
    args = ap.parse_args()

    if args.cmd == "use":
        shutil.copy(args.template, args.layout)
        print(f"✔ {args.template} -> {args.layout}. Popraw wymiary i pozycje (metry), potem ./esp.sh layout")
        return
    lay = load_layout(args.layout)
    {"show": cmd_show, "register": cmd_register, "assign": cmd_assign}[args.cmd](lay, args)


if __name__ == "__main__":
    main()
