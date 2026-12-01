#!/usr/bin/env python3
"""Filter Lab — porównanie filtrów CSI na surowych nagraniach.

Okienko (domyślnie):
    ./esp.sh filters                      # albo: .venv/bin/python filter_lab/filter_lab.py
    - po lewej: foldery z nagraniami (zaznacz jeden lub kilka, "Dodaj folder…" dla innych miejsc)
      i filtry — włącz/wyłącz, zmień parametry,
    - "Podgląd": wybrane nagranie przed i po filtrach (odświeża się po każdej zmianie),
    - "Porównanie": tabela miar dla każdego zaznaczonego folderu.

Bez okienka (raport w terminalu + pliki):
    filter_lab.py --report data/sala1 [data/inna ...] [--on hampel,lowpass] [--off norm]
                  [--set hampel.k=2.5 --set lowpass.odciecie_hz=5] [--fs 30] [--no-acc] [--out wyniki/]

Eksport przefiltrowanych danych (format jak ./esp.sh record -> działa z analyze/train):
    filter_lab.py --export data/sala1 [data/inna ...] [--on/--off/--set jak wyżej] [--dest data_filtered] [--force]
    -> data_filtered/sala1__mask-norm-hampel-lowpass/
"""
import argparse
import csv
import glob
import os
import queue
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXPORT_DIR = os.path.join(ROOT, "data_filtered")  # poza data/, żeby ./esp.sh analyze nie brał eksportu za "ostatnią sesję"
sys.path.insert(0, HERE)
import numpy as np  # noqa: E402

import filters as FL  # noqa: E402

COLUMNS = [  # (klucz, nagłówek, format, lepiej)
    ("spikes_min", "Skoki / min", "{:.1f}", "min"),
    ("empty_noise", "Szum w pustym [%]", "{:.2f}", "min"),
    ("auc_sep", "Rozróżnia pusty/osoba", "{:.2f}", "max"),
    ("accuracy", "Trafność stref", "{:.0%}", "max"),
]
LEGEND = ("Skoki/min — nagłe zmiany > 25% amplitudy (mniej = lepiej).   "
          "Szum w pustym — ruch widziany w pustym pokoju (mniej = lepiej, ale każde wygładzanie go obniża,\n"
          "więc sam w sobie nie dowodzi, że filtr pomaga — o tym decydują dwie ostatnie kolumny).\n"
          "Rozróżnia pusty/osoba — 0.5 = wcale, 1.0 = idealnie; '−' = w 'pusty' było WIĘCEJ ruchu niż z osobą "
          "(sprawdź nagrania).   Trafność stref — RandomForest jak w ./esp.sh train, test na innym powtórzeniu.\n"
          "★ = najlepszy wynik w danym folderze.  Wnioski są pewne dopiero przy kilku powtórzeniach każdej strefy.")


def find_sessions(data_dir):
    """Foldery sesji: zawierają <etykieta>/<plik>.csv."""
    out = []
    for d in sorted(glob.glob(os.path.join(data_dir, "*", ""))):
        if glob.glob(os.path.join(d, "*", "*.csv")):
            out.append(os.path.normpath(d))
    return out


def fmt(row, key):
    v = row.get(key)
    if v is None:
        return "—"
    txt = dict((k, f) for k, _, f, _ in COLUMNS)[key].format(v)
    if key == "auc_sep" and row.get("auc_dir") == "−":
        txt += " −"
    return txt


def best_marks(rows):
    """{(indeks_wiersza, klucz)} dla najlepszych wartości w każdej kolumnie."""
    marks = set()
    for key, _, _, better in COLUMNS:
        vals = [(i, r[key]) for i, r in enumerate(rows) if r.get(key) is not None]
        if len(vals) < 2:
            continue
        target = (min if better == "min" else max)(v for _, v in vals)
        marks |= {(i, key) for i, v in vals if abs(v - target) < 1e-9}
    return marks


# ---------------------------------------------------------------- wykres podglądu
def draw_preview(fig, S, rec_i, link, cfg, fs):
    rec = S["recs"][rec_i]
    d = rec["links"][link]
    raw_cfg = FL.raw_config(cfg)
    keep_raw = FL.session_mask(S, raw_cfg)[link]
    keep = FL.session_mask(S, cfg)[link]
    g0, x0 = FL.process_link(d["t"], d["amp"], keep_raw, raw_cfg, fs)
    g1, x1 = FL.process_link(d["t"], d["amp"], keep, cfg, fs)
    fig.clf()
    axs = fig.subplots(3, 1, sharex=True, gridspec_kw={"height_ratios": [3, 3, 2]})
    t00 = g0[0] if len(g0) else 0
    for ax, g, x, title, idx in ((axs[0], g0, x0, "Surowe (wszystkie 64 podnośne)", keep_raw),
                                 (axs[1], g1, x1, "Po filtrach: " + FL.describe(cfg), keep)):
        if len(x) < 2:
            ax.set_title(title + " — za mało danych")
            continue
        lo, hi = np.percentile(x, [2, 98])  # 98: artefakt podnośnej 0 (1/64 danych) nie psuje skali
        ax.imshow(x.T, aspect="auto", origin="lower", cmap="viridis", vmin=lo, vmax=hi,
                  extent=[g[0] - t00, g[-1] - t00, 0, x.shape[1]], interpolation="nearest")
        ax.set_title(title, fontsize=9, loc="left")
        ax.set_ylabel("podnośna\n(wg częstotl.)", fontsize=8)
        ax.set_yticks([])
    m0, m1 = FL.motion_series(x0, fs) * 100, FL.motion_series(x1, fs) * 100
    axs[2].plot(g0 - t00, m0, color="0.6", lw=1, label="surowe")
    axs[2].plot(g1 - t00, m1, color="tab:blue", lw=1.3, label="po filtrach")
    axs[2].set_ylabel("ruch [%]", fontsize=8)
    axs[2].set_xlabel("czas [s]  (ruch = względne odchylenie w oknie 0,5 s; wspólna skala)", fontsize=8)
    axs[2].legend(fontsize=8, loc="upper right")
    sp0, sp1 = FL.spikes_per_min(x0, fs), FL.spikes_per_min(x1, fs)
    fig.suptitle(f"{os.path.basename(S['dir'])} / {os.path.basename(rec['file'])}   łącze {link}   "
                 f"skoki/min: {sp0:.0f} → {sp1:.0f}", fontsize=10)
    fig.tight_layout()


# ---------------------------------------------------------------- tryb bez okienka
def parse_cfg(args):
    cfg = FL.default_config()
    if args.on is not None:
        for k in cfg:
            cfg[k]["on"] = False
        for k in filter(None, args.on.split(",")):
            if k not in cfg:
                sys.exit(f"Nieznany filtr '{k}'. Dostępne: {', '.join(cfg)}")
            cfg[k]["on"] = True
    for k in filter(None, (args.off or "").split(",")):
        if k not in cfg:
            sys.exit(f"Nieznany filtr '{k}'. Dostępne: {', '.join(cfg)}")
        cfg[k]["on"] = False
    for s in args.set:
        try:
            path, val = s.split("=", 1)
            k, p = path.split(".", 1)
            cfg[k][p] = type(FL.BY_KEY[k]["params"][p])(float(val))
        except (ValueError, KeyError):
            sys.exit(f"Złe --set '{s}' (np. hampel.k=2.5). Parametry: " +
                     "; ".join(f"{f['key']}: {', '.join(f['params']) or '—'}" for f in FL.FILTERS))
    return cfg


def report(args):
    cfg = parse_cfg(args)
    print(f"Filtry: {FL.describe(cfg)}   fs={args.fs:g} Hz")
    all_rows = []
    for sess in args.report:
        try:
            S = FL.load(sess)
        except ValueError as e:
            print(f"! {e}")
            continue
        labs = sorted({r["label"] for r in S["recs"]})
        print(f"\n== {sess}: {len(S['recs'])} nagrań, łącza {', '.join(S['links'])}, etykiety {', '.join(labs)}")
        rows = FL.comparison_rows(S, cfg, args.fs, not args.no_acc)
        marks = best_marks(rows)
        w = max(len(r["name"]) for r in rows) + 2
        print(f"{'wariant':<{w}}" + "".join(f"{h:>24}" for _, h, _, _ in COLUMNS))
        for i, r in enumerate(rows):
            cells = [fmt(r, k) + (" ★" if (i, k) in marks else "") for k, _, _, _ in COLUMNS]
            print(f"{r['name']:<{w}}" + "".join(f"{c:>24}" for c in cells))
        all_rows += [{"folder": sess, **r} for r in rows]
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            pick = next((i for i, r in enumerate(S["recs"]) if r["label"] != FL.EMPTY), 0)
            for link in S["links"]:
                fig = plt.figure(figsize=(12, 7))
                draw_preview(fig, S, pick, link, cfg, args.fs)
                name = f"{os.path.basename(os.path.normpath(sess))}_{link.replace('>', '-')}.png"
                fig.savefig(os.path.join(args.out, name), dpi=100)
                plt.close(fig)
    print("\n" + LEGEND)
    if args.out and all_rows:
        p = os.path.join(args.out, "porownanie.csv")
        with open(p, "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=list(all_rows[0]))
            wr.writeheader()
            wr.writerows(all_rows)
        print(f"\nZapisano: {p} + wykresy PNG w {args.out}")


def export(args):
    cfg = parse_cfg(args)
    print(f"Filtry: {FL.describe(cfg)}   fs={args.fs:g} Hz   ->  {args.dest}")
    ok = True
    for sess in args.export:
        try:
            out, n = FL.export_session(FL.load(sess), cfg, args.fs, args.dest, force=args.force)
            print(f"  ✔ {sess} -> {os.path.relpath(out, ROOT) if out.startswith(ROOT) else out}  ({n} nagrań)")
        except FileExistsError as e:
            print(f"  ! {e} już istnieje — dodaj --force, żeby nadpisać"); ok = False
        except ValueError as e:
            print(f"  ! {e}"); ok = False
    print("\nDalej np.:  ./esp.sh train data_filtered/<folder>   (porównaj z ./esp.sh train data/<sesja>)")
    return ok


# ---------------------------------------------------------------- okienko
def run_gui(data_dir, fs, on_start=None):
    """on_start(app, root): opcjonalnie wywoływane po zbudowaniu okna (testy automatyczne)."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    import matplotlib
    matplotlib.use("TkAgg")
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
    from matplotlib.figure import Figure

    class App:
        def __init__(self, root):
            self.root = root
            root.title("Filter Lab — porównanie filtrów CSI")
            root.geometry("1400x860")
            self.cache = {}          # folder -> sesja (surowe nagrania)
            self.q = queue.Queue()
            self.busy = False
            self.preview_job = None
            self.rec_index = []      # [(folder, nr nagrania)]

            paned = ttk.PanedWindow(root, orient="horizontal")
            paned.pack(fill="both", expand=True)
            left = ttk.Frame(paned, padding=6)
            right = ttk.Frame(paned, padding=(0, 6, 6, 6))
            paned.add(left, weight=0)
            paned.add(right, weight=1)

            # --- foldery
            fbox = ttk.LabelFrame(left, text="Foldery z nagraniami (Ctrl/Shift = kilka)", padding=4)
            fbox.pack(fill="x")
            self.lb = tk.Listbox(fbox, height=9, selectmode="extended", exportselection=False, width=42)
            self.lb.pack(fill="x")
            self.lb.bind("<<ListboxSelect>>", lambda e: self.on_folders())
            row = ttk.Frame(fbox)
            row.pack(fill="x", pady=(4, 0))
            ttk.Button(row, text="Dodaj folder…", command=self.add_folder).pack(side="left")
            ttk.Button(row, text="Odśwież listę", command=self.refresh).pack(side="left", padx=4)
            self.data_dir = data_dir
            self.folders = []

            # --- filtry
            flt = ttk.LabelFrame(left, text="Filtry (w kolejności potoku)", padding=4)
            flt.pack(fill="x", pady=(8, 0))
            self.on_vars, self.par_vars = {}, {}
            defaults = FL.default_config()
            for f in FL.FILTERS:
                k = f["key"]
                fr = ttk.Frame(flt)
                fr.pack(fill="x", pady=1)
                v = tk.BooleanVar(value=defaults[k]["on"])
                v.trace_add("write", lambda *_: self.changed())
                self.on_vars[k] = v
                cb = ttk.Checkbutton(fr, text=f["name"], variable=v)
                cb.pack(side="left")
                for w in (fr, cb):
                    w.bind("<Enter>", lambda e, h=f["help"]: self.status.set(h))
                pf = ttk.Frame(flt)
                pf.pack(fill="x", padx=(22, 0))
                for p, val in f["params"].items():
                    ttk.Label(pf, text=p).pack(side="left")
                    sv = tk.StringVar(value=str(val))
                    sv.trace_add("write", lambda *_: self.changed())
                    self.par_vars[(k, p)] = sv
                    ttk.Entry(pf, textvariable=sv, width=6).pack(side="left", padx=(2, 8))
            row = ttk.Frame(flt)
            row.pack(fill="x", pady=(6, 0))
            ttk.Label(row, text="Próbkowanie [Hz]").pack(side="left")
            self.fs_var = tk.StringVar(value=f"{fs:g}")
            self.fs_var.trace_add("write", lambda *_: self.changed())
            ttk.Entry(row, textvariable=self.fs_var, width=6).pack(side="left", padx=4)
            row = ttk.Frame(flt)
            row.pack(fill="x", pady=(6, 0))
            ttk.Button(row, text="Domyślne", command=self.set_defaults).pack(side="left")
            ttk.Button(row, text="Wyłącz wszystkie", command=self.all_off).pack(side="left", padx=4)
            self.exp_btn = ttk.Button(flt, text="Eksportuj przefiltrowane (zaznaczone foldery)", command=self.export)
            self.exp_btn.pack(fill="x", pady=(8, 0))

            self.status = tk.StringVar(value="Zaznacz folder z nagraniami.")
            ttk.Label(left, textvariable=self.status, wraplength=330, foreground="#555").pack(fill="x", pady=8)

            # --- zakładki
            nb = ttk.Notebook(right)
            nb.pack(fill="both", expand=True)
            tab1, tab2 = ttk.Frame(nb), ttk.Frame(nb)
            nb.add(tab1, text="Podgląd")
            nb.add(tab2, text="Porównanie")

            bar = ttk.Frame(tab1)
            bar.pack(fill="x", pady=4)
            ttk.Label(bar, text="Nagranie").pack(side="left")
            self.rec_cb = ttk.Combobox(bar, state="readonly", width=60)
            self.rec_cb.pack(side="left", padx=4)
            self.rec_cb.bind("<<ComboboxSelected>>", lambda e: self.on_recording())
            ttk.Label(bar, text="Łącze").pack(side="left", padx=(8, 0))
            self.link_cb = ttk.Combobox(bar, state="readonly", width=14)
            self.link_cb.pack(side="left", padx=4)
            self.link_cb.bind("<<ComboboxSelected>>", lambda e: self.preview())
            self.fig = Figure(figsize=(10, 7))
            self.canvas = FigureCanvasTkAgg(self.fig, master=tab1)
            NavigationToolbar2Tk(self.canvas, tab1).update()
            self.canvas.get_tk_widget().pack(fill="both", expand=True)

            bar2 = ttk.Frame(tab2)
            bar2.pack(fill="x", pady=4)
            self.cmp_btn = ttk.Button(bar2, text="Porównaj zaznaczone foldery", command=self.compare)
            self.cmp_btn.pack(side="left")
            self.acc_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(bar2, text="licz trafność stref (wolniej)", variable=self.acc_var).pack(side="left", padx=8)
            ttk.Button(bar2, text="Zapisz CSV…", command=self.save_csv).pack(side="left")
            self.prog = tk.StringVar()
            ttk.Label(bar2, textvariable=self.prog).pack(side="left", padx=8)
            cols = ["folder", "wariant"] + [h for _, h, _, _ in COLUMNS]
            self.tree = ttk.Treeview(tab2, columns=cols, show="headings")
            for c in cols:
                self.tree.heading(c, text=c)
                self.tree.column(c, width=360 if c == "wariant" else 140, anchor="w" if c in ("folder", "wariant") else "e")
            self.tree.tag_configure("set", background="#e8f1ff")
            self.tree.pack(fill="both", expand=True)
            ttk.Label(tab2, text=LEGEND, wraplength=1000, foreground="#555", justify="left").pack(fill="x", pady=6)
            self.last_rows = []

            self.refresh()
            root.after(100, self.poll)

        # --- konfiguracja z formularza
        def config(self):
            cfg = FL.default_config()
            for f in FL.FILTERS:
                k = f["key"]
                cfg[k]["on"] = bool(self.on_vars[k].get())
                for p, default in f["params"].items():
                    txt = self.par_vars[(k, p)].get().replace(",", ".")
                    try:
                        val = type(default)(float(txt))
                    except ValueError:
                        raise ValueError(f"{f['name']}: {p} = '{txt}' to nie liczba") from None
                    if val <= 0:
                        raise ValueError(f"{f['name']}: {p} musi być > 0")
                    cfg[k][p] = val
            try:
                fs = float(self.fs_var.get().replace(",", "."))
            except ValueError:
                raise ValueError(f"Próbkowanie = '{self.fs_var.get()}' to nie liczba") from None
            if not 5 <= fs <= 200:
                raise ValueError("Próbkowanie musi być 5–200 Hz")
            return cfg, fs

        def set_defaults(self):
            d = FL.default_config()
            for f in FL.FILTERS:
                self.on_vars[f["key"]].set(d[f["key"]]["on"])
                for p, val in f["params"].items():
                    self.par_vars[(f["key"], p)].set(str(val))

        def all_off(self):
            for v in self.on_vars.values():
                v.set(False)

        def changed(self):
            if self.preview_job:
                self.root.after_cancel(self.preview_job)
            self.preview_job = self.root.after(350, self.preview)

        # --- foldery
        def refresh(self):
            scanned = find_sessions(self.data_dir) + find_sessions(EXPORT_DIR)
            extra = [f for f in self.folders if f not in scanned and os.path.isdir(f)]
            self.folders = scanned + extra
            self.lb.selection_clear(0, "end")
            self.lb.delete(0, "end")
            for f in self.folders:
                n = len(glob.glob(os.path.join(f, "*", "*.csv")))
                self.lb.insert("end", f"{os.path.relpath(f, ROOT) if f.startswith(ROOT) else f}   ({n} nagr.)")

        def add_folder(self):
            d = filedialog.askdirectory(initialdir=self.data_dir, title="Folder sesji (z podfolderami etykiet)")
            if not d:
                return
            d = os.path.normpath(d)
            if not glob.glob(os.path.join(d, "*", "*.csv")):
                messagebox.showwarning("Filter Lab", "W tym folderze nie ma nagrań (<etykieta>/<plik>.csv).")
                return
            if d not in self.folders:
                self.folders.append(d)
                self.lb.insert("end", d)
            self.lb.selection_set(self.folders.index(d))
            self.on_folders()

        def selected(self):
            return [self.folders[i] for i in self.lb.curselection()]

        def on_folders(self):
            sel = [f for f in self.selected() if f not in self.cache]
            if sel:
                self.run_bg(self.load_job, sel)
            else:
                self.fill_recordings()

        def load_job(self, folders):
            for f in folders:
                self.q.put(("status", f"Wczytuję {os.path.basename(f)}…"))
                try:
                    self.q.put(("loaded", (f, FL.load(f))))
                except ValueError as e:
                    self.q.put(("loaded", (f, None)))
                    self.q.put(("error", str(e)))
            self.q.put(("loaded_all", None))

        def fill_recordings(self):
            self.rec_index, names = [], []
            for f in self.selected():
                S = self.cache.get(f)
                if not S:
                    continue
                for i, r in enumerate(S["recs"]):
                    self.rec_index.append((f, i))
                    names.append(f"{os.path.basename(f)} / {r['label']} / {os.path.basename(r['file'])}")
            self.rec_cb["values"] = names
            if names:
                pick = next((j for j, (f, i) in enumerate(self.rec_index)
                             if self.cache[f]["recs"][i]["label"] != FL.EMPTY), 0)
                self.rec_cb.current(pick)
                self.on_recording()
                self.status.set(f"Wczytano {len(names)} nagrań. Włączaj/wyłączaj filtry — podgląd się odświeża.")
            else:
                self.link_cb["values"] = []
                self.fig.clf()
                self.canvas.draw_idle()

        def on_recording(self):
            j = self.rec_cb.current()
            if j < 0:
                return
            f, _ = self.rec_index[j]
            links = self.cache[f]["links"]
            cur = self.link_cb.get()
            self.link_cb["values"] = links
            self.link_cb.set(cur if cur in links else links[0])
            self.preview()

        def preview(self):
            self.preview_job = None
            j = self.rec_cb.current()
            if j < 0 or not self.link_cb.get():
                return
            try:
                cfg, fs = self.config()
            except ValueError as e:
                self.status.set(f"Błędny parametr: {e}")
                return
            f, i = self.rec_index[j]
            draw_preview(self.fig, self.cache[f], i, self.link_cb.get(), cfg, fs)
            self.canvas.draw_idle()

        # --- porównanie
        def compare(self):
            folders = self.selected()
            if not folders:
                messagebox.showinfo("Filter Lab", "Zaznacz co najmniej jeden folder.")
                return
            try:
                cfg, fs = self.config()
            except ValueError as e:
                messagebox.showerror("Filter Lab", f"Błędny parametr: {e}")
                return
            self.tree.delete(*self.tree.get_children())
            self.last_rows = []
            self.run_bg(self.compare_job, folders, cfg, fs, self.acc_var.get())

        def compare_job(self, folders, cfg, fs, acc):
            for f in folders:
                S = self.cache.get(f)
                if S is None:
                    try:
                        S = FL.load(f)
                        self.q.put(("loaded", (f, S)))
                    except ValueError as e:
                        self.q.put(("error", str(e)))
                        continue
                name = os.path.basename(f)
                rows = FL.comparison_rows(
                    S, cfg, fs, acc,
                    progress=lambda i, n, w, name=name: self.q.put(("prog", f"{name}: {i + 1}/{n} — {w}")))
                self.q.put(("rows", (name, rows)))
            self.q.put(("prog", "Gotowe."))

        def show_rows(self, name, rows):
            marks = best_marks(rows)
            for i, r in enumerate(rows):
                cells = [fmt(r, k) + (" ★" if (i, k) in marks else "") for k, _, _, _ in COLUMNS]
                self.tree.insert("", "end", values=[name, r["name"]] + cells,
                                 tags=("set",) if r["name"].startswith("Zestaw") else ())
                self.last_rows.append({"folder": name, **r})

        # --- eksport
        def export(self):
            folders = self.selected()
            if not folders:
                messagebox.showinfo("Filter Lab", "Zaznacz co najmniej jeden folder.")
                return
            try:
                cfg, fs = self.config()
            except ValueError as e:
                messagebox.showerror("Filter Lab", f"Błędny parametr: {e}")
                return
            targets = [os.path.join(EXPORT_DIR, FL.export_name(f, cfg)) for f in folders]
            existing = [t for t in targets if os.path.exists(t)]
            force = False
            if existing:
                names = "\n".join(os.path.basename(t) for t in existing)
                if not messagebox.askyesno("Filter Lab", f"Te eksporty już istnieją:\n{names}\n\nNadpisać?"):
                    return
                force = True
            self.run_bg(self.export_job, folders, cfg, fs, force)

        def export_job(self, folders, cfg, fs, force):
            done = []
            for f in folders:
                self.q.put(("status", f"Eksportuję {os.path.basename(f)}…"))
                S = self.cache.get(f)
                try:
                    if S is None:
                        S = FL.load(f)
                        self.q.put(("loaded", (f, S)))
                    out, n = FL.export_session(S, cfg, fs, EXPORT_DIR, force=force)
                    shown = os.path.relpath(out, ROOT) if out.startswith(ROOT + os.sep) else out
                    done.append(f"{shown}  ({n} nagrań)")
                except (ValueError, FileExistsError) as e:
                    self.q.put(("error", str(e)))
            if done:
                self.q.put(("exported", done))

        def save_csv(self):
            if not self.last_rows:
                messagebox.showinfo("Filter Lab", "Najpierw kliknij „Porównaj”.")
                return
            p = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="porownanie_filtrow.csv")
            if p:
                with open(p, "w", newline="") as fh:
                    w = csv.DictWriter(fh, fieldnames=list(self.last_rows[0]))
                    w.writeheader()
                    w.writerows(self.last_rows)
                self.status.set(f"Zapisano {p}")

        # --- wątki
        def run_bg(self, fn, *a):
            if self.busy:
                self.status.set("Poczekaj — trwa poprzednie zadanie.")
                return
            self.busy = True
            self.cmp_btn.state(["disabled"])
            self.exp_btn.state(["disabled"])

            def wrap():
                try:
                    fn(*a)
                except Exception as e:  # noqa: BLE001 — pokaż każdy błąd zamiast cichego zawieszenia
                    self.q.put(("error", f"{type(e).__name__}: {e}"))
                finally:
                    self.q.put(("idle", None))
            threading.Thread(target=wrap, daemon=True).start()

        def poll(self):
            try:
                while True:
                    kind, val = self.q.get_nowait()
                    if kind == "status":
                        self.status.set(val)
                    elif kind == "prog":
                        self.prog.set(val)
                    elif kind == "loaded":
                        f, S = val
                        if S is not None:
                            self.cache[f] = S
                    elif kind == "loaded_all":
                        self.fill_recordings()
                    elif kind == "rows":
                        self.show_rows(*val)
                    elif kind == "exported":
                        sel = self.selected()
                        self.refresh()
                        for f in sel:
                            if f in self.folders:
                                self.lb.selection_set(self.folders.index(f))
                        self.status.set("Wyeksportowano: " + "; ".join(val))
                        messagebox.showinfo("Filter Lab", "Zapisano:\n" + "\n".join(val) +
                                            "\n\nTrening na nich: ./esp.sh train data_filtered/<folder>")
                    elif kind == "error":
                        self.status.set(val)
                        messagebox.showwarning("Filter Lab", val)
                    elif kind == "idle":
                        self.busy = False
                        self.cmp_btn.state(["!disabled"])
                        self.exp_btn.state(["!disabled"])
            except queue.Empty:
                pass
            self.root.after(100, self.poll)

    root = tk.Tk()
    app = App(root)
    if on_start:
        on_start(app, root)
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=os.path.join(ROOT, "data"), help="gdzie szukać folderów sesji (okienko)")
    ap.add_argument("--fs", type=float, default=30, help="próbkowanie po przepróbkowaniu [Hz]")
    ap.add_argument("--report", nargs="+", metavar="FOLDER", help="bez okienka: porównanie dla tych folderów")
    ap.add_argument("--on", default=None, help="tylko te filtry, np. mask,norm,hampel (" +
                    ", ".join(f["key"] for f in FL.FILTERS) + ")")
    ap.add_argument("--off", default=None, help="wyłącz te filtry (względem domyślnych)")
    ap.add_argument("--set", action="append", default=[], metavar="FILTR.PARAM=WART")
    ap.add_argument("--no-acc", action="store_true", help="bez trafności stref (szybciej)")
    ap.add_argument("--out", default=None, help="folder na porownanie.csv i wykresy PNG")
    ap.add_argument("--export", nargs="+", metavar="FOLDER", help="zapisz przefiltrowane sesje (bez okienka)")
    ap.add_argument("--dest", default=EXPORT_DIR, help="gdzie zapisać eksport (domyślnie data_filtered/)")
    ap.add_argument("--force", action="store_true", help="nadpisz istniejący eksport")
    args = ap.parse_args()
    if args.export:
        sys.exit(0 if export(args) else 1)
    if args.report:
        report(args)
    else:
        run_gui(args.data, args.fs)


if __name__ == "__main__":
    main()
