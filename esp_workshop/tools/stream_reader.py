#!/usr/bin/env python3
"""Odbiór strumienia CSI z `./esp.sh stream` (UDP) -> zwykły CSV z nagłówkiem.

Każdy datagram to jedna linia CSV w formacie plików z ./esp.sh record. Ten skrypt dopisuje
nagłówek i wypisuje linie na stdout (albo do pliku), więc program czytający CSV może czytać
dane na żywo z potoku:

    .venv/bin/python tools/stream_reader.py --port 5001 | python detektor.py      # RX1
    .venv/bin/python tools/stream_reader.py --port 5002 --out rx2_live.csv         # RX2 do pliku
    .venv/bin/python tools/stream_reader.py --port 5001 --port 5002                # oba w jednym strumieniu

Własny odbiór w Pythonie (bez tego skryptu):

    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 5001))
    while True:
        line = s.recv(65535).decode()      # jedna linia CSV, bez nagłówka (kolumny: HEADER poniżej)
"""
import argparse
import os
import select
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csi_common import CSI_HEADER  # noqa: E402

HEADER = "pc_time,label,person,rep,rx,link," + CSI_HEADER


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, action="append", help="port UDP (można kilka; domyślnie 5001)")
    ap.add_argument("--host", default="127.0.0.1", help="adres nasłuchu (0.0.0.0 = z innych komputerów)")
    ap.add_argument("--out", default=None, help="zapis do pliku zamiast na stdout")
    ap.add_argument("--no-header", action="store_true", help="bez linii nagłówka")
    ap.add_argument("--seconds", type=float, default=None, help="zakończ po tylu sekundach (testy)")
    args = ap.parse_args()
    ports = args.port or [5001]

    socks = []
    for p in ports:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)  # zapas na chwilowe przestoje
        try:
            s.bind((args.host, p))
        except OSError as e:
            sys.exit(f"Nie mogę nasłuchiwać na {args.host}:{p} ({e}). Czy inny program już używa tego portu?")
        socks.append(s)

    out = open(args.out, "w") if args.out else sys.stdout
    print(f"Nasłuch UDP {args.host}:{','.join(map(str, ports))} -> {args.out or 'stdout'}", file=sys.stderr)
    if not args.no_header:
        out.write(HEADER + "\n")
        out.flush()
    n = 0
    t_end = time.time() + args.seconds if args.seconds else None
    try:
        while t_end is None or time.time() < t_end:
            ready, _, _ = select.select(socks, [], [], 0.5)
            for s in ready:
                data = s.recv(65535)
                out.write(data.decode("ascii", errors="replace").rstrip("\n") + "\n")
                n += 1
            if ready:
                out.flush()
    except KeyboardInterrupt:
        pass
    except BrokenPipeError:  # program czytający potok się zakończył
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    finally:
        print(f"Odebrano {n} linii.", file=sys.stderr)
        if args.out:
            out.close()


if __name__ == "__main__":
    main()
