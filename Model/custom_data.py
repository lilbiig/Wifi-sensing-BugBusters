"""
Custom ESP32 Workshop / Multi-RX Dataset Adapter (e.g. `Model/20261201_1318` -> `Model/data`).

Reads custom workshop captures organized as:
  `<source_dir>/<subdir>/<name>_rx1.csv`
  `<source_dir>/<subdir>/<name>_rx2.csv`
with optional metadata columns prepended before `ESP32-CSI-Tool` fields:
  `pc_time,label,person,rep,rx[,link],type,role,mac,...,len,CSI_DATA`

Handles custom dataset quirks automatically:
  1. Dynamic header parsing (supports 31-col, 32-col with `link`, or 26-col CSVs).
  2. Synchronized host timestamps (`pc_time` -> `real_time_set=1, real_timestamp=<pc_time>`).
  3. Automatic TX MAC filtering (`--tx-mac auto` picks the primary MAC shared by RX1 & RX2,
     dropping foreign Wi-Fi room traffic sniffed in PASSIVE mode on RX1).
  4. Fixes declared `len` mismatches (e.g. RX2 HT `sig_mode=1` declaring `384` while outputting
     `128` LLTF integers) by writing the true payload integer count into `len`.
  5. Resolves class labels from the CSV `label` column (`--label-source csv`, default) or
     parent folder (`--label-source folder`), avoiding mislabeled/renamed folder surprises.
  6. Optional `--chunk-sec` to split long 10s+ captures into contiguous synchronized clips when
     experimenting with a single-rep recording folder.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
import shutil
import numpy as np


NO_ROLE_25COL_HEADER = (
    "type,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,"
    "aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,"
    "secondary_channel,local_timestamp,ant,sig_len,rx_state,real_time_set,"
    "real_timestamp,len,CSI_DATA"
)
_NO_ROLE_FIELDS = NO_ROLE_25COL_HEADER.split(",")[:-1]  # 24 metadata cols before CSI_DATA


def _natural_key(p: Path | str) -> list[int | str]:
    text = p.as_posix() if isinstance(p, Path) else str(p)
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text)]


def _parse_custom_file(
    csv_path: Path,
) -> tuple[list[dict], Counter[str]]:
    """
    Parse a custom workshop CSV (`pc_time,label,person,rep,rx[,link],type,[role,]mac,...,len,CSI_DATA`)
    by header name, skipping the `role` column if present.
    """
    lines = csv_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    if not lines:
        return [], Counter()

    col_idx: dict[str, int] = {}
    start_line = 0
    first = lines[0].strip()
    if not first.startswith("CSI_DATA,") and ("mac" in first and "len" in first):
        headers = [h.strip() for h in first.split(",")]
        col_idx = {h: i for i, h in enumerate(headers)}
        start_line = 1

    pc_idx = col_idx.get("pc_time")
    lbl_idx = col_idx.get("label")
    type_idx = col_idx.get("type")

    records: list[dict] = []
    mac_counts: Counter[str] = Counter()

    for line in lines[start_line:]:
        if ",CSI_DATA," not in line and not line.startswith("CSI_DATA,"):
            continue
        lb = line.find("[")
        rb = line.rfind("]")
        if lb == -1 or rb == -1 or rb <= lb + 1:
            continue

        prefix = line[:lb].rstrip(',"\' ')
        cols = prefix.split(",")

        # Locate `type` (`CSI_DATA`) offset dynamically
        t_off = type_idx
        if t_off is None or t_off >= len(cols) or cols[t_off] != "CSI_DATA":
            try:
                t_off = cols.index("CSI_DATA")
            except ValueError:
                continue

        # Map standard columns by header name (automatically skips `role` if present/absent)
        if col_idx:
            field_vals: dict[str, str] = {}
            for name in _NO_ROLE_FIELDS:
                idx = col_idx.get(name)
                if idx is not None and idx < len(cols):
                    field_vals[name] = cols[idx]
                else:
                    field_vals[name] = "0"
        else:
            # Headerless positional fallback
            std_cols = cols[t_off:]
            if len(std_cols) < 24:
                continue
            if len(std_cols) >= 25:
                # 26-col format has `role` at idx 1 -> drop idx 1
                no_role_vals = [std_cols[0], *std_cols[2:25]]
            else:
                no_role_vals = std_cols[:24]
            field_vals = dict(zip(_NO_ROLE_FIELDS, no_role_vals))

        try:
            rx_state = int(field_vals["rx_state"])
            if rx_state != 0:
                continue
            mac = field_vals["mac"].strip().upper()
            local_ts = int(field_vals["local_timestamp"])
            rt_set = int(field_vals.get("real_time_set", "0"))
            real_ts = float(field_vals.get("real_timestamp", "0"))
        except (ValueError, KeyError):
            continue

        body_raw = line[lb + 1 : rb].replace(",", " ").strip()
        vals = np.fromstring(body_raw, dtype=np.int16, sep=" ")
        actual_len = int(vals.size)
        if actual_len < 8 or actual_len % 2 != 0:
            continue

        # Prefer synchronized host pc_time if present
        sync_ts: float
        sync_valid: bool
        if pc_idx is not None and pc_idx < t_off:
            try:
                sync_ts = float(cols[pc_idx])
                sync_valid = True
            except ValueError:
                sync_ts = real_ts if rt_set == 1 else local_ts * 1e-6
                sync_valid = rt_set == 1
        elif pc_idx is None and t_off >= 5:
            try:
                sync_ts = float(cols[0])
                sync_valid = True
            except ValueError:
                sync_ts = real_ts if rt_set == 1 else local_ts * 1e-6
                sync_valid = rt_set == 1
        else:
            sync_ts = real_ts if rt_set == 1 else local_ts * 1e-6
            sync_valid = rt_set == 1

        row_label = ""
        eff_lbl_idx = lbl_idx if lbl_idx is not None else (1 if t_off >= 5 else None)
        if eff_lbl_idx is not None and eff_lbl_idx < t_off:
            row_label = cols[eff_lbl_idx].strip()

        mac_counts[mac] += 1
        records.append(
            {
                "mac": mac,
                "label": row_label,
                "sync_ts": sync_ts,
                "sync_valid": sync_valid,
                "field_vals": field_vals,
                "actual_len": actual_len,
                "csi_space": "[" + " ".join(body_raw.split()) + "]",
            }
        )

    return records, mac_counts


def _discover_custom_pairs(source_dirs: list[Path]) -> list[tuple[Path, Path, str, str]]:
    """
    Find paired `*_rx1.csv` and `*_rx2.csv` files inside one or more custom session folders.
    Returns `[(rx1_csv, rx2_csv, stem_key, folder_label), ...]`.
    """
    pairs: list[tuple[Path, Path, str, str]] = []
    rx1_pat = re.compile(r"^(?P<base>.+?)_rx1$", re.IGNORECASE)

    for sdir in source_dirs:
        if not sdir.exists():
            raise FileNotFoundError(f"Custom dataset directory not found: {sdir}")
        rx1_files = sorted(sdir.rglob("*_rx1.csv"), key=_natural_key)
        for p1 in rx1_files:
            m = rx1_pat.match(p1.stem)
            if not m:
                continue
            base = m.group("base")
            p2 = p1.with_name(f"{base}_rx2.csv")
            if not p2.exists():
                continue
            rel_parent = p1.parent.relative_to(sdir)
            folder_lbl = rel_parent.parts[0] if rel_parent.parts else base.split("_")[0]
            stem_key = f"{sdir.name}_{base}" if len(source_dirs) > 1 else base
            pairs.append((p1, p2, stem_key, folder_lbl))

    if not pairs:
        dirs_str = ", ".join(str(d) for d in source_dirs)
        raise ValueError(
            f"No paired '*_rx1.csv' / '*_rx2.csv' files found under: {dirs_str}"
        )
    return pairs


def _write_no_role_records(
    dst_csv: Path,
    records: list[dict],
    unified_mac: str | None = None,
) -> None:
    """Write normalized 25-column CSI CSV (skipping `role`), optionally unifying MAC."""
    dst_csv.parent.mkdir(parents=True, exist_ok=True)
    out_lines = [NO_ROLE_25COL_HEADER]
    for r in records:
        fv = dict(r["field_vals"])
        fv["type"] = "CSI_DATA"
        if unified_mac is not None:
            fv["mac"] = unified_mac
        if r["sync_valid"]:
            fv["real_time_set"] = "1"
            fv["real_timestamp"] = f"{r['sync_ts']:.6f}"
        fv["len"] = str(r["actual_len"])
        prefix = ",".join(fv[k] for k in _NO_ROLE_FIELDS)
        out_lines.append(f"{prefix},{r['csi_space']}")
    dst_csv.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


def prepare_custom_dataset(
    source_dirs: str | Path | list[str | Path] = Path(__file__).resolve().parent / "20261201_1318",
    out_dir: str | Path = Path(__file__).resolve().parent / "data",
    classes: list[str] | None = None,
    label_source: str = "csv",
    tx_mac: str = "all",
    unify_mac: str = "auto",
    raw_per_class: int = 0,
    min_duration_sec: float = 1.35,
    chunk_sec: float = 0.0,
    clean_out_dir: bool = True,
    seed: int = 42,
) -> dict[str, Path | int | str | list[str]]:
    """
    Adapt custom dual-RX workshop CSVs (`*_rx1.csv` + `*_rx2.csv`) into normalized
    25-column CSI CSVs (with `role` skipped) under `Model/data/{labeled,raw}/{rx1,rx2}`.

    Args:
        source_dirs: One or more session directories (e.g. `Model/20261201_1318`).
        out_dir: Target dataset directory (default: `Model/data`).
        classes: Optional subset of class names to include.
        label_source: `"csv"` (read CSV `label` column, falling back to folder name) or `"folder"`.
        tx_mac: `"all"` (default: keep every packet on RX1 & RX2), `"auto"` (filter to shared MAC),
                or an explicit MAC string like `"20:50:0D:8C:24:B8"`.
        unify_mac: `"auto"` (default: assign all kept packets to the primary shared MAC so passive RX1
                   shows one clean TX MAC), `"none"` (preserve original MACs), or an explicit MAC.
        raw_per_class: Number of disjoint sessions/chunks per class to place into `data/raw/`
                       for SSL pretraining (`0` keeps all sessions in `data/labeled/`).
        min_duration_sec: Minimum overlapping duration required for a pair/chunk to be kept.
        chunk_sec: Optional `>0` duration (seconds) to split each recording into non-overlapping
                   temporal sub-clips (e.g. `3.0` turns a single 10s recording into ~3 clips so CV
                   can run immediately; `0.0` keeps 1 CSV pair = 1 session with zero splitting).
        clean_out_dir: Remove existing `labeled/` and `raw/` under `out_dir` before writing.
        seed: RNG seed for optional `raw_per_class` holdout sampling.
    """
    if isinstance(source_dirs, (str, Path)):
        src_paths = [Path(source_dirs)]
    else:
        src_paths = [Path(p) for p in source_dirs]

    if label_source not in {"csv", "folder"}:
        raise ValueError(f"label_source must be 'csv' or 'folder', got '{label_source}'.")

    raw_pairs = _discover_custom_pairs(src_paths)
    parsed_pairs: list[dict] = []
    rx1_mac_totals: Counter[str] = Counter()
    rx2_mac_totals: Counter[str] = Counter()
    folder_mismatches: list[tuple[str, str, str]] = []

    for p1, p2, stem_key, folder_lbl in raw_pairs:
        recs1, mc1 = _parse_custom_file(p1)
        recs2, mc2 = _parse_custom_file(p2)
        if not recs1 or not recs2:
            continue

        rx1_mac_totals.update(mc1)
        rx2_mac_totals.update(mc2)

        csv_lbls = [r["label"] for r in recs1 if r["label"]]
        csv_lbl = Counter(csv_lbls).most_common(1)[0][0] if csv_lbls else folder_lbl
        if csv_lbl != folder_lbl:
            folder_mismatches.append((stem_key, folder_lbl, csv_lbl))

        chosen_lbl = csv_lbl if label_source == "csv" else folder_lbl
        parsed_pairs.append(
            {
                "p1": p1,
                "p2": p2,
                "stem": stem_key,
                "label": chosen_lbl,
                "recs1": recs1,
                "recs2": recs2,
            }
        )

    if not parsed_pairs:
        raise ValueError("No valid CSI_DATA rows parsed from custom CSV pairs.")

    # Pick dominant shared MAC across RX1 & RX2
    shared_macs = set(rx1_mac_totals.keys()) & set(rx2_mac_totals.keys())
    all_mac_totals = rx1_mac_totals + rx2_mac_totals
    primary_shared_mac = (
        max(
            shared_macs,
            key=lambda m: min(rx1_mac_totals[m], rx2_mac_totals[m]) + rx1_mac_totals[m] + rx2_mac_totals[m],
        )
        if shared_macs
        else (all_mac_totals.most_common(1)[0][0] if all_mac_totals else None)
    )

    # Determine optional TX MAC filter
    selected_mac: str | None
    tx_norm = tx_mac.strip().upper()
    if tx_norm == "ALL":
        selected_mac = None
    elif tx_norm == "AUTO":
        selected_mac = primary_shared_mac
    else:
        selected_mac = tx_norm

    # Determine MAC assignment in output CSVs
    uni_norm = unify_mac.strip().upper()
    if uni_norm in {"NONE", "OFF", "FALSE", ""}:
        target_unified_mac: str | None = None
    elif uni_norm == "AUTO":
        target_unified_mac = selected_mac or primary_shared_mac
    else:
        target_unified_mac = uni_norm

    if folder_mismatches and label_source == "csv":
        mismatch_str = ", ".join(f"{s}: folder='{f}' -> csv='{c}'" for s, f, c in folder_mismatches)
        print(f"[CustomData] Note: using CSV `label` column where folder differed ({mismatch_str})")

    print(
        f"[CustomData] Found {len(parsed_pairs)} paired session(s) across {len(src_paths)} source dir(s) | "
        f"TX MAC filter: {selected_mac or 'ALL (unfiltered)'} | "
        f"Unified output MAC: {target_unified_mac or 'preserved'} | `role` column skipped"
    )

    out_root = Path(out_dir)
    labeled_rx1 = out_root / "labeled" / "rx1"
    labeled_rx2 = out_root / "labeled" / "rx2"
    raw_rx1 = out_root / "raw" / "rx1"
    raw_rx2 = out_root / "raw" / "rx2"

    if clean_out_dir:
        for sub in (out_root / "labeled", out_root / "raw"):
            if sub.exists():
                shutil.rmtree(sub)

    if chunk_sec > 0.0:
        print(
            f"[CustomData] Splitting captures into {chunk_sec:.2f}s contiguous chunks "
            "(useful for testing CV on single-rep recordings; for unbiased evaluation record separate reps)."
        )

    # Filter MACs, optionally filter classes, and materialize candidate session clips
    class_filter = set(classes) if classes else None
    clips_by_class: dict[str, list[tuple[str, list[dict], list[dict]]]] = {}

    for item in parsed_pairs:
        lbl = item["label"]
        if class_filter is not None and lbl not in class_filter:
            continue

        r1 = [r for r in item["recs1"] if selected_mac is None or r["mac"] == selected_mac]
        r2 = [r for r in item["recs2"] if selected_mac is None or r["mac"] == selected_mac]
        if len(r1) < 2 or len(r2) < 2:
            print(f"  ! Skipping {item['stem']} ({lbl}): too few packets after MAC filter (rx1={len(r1)}, rx2={len(r2)})")
            continue

        t1 = np.array([r["sync_ts"] for r in r1], dtype=np.float64)
        t2 = np.array([r["sync_ts"] for r in r2], dtype=np.float64)
        both_sync = all(r["sync_valid"] for r in r1) and all(r["sync_valid"] for r in r2)

        if both_sync:
            ov_start = max(float(t1.min()), float(t2.min()))
            ov_end = min(float(t1.max()), float(t2.max()))
        else:
            t1 = t1 - t1.min()
            t2 = t2 - t2.min()
            ov_start = 0.0
            ov_end = min(float(t1.max()), float(t2.max()))

        ov_dur = ov_end - ov_start
        if ov_dur < min_duration_sec:
            print(f"  ! Skipping {item['stem']} ({lbl}): overlap {ov_dur:.2f}s < {min_duration_sec:.2f}s")
            continue

        bucket = clips_by_class.setdefault(lbl, [])
        if chunk_sec > 0.0:
            n_chunks = int(ov_dur // chunk_sec)
            if n_chunks < 1:
                n_chunks = 1
            for ci in range(n_chunks):
                c0 = ov_start + ci * chunk_sec
                is_last = ci == n_chunks - 1
                c1 = ov_end if is_last else (c0 + chunk_sec)
                if is_last:
                    sub1 = [r for r, ts in zip(r1, t1) if c0 <= ts <= c1]
                    sub2 = [r for r, ts in zip(r2, t2) if c0 <= ts <= c1]
                else:
                    sub1 = [r for r, ts in zip(r1, t1) if c0 <= ts < c1]
                    sub2 = [r for r, ts in zip(r2, t2) if c0 <= ts < c1]
                if len(sub1) < 10 or len(sub2) < 10:
                    continue
                d1 = float(max(r["sync_ts"] for r in sub1) - min(r["sync_ts"] for r in sub1))
                d2 = float(max(r["sync_ts"] for r in sub2) - min(r["sync_ts"] for r in sub2))
                if min(d1, d2) >= min_duration_sec:
                    bucket.append((f"{item['stem']}_part{ci + 1:02d}", sub1, sub2))
        else:
            bucket.append((item["stem"], r1, r2))

    if not clips_by_class:
        raise ValueError("No valid sessions remained after filtering.")

    rng = np.random.default_rng(seed)
    total_labeled = 0
    total_raw = 0
    raw_counter = 1
    single_session_classes: list[str] = []

    for lbl in sorted(clips_by_class.keys()):
        clips = clips_by_class[lbl]
        n_total = len(clips)
        n_raw = min(max(0, raw_per_class), max(0, n_total - 1))
        perm = rng.permutation(n_total).tolist()
        raw_indices = set(perm[:n_raw])

        cls_lbl = 0
        cls_raw = 0
        for idx, (clip_name, sub1, sub2) in enumerate(clips):
            if idx in raw_indices:
                fname = f"raw_session_{raw_counter:04d}.csv"
                raw_counter += 1
                _write_no_role_records(raw_rx1 / fname, sub1, unified_mac=target_unified_mac)
                _write_no_role_records(raw_rx2 / fname, sub2, unified_mac=target_unified_mac)
                cls_raw += 1
                total_raw += 1
            else:
                # Rename stem cleanly under `labeled/{rx1,rx2}/<lbl>/` preserving clip name
                fname = f"{clip_name}.csv"
                _write_no_role_records(labeled_rx1 / lbl / fname, sub1, unified_mac=target_unified_mac)
                _write_no_role_records(labeled_rx2 / lbl / fname, sub2, unified_mac=target_unified_mac)
                cls_lbl += 1
                total_labeled += 1

        if cls_lbl < 2:
            single_session_classes.append(lbl)

        print(
            f"  - {lbl:<12} : {cls_lbl:3d} labeled session(s) + {cls_raw:3d} raw session(s) "
            f"(rx1={sum(len(c[1]) for c in clips)} pkts, rx2={sum(len(c[2]) for c in clips)} pkts)"
        )

    print(f"[CustomData] Done! Prepared {total_labeled} labeled session pairs and {total_raw} raw session pairs -> '{out_root}'.")
    if single_session_classes:
        print(
            f"[CustomData] Note: classes {single_session_classes} currently have only 1 labeled CSV pair each. "
            "With 1 recording per class, session-grouped CV cannot have that class in both train & val; "
            "record multiple reps (rep 01, 02, ...) OR pass `--chunk-sec 3.0` to split 10s recordings for a quick CV test."
        )

    return {
        "labeled_rx1": labeled_rx1,
        "labeled_rx2": labeled_rx2,
        "raw_rx1": raw_rx1,
        "raw_rx2": raw_rx2,
        "total_labeled": total_labeled,
        "total_raw": total_raw,
        "tx_mac": selected_mac or "ALL",
        "classes": sorted(clips_by_class.keys()),
    }
