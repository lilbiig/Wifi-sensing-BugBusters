#!/usr/bin/env python3
"""Mapa na żywo: gdzie w pomieszczeniu jest człowiek.

Dwie metody naraz:
  1. GEOMETRYCZNA (RTI) — nie wymaga treningu, tylko kalibracji pustego pokoju i pozycji płytek
     z layout.json. Każde łącze zaburzone ponad normę "zapala" elipsę wokół swojej linii TX–RX.
     To podejście skaluje się na budynek: wystarczy narysować AP na planie.
  2. MODEL (opcjonalnie, --model) — klasyfikator stref wytrenowany w TYM pomieszczeniu
     (./esp.sh train). Dokładniejszy, ale trzeba go uczyć dla każdego miejsca.

    ./esp.sh live                                  # kalibracja 15 s pustego pokoju na starcie
    ./esp.sh live -- --model data/sala1/model.joblib   # baza + model z treningu
    ./esp.sh live -- --calib data/sala1            # baza z nagrań "pusty" tej sesji

Stan co 0.5 s trafia do live_state.json (dla przyszłej aplikacji ochrony / planu budynku).
"""
import argparse
import collections
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csi_common import (MultiReader, default_layout_path, line_mac, link_id, links, load_layout,  # noqa: E402
                        mac_map, node, parse_amp, resolve_receivers)
from csi_features import (active_mask, calib_stats, link_metrics, link_score, min_packets,  # noqa: E402
                          resample, rti_image, window_features)


class Live:
    def __init__(self, args, lay=None):
        self.args = args
        self.lay = lay or load_layout(args.layout)
        self.clock = time.time  # przy odtwarzaniu nagrań podmieniany na zegar z nagrania
        cfg = self.lay.get("live", {})
        self.window = args.window or cfg.get("window_s", 2.0)
        self.fresnel = cfg.get("fresnel_width_m", 0.6)
        self.th_presence = cfg.get("presence_threshold", 3.0)
        self.crowd_factor = cfg.get("crowd_factor", 2.5)
        self.ref_one = None  # suma zaburzeń łączy dla 1 osoby (z treningu); bez niej brak alarmu tłumu
        self.fs = args.fs
        self.macs = mac_map(self.lay)
        self.model = None
        if args.model:
            import joblib
            self.model = joblib.load(args.model)
            self.links = self.model["links"]
            self.masks, self.base = self.model["masks"], self.model["base"]
            self.window = self.model["window"]
            self.ref_one = self.model.get("ref_one_person")
            self.fs = self.model["fs"]
        else:
            self.links = links(self.lay)
            self.masks = self.base = None
        self.geoms = {}
        for l in self.links:
            t, r = l.split(">")
            try:
                tn, rn = node(self.lay, t), node(self.lay, r)
                self.geoms[l] = ((tn["x"], tn["y"]), (rn["x"], rn["y"]))
            except StopIteration:
                pass  # łącze z nieprzypisanym MAC — bez geometrii
        W, H = self.lay["room"]["width_m"], self.lay["room"]["height_m"]
        self.X, self.Y = np.meshgrid(np.linspace(0, W, 120), np.linspace(0, H, int(120 * H / W)))
        self.buf = {l: collections.deque() for l in self.links}
        self.state = {}
        self.smooth_n = max(1, int(round(getattr(args, "smooth", 0) / 0.5)))  # krok = 0,5 s
        self.proba_hist = collections.deque(maxlen=self.smooth_n)
        self.truth = None  # (etykieta, tekst) przy odtwarzaniu nagrań

    def reset(self):
        """Nowe nagranie / przerwa w danych: czyści bufory i historię wygładzania."""
        for d in self.buf.values():
            d.clear()
        self.proba_hist.clear()

    # ------------------------------------------------------------ dane
    def ingest(self, items):
        now = self.clock()
        for t, rx, line in items:
            l = link_id(self.macs, line_mac(line), rx)
            if l in self.buf:
                a = parse_amp(line)
                if a:
                    self.buf[l].append((t, a))
        keep = max(self.window + 1.0, 4.0)
        for d in self.buf.values():
            while d and d[0][0] < now - keep:
                d.popleft()

    def current_windows(self):
        now = self.clock()
        grid = np.arange(now - self.window, now, 1 / self.fs)
        wins, rates = {}, {}
        for l, d in self.buf.items():
            pts = [(t, a) for t, a in d if t >= now - self.window - 0.5]
            rates[l] = sum(1 for t, _ in pts if t >= now - 1.0)
            if sum(1 for t, _ in pts if t >= now - self.window) < min_packets(self.window):
                continue
            t = np.array([p[0] for p in pts]); a = np.array([p[1] for p in pts], dtype=np.float32)
            wins[l] = resample(t, a[:, self.masks[l]] if self.masks else a, grid)
        return wins, rates

    def calibrate_live(self, reader, seconds):
        from audio import Audio
        au = Audio(not self.args.no_sound)
        if self.args.calib_delay > 0:
            au.say(f"Kalibracja za {self.args.calib_delay:.0f} sekund. Wszyscy wychodzą ze strefy.")
            for i in range(int(self.args.calib_delay), 0, -1):
                print(f"\rKALIBRACJA za {i:2d} s — wszyscy poza strefę między płytkami!   ", end="", flush=True)
                time.sleep(1)
            print()
        au.say("Kalibracja. Nie ruszać się.")
        reader.get_all()
        print(f"\nKALIBRACJA: wszyscy poza strefą między płytkami przez {seconds:.0f} s…")
        t_end = time.time() + seconds
        store = {l: [] for l in self.links}
        while time.time() < t_end:
            for t, rx, line in reader.get_all():
                l = link_id(self.macs, line_mac(line), rx)
                if l in store:
                    a = parse_amp(line)
                    if a:
                        store[l].append((t, a))
            time.sleep(0.1)
            print(f"\r  zostało {t_end - time.time():4.1f} s  " +
                  "  ".join(f"{l}: {len(v)} pkt" for l, v in store.items()), end="", flush=True)
        print()
        missing = [l for l, v in store.items() if len(v) < 20]
        if missing:
            raise SystemExit(f"Za mało danych z łączy {missing} — sprawdź nadajniki / ./esp.sh layout (MAC).")
        keep_masks = self.masks
        self.masks, self.base = {}, {}
        for l, v in store.items():
            t = np.array([p[0] for p in v]); a = np.array([p[1] for p in v], dtype=np.float32)
            # z modelem: ta sama maska podnośnych co przy treningu (inaczej inne wymiary cech)
            m = keep_masks[l] if keep_masks and l in keep_masks else active_mask(a)
            mean = a[:, m].mean(axis=0)
            mets = []
            for s in np.arange(t[0], t[-1] - self.window, self.window / 2):
                g = np.arange(s, s + self.window, 1 / self.fs)
                _, sh, mo = link_metrics(resample(t, a[:, m], g), mean)
                mets.append((sh, mo))
            self.masks[l] = m
            self.base[l] = {"mean": mean, "cal": calib_stats(mets) if len(mets) > 1 else
                            {"shift_mu": 0, "shift_sd": 0.05, "motion_mu": 0, "motion_sd": 0.05}}
        print("✔ Kalibracja gotowa")
        au.say("Kalibracja zakończona. Można wchodzić.")

    # ------------------------------------------------------------ analiza
    def step(self):
        wins, rates = self.current_windows()
        scores = {}
        for l, w in wins.items():
            _, sh, mo = link_metrics(w, self.base[l]["mean"])
            scores[l] = link_score(sh, mo, self.base[l]["cal"])
        img = rti_image(scores, self.geoms, self.X, self.Y, self.fresnel)
        total = sum(scores.values())
        pos = None
        if scores and max(scores.values()) >= self.th_presence:
            thr = img.max() * 0.8
            m = img >= thr
            pos = (float((self.X * img * m).sum() / (img * m).sum()), float((self.Y * img * m).sum() / (img * m).sum()))
        zone = None
        if self.model and len(wins) == len(self.links):
            f = window_features(wins, self.links, self.base)[None]
            self.proba_hist.append(self.model["model"].predict_proba(f)[0])
            p = np.mean(self.proba_hist, axis=0)  # wygładzanie: średnia z ostatnich --smooth sekund
            k = int(np.argmax(p))
            zone = {"id": str(self.model["model"].classes_[k]), "p": float(p[k]),
                    "all": {str(c): round(float(q), 3) for c, q in zip(self.model["model"].classes_, p)}}
        crowd = total / self.ref_one if self.ref_one else None
        if crowd is not None and crowd >= self.crowd_factor:
            where = f" — strefa {zone['id'].upper()}" if zone and zone["id"] != "pusty" else ""
            status = f"ALARM: zaburzenie {crowd:.1f}× większe niż 1 osoba (zgromadzenie?){where}"
        elif zone and zone["id"] != "pusty" and zone["p"] >= 0.5:
            status = f"Obecność — strefa {zone['id'].upper()} ({zone['p'] * 100:.0f}%)"
        elif pos:
            status = "Obecność wykryta"
        elif len(wins) < len(self.links):
            status = "Brak danych z części łączy"
        else:
            status = "Pusto"
        self.state = {"time": self.clock(), "status": status, "position_m": pos, "zone": zone,
                      "total_disturbance": round(total, 2),
                      "vs_one_person": round(crowd, 2) if crowd is not None else None,
                      "links": {l: {"score": round(scores.get(l, 0.0), 2), "pkt_s": rates.get(l, 0)} for l in self.links}}
        if getattr(self.args, "state_out", None):
            tmp = self.args.state_out + ".tmp"
            with open(tmp, "w") as fjs:
                json.dump(self.state, fjs, ensure_ascii=False)
            os.replace(tmp, self.args.state_out)
        return img, scores

    # ------------------------------------------------------------ rysowanie
    def setup_plot(self, headless):
        import matplotlib
        if headless:
            matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from layout_tool import draw
        self.plt = plt
        W, H = self.lay["room"]["width_m"], self.lay["room"]["height_m"]
        self.fig, (self.ax, self.axb) = plt.subplots(1, 2, figsize=(13, 6), gridspec_kw={"width_ratios": [3, 1.2]})
        self.im = self.ax.imshow(np.zeros_like(self.X), extent=[0, W, 0, H], origin="lower", cmap="inferno",
                                 vmin=0, vmax=max(self.th_presence * 3, 5), alpha=0.85, zorder=0)
        draw(self.lay, None, ax=self.ax)
        self.ax.title.set_fontsize(9)
        self.fig.subplots_adjust(top=0.80)
        self.zone_patches = []
        self.pos_mark, = self.ax.plot([], [], "o", ms=26, mfc="none", mec="cyan", mew=3, zorder=5)
        self.title = self.fig.suptitle("", fontsize=14, y=0.97)
        self.fig.colorbar(self.im, ax=self.ax, fraction=0.03, label="zaburzenie")

    def render(self, img, scores):
        from matplotlib.patches import Rectangle
        self.im.set_data(img)
        self.im.set_clim(0, max(self.th_presence * 2, float(img.max())))
        st = self.state
        if st.get("position_m"):
            self.pos_mark.set_data([st["position_m"][0]], [st["position_m"][1]])
        else:
            self.pos_mark.set_data([], [])
        z = st.get("zone")
        for p_ in getattr(self, "zone_patches", []):
            p_.remove()
        self.zone_patches = []
        if z and z["id"] != "pusty":
            zz = next((q for q in self.lay["zones_list"] if q["id"].lower() == z["id"].lower()), None)
            for x0, y0, x1, y1 in ([(zz["x0"], zz["y0"], zz["x1"], zz["y1"])] if zz else []):
                self.zone_patches.append(self.ax.add_patch(Rectangle(
                    (x0, y0), x1 - x0, y1 - y0, fill=False, lw=4, ec="lime", alpha=min(1, 0.3 + z["p"]), zorder=6)))
        self.axb.clear()
        names = list(self.links)
        vals = [scores.get(l, 0) for l in names]
        self.axb.barh(names, vals, color=["tab:red" if v >= self.th_presence else "tab:gray" for v in vals])
        self.axb.axvline(self.th_presence, ls="--", color="k", lw=1)
        for i, l in enumerate(names):
            self.axb.text(0.1, i, f"{st['links'][l]['pkt_s']} pkt/s", va="center", fontsize=8, color="w")
        self.axb.set_title("zaburzenie łączy")
        if z:
            top = sorted(z["all"].items(), key=lambda x: -x[1])[:4]
            self.axb.set_xlabel("model: " + "  ".join(f"{k.upper()} {v * 100:.0f}%" for k, v in top), fontsize=9)
        color = "red" if st["status"].startswith("ALARM") else ("green" if st["status"] == "Pusto" else "darkorange")
        title = st["status"]
        if self.truth:
            ok = z and z["id"] == self.truth[0]
            title += f"\n{self.truth[1]}   →   model: {z['id'].upper() if z else '—'} {'✔' if ok else '✘'}"
        self.title.set_text(title); self.title.set_color(color)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--layout", default=default_layout_path())
    ap.add_argument("--rx", action="append", default=[], metavar="RX1=PORT")
    ap.add_argument("-b", "--baud", type=int, default=921600)
    ap.add_argument("--model", help="model.joblib z ./esp.sh train (zawiera też bazę pustego pokoju)")
    ap.add_argument("--calib", help="sesja z nagraniami 'pusty' jako baza (zamiast kalibracji na żywo)")
    ap.add_argument("--calib-time", type=float, default=15)
    ap.add_argument("--calib-delay", type=float, default=10, help="odliczanie przed kalibracją [s]")
    ap.add_argument("--no-sound", action="store_true")
    ap.add_argument("--model-base", action="store_true",
                    help="z modelem: użyj bazy pustego pokoju z treningu zamiast kalibracji na starcie")
    ap.add_argument("--smooth", type=float, default=0, help="wygładzanie decyzji modelu [s] (0 = wyłączone, domyślnie)")
    ap.add_argument("--fs", type=float, default=30)
    ap.add_argument("--window", type=float, default=None)
    ap.add_argument("--state-out", default="live_state.json")
    ap.add_argument("--snapshot", help="tryb bez okna: zapisz PNG po --duration sekundach")
    ap.add_argument("--duration", type=float, default=10)
    ap.add_argument("--no-identify", action="store_true")
    args = ap.parse_args()

    L = Live(args)
    cli = dict(x.split("=", 1) for x in args.rx)
    port_map = resolve_receivers(L.lay, cli, identify=not args.no_identify)
    print("Odbiorniki: " + ", ".join(f"{r}={p}" for r, p in port_map.items()) + "   łącza: " + ", ".join(L.links))
    reader = MultiReader(port_map, args.baud)
    try:
        time.sleep(1.0)
        if L.model and not args.model_base:
            L.base = None  # świeża baza pustego pokoju (spójnie z treningiem: każda sesja ma swoją)
        if L.base is None and args.calib:
            from csi_dataset import load_session
            from csi_dataset import baseline
            S = load_session(args.calib, links=L.links)
            if L.masks:  # z modelem: maska podnośnych z treningu, baza z tej sesji
                S["masks"] = L.masks
                S["base"] = baseline(S)
            L.masks, L.base = S["masks"], S["base"]
            from csi_dataset import link_scores_by_label
            one = [sum(v.values()) for lab, v in link_scores_by_label(S).items() if lab != "pusty"]
            L.ref_one = float(np.max(one)) if one else None
            print(f"Baza z sesji {args.calib}" + (f", poziom 1 osoby = {L.ref_one:.1f}" if L.ref_one else ""))
        elif L.base is None:
            L.calibrate_live(reader, args.calib_time)
        L.setup_plot(headless=bool(args.snapshot))
        if args.snapshot:
            t_end = time.time() + args.duration
            while time.time() < t_end:
                time.sleep(0.5); L.ingest(reader.get_all()); img, sc = L.step()
                print(f"\r{L.state['status']:<50} " + "  ".join(f"{l}={v['score']:.1f}" for l, v in L.state["links"].items()),
                      end="", flush=True)
            L.render(img, sc); L.fig.savefig(args.snapshot, dpi=100)
            print(f"\nZapisano {args.snapshot}")
            return
        L.plt.ion(); L.plt.show()
        while L.plt.fignum_exists(L.fig.number):
            L.ingest(reader.get_all())
            img, sc = L.step()
            L.render(img, sc)
            L.plt.pause(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        reader.stop()


if __name__ == "__main__":
    main()
