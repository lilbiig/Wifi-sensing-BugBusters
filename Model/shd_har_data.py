"""
SHD-HAR Real Measured Dataset Adapter (`Model/SHD-HAR-Dataset-main/raw` -> `Model/data`).

Reads the RAW ESP32 CSI captures from the Zenodo SHD-HAR dataset:
  - `SHD-HAR-Dataset-main/raw/front/<activity>/<activity><N>.csv` -> mapped to `RX1`
  - `SHD-HAR-Dataset-main/raw/side/<activity>/<activity><N>.csv`  -> mapped to `RX2`
(Strictly uses `raw/` rather than `amplitude/` so full complex `[Imag, Real]` CSI
amplitude + sanitized phase across all 166 active 40 MHz HT subcarriers are preserved.)

Features:
  - Pairs matching `<activity><N>.csv` sessions across `front` and `side` (~12,091 pairs
    across 10 activities: `clap`, `jump`, `nopeople`, `punching`, `pushpull`, `rubhand`,
    `squatting`, `standing`, `twist`, `waving`).
  - Validates packet count & overlapping duration (`>= min_duration_sec`) so truncated
    captures (e.g. <1 window) are automatically skipped and replaced.
  - Splits real captures per class into TWO strictly disjoint session pools:
      1. `data/labeled/{rx1,rx2}/<activity>/<activity><N>.csv` (for Supervised & SSL eval)
      2. `data/raw/{rx1,rx2}/raw_session_XXXX.csv`            (unlabeled raw pool for SSL)
  - Supports `mode="convert"` (rewrites 25-col `esp-csi` CSVs into canonical 26-col
    `ESP32-CSI-Tool` CSVs) or `mode="link"` (zero-disk-space NTFS hardlinks of RAW CSVs).
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import numpy as np

STANDARD_26COL_HEADER = (
    "type,role,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,"
    "aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,"
    "secondary_channel,local_timestamp,ant,sig_len,rx_state,real_time_set,"
    "real_timestamp,len,CSI_DATA"
)

ALL_SHD_ACTIVITIES = (
    "clap",
    "jump",
    "nopeople",
    "punching",
    "pushpull",
    "rubhand",
    "squatting",
    "standing",
    "twist",
    "waving",
)


def _natural_key(p: Path) -> list[int | str]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.stem)]


def _extract_valid_shd_rows(
    raw_csv: Path,
    target_sig_mode: int = 1,
    target_len: int = 384,
) -> tuple[list[tuple[list[str], str]], float]:
    """
    Read a 25-column SHD-HAR RAW CSV (`type,id,mac,...,rx_state,len,first_word,data`),
    keep valid `rx_state == 0` packets matching `target_sig_mode` and `target_len`,
    and return `(rows, duration_sec)`.
    """
    text = raw_csv.read_text(encoding="utf-8", errors="ignore")
    rows: list[tuple[list[str], str]] = []
    timestamps_us: list[int] = []

    for line in text.splitlines():
        if not line.startswith("CSI_DATA,"):
            continue
        lb = line.find("[")
        rb = line.rfind("]")
        if lb == -1 or rb == -1 or rb <= lb + 1:
            continue

        cols = line[:lb].rstrip(',"\' ').split(",")
        if len(cols) < 24:
            continue

        try:
            sig_mode = int(cols[5])
            rx_state = int(cols[21])
            decl_len = int(cols[22])
            local_ts = int(cols[18])
        except ValueError:
            continue

        if rx_state != 0 or sig_mode != target_sig_mode or decl_len != target_len:
            continue

        csi_body = line[lb + 1 : rb].strip()
        rows.append((cols, csi_body))
        timestamps_us.append(local_ts)

    if len(timestamps_us) < 2:
        return rows, 0.0

    ts_arr = np.asarray(timestamps_us, dtype=np.float64)
    diffs = np.diff(ts_arr)
    rollovers = np.where(diffs < -2_000_000_000, 4_294_967_296.0, 0.0)
    ts_sec = (ts_arr + np.concatenate([[0.0], np.cumsum(rollovers)])) * 1e-6
    duration = float(ts_sec.max() - ts_sec.min())
    return rows, duration


def _write_converted_26col_csv(
    dst_csv: Path,
    rows: list[tuple[list[str], str]],
    role_label: str,
) -> None:
    """
    Write parsed 25-column `esp-csi` rows as canonical 26-column `ESP32-CSI-Tool` CSV:
    maps `id` -> `role` (`STA_FRONT` / `STA_SIDE`), sets `real_time_set=0, real_timestamp=0`,
    and formats `[x0,x1,...]` -> `[x0 x1 ...]`.
    """
    dst_csv.parent.mkdir(parents=True, exist_ok=True)
    out_lines = [STANDARD_26COL_HEADER]

    for cols, csi_body in rows:
        # cols[0]='CSI_DATA', cols[1]=id, cols[2..21]=mac..rx_state, cols[22]=len
        space_csi = "[" + csi_body.replace(",", " ") + "]"
        prefix_22 = ",".join([cols[0], role_label, *cols[2:22]])
        out_lines.append(f"{prefix_22},0,0,{cols[22]},{space_csi}")

    dst_csv.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


def _link_or_copy_raw_csv(src_csv: Path, dst_csv: Path) -> None:
    """Create a zero-disk-space NTFS hardlink of `src_csv` at `dst_csv` (fallback: copy)."""
    dst_csv.parent.mkdir(parents=True, exist_ok=True)
    if dst_csv.exists():
        dst_csv.unlink()
    try:
        os.link(src_csv, dst_csv)
    except OSError:
        shutil.copy2(src_csv, dst_csv)


def prepare_shd_har_dataset(
    shd_root: str | Path = Path(__file__).resolve().parent / "SHD-HAR-Dataset-main",
    out_dir: str | Path = Path(__file__).resolve().parent / "data",
    classes: list[str] | None = None,
    labeled_per_class: int = 15,
    raw_per_class: int = 15,
    min_duration_sec: float = 1.5,
    mode: str = "convert",
    clean_out_dir: bool = True,
    seed: int = 42,
) -> dict[str, Path]:
    """
    Adapt RAW measured Wi-Fi CSI files from `SHD-HAR-Dataset-main/raw/{front,side}`
    into `Model/data/{labeled,raw}/{rx1,rx2}` so they seamlessly replace synthetic data.

    Args:
        shd_root: Path to `SHD-HAR-Dataset-main` containing `raw/front` and `raw/side`.
        out_dir: Target dataset directory (`Model/data`).
        classes: Optional subset of activity names (default: all 10 SHD-HAR activities).
        labeled_per_class: Number of paired sessions per class for `data/labeled/`
                           (`<= 0` selects all available valid sessions after `raw_per_class`).
        raw_per_class: Number of disjoint paired sessions per class placed into `data/raw/`
                       with anonymized `raw_session_XXXX.csv` names for SSL pretraining.
        min_duration_sec: Minimum valid capture duration required on BOTH `front` and `side`.
        mode: `"convert"` (writes standard 26-column `ESP32-CSI-Tool` CSVs) or
              `"link"` (hardlinks original 25-column RAW CSVs with zero extra disk usage).
        clean_out_dir: Remove existing `labeled/` and `raw/` under `out_dir` before writing
                       so old synthetic data is never mixed with real captures.
        seed: Deterministic RNG seed for selecting sessions per class.
    """
    shd_path = Path(shd_root)
    front_root = shd_path / "raw" / "front"
    side_root = shd_path / "raw" / "side"
    if not front_root.exists() or not side_root.exists():
        raise FileNotFoundError(
            f"Expected SHD-HAR RAW directories at '{front_root}' and '{side_root}'."
        )

    if mode not in {"convert", "link"}:
        raise ValueError(f"mode must be 'convert' or 'link', got '{mode}'.")

    available_classes = sorted(
        p.name for p in front_root.iterdir() if p.is_dir() and (side_root / p.name).is_dir()
    )
    selected_classes = classes if classes else available_classes
    missing = [c for c in selected_classes if c not in available_classes]
    if missing:
        raise ValueError(
            f"Requested class(es) {missing} not found in SHD-HAR raw/. "
            f"Available: {available_classes}"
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

    rng = np.random.default_rng(seed)
    total_labeled = 0
    total_raw = 0
    total_skipped_short = 0
    raw_global_counter = 1

    print(
        f"[SHD-HAR] Adapting RAW captures from '{shd_path / 'raw'}' -> '{out_root}' "
        f"(mode={mode}, classes={len(selected_classes)}, "
        f"labeled/class={'ALL' if labeled_per_class <= 0 else labeled_per_class}, "
        f"raw/class={raw_per_class})..."
    )

    for cls_name in selected_classes:
        f_map = {p.stem.lower(): p for p in (front_root / cls_name).glob("*.csv")}
        s_map = {p.stem.lower(): p for p in (side_root / cls_name).glob("*.csv")}
        common_stems = sorted(set(f_map.keys()) & set(s_map.keys()), key=lambda s: _natural_key(Path(s)))

        perm = rng.permutation(len(common_stems)).tolist()
        target_raw = max(0, raw_per_class)
        want_all_labeled = labeled_per_class <= 0
        target_lbl = (
            max(0, len(common_stems) - target_raw) if want_all_labeled else labeled_per_class
        )

        cls_lbl_count = 0
        cls_raw_count = 0

        for idx in perm:
            if cls_lbl_count >= target_lbl and cls_raw_count >= target_raw:
                break

            stem = common_stems[idx]
            p_front = f_map[stem]
            p_side = s_map[stem]

            rows_f, dur_f = _extract_valid_shd_rows(p_front)
            if dur_f < min_duration_sec:
                total_skipped_short += 1
                continue

            rows_s, dur_s = _extract_valid_shd_rows(p_side)
            if dur_s < min_duration_sec:
                total_skipped_short += 1
                continue

            # Populate labeled pool first, then disjoint raw unlabeled pool
            if cls_lbl_count < target_lbl:
                cls_lbl_count += 1
                fname = f"{stem}.csv"
                dst1 = labeled_rx1 / cls_name / fname
                dst2 = labeled_rx2 / cls_name / fname
                total_labeled += 1
            else:
                cls_raw_count += 1
                fname = f"raw_session_{raw_global_counter:04d}.csv"
                raw_global_counter += 1
                dst1 = raw_rx1 / fname
                dst2 = raw_rx2 / fname
                total_raw += 1

            if mode == "convert":
                _write_converted_26col_csv(dst1, rows_f, role_label="STA_FRONT")
                _write_converted_26col_csv(dst2, rows_s, role_label="STA_SIDE")
            else:
                _link_or_copy_raw_csv(p_front, dst1)
                _link_or_copy_raw_csv(p_side, dst2)

        print(
            f"  - {cls_name:<10} : {cls_lbl_count:4d} labeled pairs + "
            f"{cls_raw_count:4d} disjoint raw pairs (from {len(common_stems)} available)"
        )

    print(
        f"[SHD-HAR] Done! Prepared {total_labeled} labeled session pairs and "
        f"{total_raw} unlabeled raw session pairs "
        f"(skipped {total_skipped_short} short/truncated captures < {min_duration_sec:.1f}s)."
    )
    return {
        "labeled_rx1": labeled_rx1,
        "labeled_rx2": labeled_rx2,
        "raw_rx1": raw_rx1,
        "raw_rx2": raw_rx2,
    }
