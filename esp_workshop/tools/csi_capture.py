#!/usr/bin/env python3
"""Czyta linie CSI_DATA z portu szeregowego ESP32, zapisuje do CSV i pokazuje
liczbę pakietów na sekundę. Ctrl+C kończy.

    python tools/csi_capture.py -p /dev/cu.usbserial-0001 -b 921600 -o data/test.csv
"""
import argparse
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("Brak pyserial: pip install pyserial (albo uruchom przez ./esp.sh capture)")

HEADER = ("type,role,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,"
          "aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,secondary_channel,"
          "local_timestamp,ant,sig_len,rx_state,real_time_set,real_timestamp,len,CSI_DATA")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-p", "--port", required=True)
    ap.add_argument("-b", "--baud", type=int, default=921600)
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("-t", "--time", type=float, default=0, help="czas zapisu w sekundach (0 = do Ctrl+C)")
    args = ap.parse_args()

    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = args.port, args.baud, 1
    ser.dtr = ser.rts = False  # nie resetuj płytki przy otwarciu
    ser.open()

    total = sec_count = other = 0
    rssi_sum = 0
    t0 = t_sec = time.time()
    print(f"Zapis do {args.out}  (port {args.port} @ {args.baud}) — Ctrl+C kończy")
    with open(args.out, "w") as f:
        f.write("pc_time," + HEADER + "\n")
        try:
            while True:
                raw = ser.readline()
                now = time.time()
                if raw:
                    line = raw.decode("ascii", errors="replace").strip()
                    if line.startswith("CSI_DATA"):
                        f.write(f"{now:.6f},{line}\n")
                        total += 1
                        sec_count += 1
                        parts = line.split(",", 4)
                        try:
                            rssi_sum += int(parts[3])
                        except (IndexError, ValueError):
                            pass
                    elif line:
                        other += 1
                if now - t_sec >= 1:
                    avg = rssi_sum / sec_count if sec_count else float("nan")
                    status = "OK" if sec_count else "BRAK CSI_DATA"
                    print(f"\r[{now - t0:6.1f}s] {sec_count:4d} pkt/s  RSSI≈{avg:6.1f}  "
                          f"razem={total}  inne linie={other}  {status}   ", end="", flush=True)
                    sec_count = rssi_sum = 0
                    t_sec = now
                if args.time and now - t0 >= args.time:
                    break
        except KeyboardInterrupt:
            pass
    ser.close()
    print(f"\nZapisano {total} pomiarów do {args.out}")
    if total == 0:
        print("Brak danych: sprawdź czy to port ODBIORNIKA, czy nadajnik jest włączony i czy baud "
              f"({args.baud}) zgadza się z CONSOLE_BAUD w csi.conf.")


if __name__ == "__main__":
    main()
