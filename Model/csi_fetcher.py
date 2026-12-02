"""
ESP32-CSI-Tool & Espressif esp-csi CSV Fetcher, Parser, and Dual-RX Dataset Builder.

Natively supports BOTH standard ESP32 CSI CSV formats:
  1. 26-column `ESP32-CSI-Tool` format:
     type,role,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,
     aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,
     secondary_channel,local_timestamp,ant,sig_len,rx_state,real_time_set,
     real_timestamp,len,CSI_DATA   (e.g. `[x0 x1 ... xn]`)

  2. 25-column `esp-csi` / SHD-HAR RAW format:
     type,id,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,
     aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,
     secondary_channel,local_timestamp,ant,sig_len,rx_state,len,first_word,
     data                          (e.g. `"[x0,x1,...,xn]"`)

Supports both 20 MHz (`128` bytes -> `52` active LLTF subcarriers) and
40 MHz HT (`384` bytes -> `166` active LLTF + HT-LTF subcarriers),
dual-RX time alignment/resampling, and Session-Grouped Stratified K-Fold CV.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import numpy as np
import torch
from torch.utils.data import Dataset

# --- 20 MHz frames (`128` bytes = `64` pairs, ESP32-CSI-Tool default) ---
# Espressif stores the 20 MHz LLTF in FFT order: subcarriers [0..31, -32..-1].
# Nulls: DC (pos 0) + guards +27..+31 (pos 27..31) and -32..-27 (pos 32..37).
# Active: -26..-1 (pos 38..63) and +1..+26 (pos 1..26), returned in ascending frequency order.
LLTF20_52_INDICES = np.array(
    list(range(38, 64)) + list(range(1, 27)), dtype=np.int64
)

# --- 40 MHz HT frames (`384` bytes = `192` pairs, e.g. SHD-HAR / esp-csi) ---
# LLTF [0..63] here is one 20 MHz half on the 40 MHz grid -> centered layout
# (guards 0..5 & 59..63, DC 32), verified against the zero bytes in SHD-HAR captures.
LLTF40_52_INDICES = np.array(
    [i for i in range(6, 59) if i != 32], dtype=np.int64
)
LLTF_52_INDICES = LLTF40_52_INDICES  # backwards-compatible alias

# HT-LTF [64..191] is ONE 128-point HT40 symbol stored as [0..63, -64..-1]:
#   pos 64..127  -> subcarriers 0..63   (nulls: 0, 1 (DC) and 59..63 (guard))
#   pos 128..191 -> subcarriers -64..-1 (nulls: -64..-59 (guard) and -1 (DC))
# Exact complement of the 26 null pairs (52 null bytes observed in SHD-HAR).
# Output order: LLTF (52) | HT-LTF negative half -58..-2 (57) | HT-LTF positive half 2..58 (57)
_HT40_NULL_PAIRS = {
    *range(0, 6),
    32,
    *range(59, 66),
    *range(123, 134),
    191,
}
_HT40_ACTIVE = [i for i in range(192) if i not in _HT40_NULL_PAIRS]
HT40_166_INDICES = np.array(
    [i for i in _HT40_ACTIVE if i < 64]
    + [i for i in _HT40_ACTIVE if i >= 128]
    + [i for i in _HT40_ACTIVE if 64 <= i < 128],
    dtype=np.int64,
)
# Phase sanitization blocks: LLTF and the full (frequency-ordered) HT-LTF symbol
HT40_BLOCK_SLICES = (slice(0, 52), slice(52, 166))


@dataclass(slots=True)
class CSIPacketStream:
    """Parsed packet stream from a single ESP32 receiver CSV file."""

    source_file: Path
    timestamps_sec: np.ndarray      # shape: (N,) relative or epoch seconds
    real_time_valid: bool           # True if synchronized real_timestamp was used
    rssi: np.ndarray                # shape: (N,) float32
    noise_floor: np.ndarray         # shape: (N,) float32
    amplitude: np.ndarray           # shape: (N, S) float32
    phase: np.ndarray               # shape: (N, S) float32 (sanitized)
    macs: set[str]
    labels: list[str] | None        # Per-packet labels if CSV has a trailing `label` column


@dataclass(slots=True)
class FetchConfig:
    """Configuration for parsing and pairing 2-RX ESP32 CSI CSVs."""

    tx_mac: str | None = None               # Optional TX MAC filter
    expected_csi_bytes: int | None = None   # None = auto-detect mode (128 or 384); or force 128/384
    use_active_subcarriers: bool = True     # 128B -> 52 active; 384B -> 166 active
    lltf52_only: bool = False               # If True, extract only 52 LLTF subcarriers even from 384B
    sanitize_phase: bool = True             # Remove CFO/SFO linear phase slope & offset
    include_phase: bool = True              # Stack [amp, phase] per RX; if False, [amp] only
    resample_hz: float = 50.0               # Uniform resampling grid (Hz) to sync RX1 & RX2
    window_size: int = 64                   # Time steps T per sample window
    window_stride: int = 32                 # Sliding window step size
    max_sessions_per_class: int | None = None  # Optional cap per class when loading huge folders


def _sanitize_phase_block(block_phase: np.ndarray) -> np.ndarray:
    """Unwrap phase and remove linear SFO slope + mean CFO offset on a contiguous OFDM block."""
    unwrapped = np.unwrap(block_phase, axis=1)
    num_sub = unwrapped.shape[1]
    if num_sub < 2:
        return unwrapped.astype(np.float32)

    k = np.arange(num_sub, dtype=np.float64)[None, :]
    slope = (unwrapped[:, -1:] - unwrapped[:, :1]) / float(num_sub - 1)
    intercept = np.mean(unwrapped, axis=1, keepdims=True)
    sanitized = unwrapped - slope * (k - (num_sub - 1) / 2.0) - intercept
    return sanitized.astype(np.float32)


def sanitize_csi_phase(raw_phase: np.ndarray) -> np.ndarray:
    """
    Unwrap phase across subcarriers and remove linear phase slope (SFO/packet boundary)
    and constant offset (CFO) per packet.
    For 166-subcarrier HT40 frames (LLTF + HT-LTF1 + HT-LTF2), sanitizes each LTF block
    independently so inter-LTF phase jumps do not bias slope estimation.
    """
    if raw_phase.shape[1] == 166:
        blocks = [_sanitize_phase_block(raw_phase[:, sl]) for sl in HT40_BLOCK_SLICES]
        return np.concatenate(blocks, axis=1)
    return _sanitize_phase_block(raw_phase)


def _parse_csi_array(csi_str: str) -> np.ndarray | None:
    """Parse `[x0 x1 ... xn]` or `x0,x1,...,xn` into float32 int8 complex pairs."""
    cleaned = csi_str.strip().strip('"').strip("'").strip("[]")
    if "," in cleaned:
        cleaned = cleaned.replace(",", " ")
    arr = np.fromstring(cleaned, dtype=np.int16, sep=" ")
    if arr.size < 8 or arr.size % 2 != 0:
        return None
    return arr.astype(np.float32)


def parse_esp32_csi_csv(
    csv_path: str | Path,
    config: FetchConfig | None = None,
) -> CSIPacketStream:
    """
    Read and parse a single ESP32 CSI CSV file (supports both 26-column `ESP32-CSI-Tool`
    and 25-column `esp-csi` / SHD-HAR RAW formats, with or without header).
    Automatically skips corrupt/boot lines and `rx_state != 0` error frames.
    """
    cfg = config or FetchConfig()
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    tx_mac_norm = cfg.tx_mac.upper() if cfg.tx_mac else None

    # Metadata tuple: (mac, rssi, noise_floor, local_ts, real_ts, real_time_set, declared_len, csi_body, opt_label)
    meta_rows: list[tuple[str, float, float, int, float, int, int, str, str | None]] = []

    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()

    # Optional header-based column offsets relative to `type` (`CSI_DATA`)
    hdr_offs: dict[str, int] | None = None
    pc_col_idx: int | None = None
    if lines:
        first_line = lines[0].strip()
        if not first_line.startswith("CSI_DATA,") and ("mac" in first_line and "len" in first_line):
            hdr_cols = [h.strip() for h in first_line.split(",")]
            hdr_map = {name: i for i, name in enumerate(hdr_cols)}
            base_idx = hdr_map.get("type", 0)
            pc_col_idx = hdr_map.get("pc_time")
            req_keys = ("mac", "rssi", "noise_floor", "local_timestamp", "rx_state", "len")
            if all(k in hdr_map and hdr_map[k] >= base_idx for k in req_keys):
                hdr_offs = {
                    k: hdr_map[k] - base_idx
                    for k in (*req_keys, "real_time_set", "real_timestamp")
                    if k in hdr_map and hdr_map[k] >= base_idx
                }

    for line in lines:
        lb = line.find("[")
        rb = line.rfind("]")
        if lb == -1 or rb == -1 or rb <= lb + 1:
            continue

        pc_ts_val: float | None = None
        if line.startswith("CSI_DATA,"):
            std_prefix = line[:lb].rstrip(',"\' ')
        else:
            csi_pos = line.find(",CSI_DATA,", 0, lb)
            if csi_pos == -1:
                continue
            extra_cols = line[:csi_pos].split(",")
            p_idx = 0 if pc_col_idx is None else pc_col_idx
            try:
                pc_ts_val = float(extra_cols[p_idx])
            except (ValueError, IndexError):
                pc_ts_val = None
            std_prefix = line[csi_pos + 1 : lb].rstrip(',"\' ')

        csi_body = line[lb + 1 : rb]
        suffix = line[rb + 1 :].lstrip(',"\' ').strip()
        cols = std_prefix.split(",")

        n_cols = len(cols)
        if n_cols < 23:
            continue

        try:
            if hdr_offs is not None:
                mac = cols[hdr_offs["mac"]].strip().upper()
                if tx_mac_norm and mac != tx_mac_norm:
                    continue

                rx_state = int(cols[hdr_offs["rx_state"]])
                if rx_state != 0:
                    continue

                rssi = float(cols[hdr_offs["rssi"]])
                noise_floor = float(cols[hdr_offs["noise_floor"]])
                local_ts = int(cols[hdr_offs["local_timestamp"]])
                declared_len = int(cols[hdr_offs["len"]])
                real_time_set = int(cols[hdr_offs["real_time_set"]]) if "real_time_set" in hdr_offs else 0
                real_ts = float(cols[hdr_offs["real_timestamp"]]) if "real_timestamp" in hdr_offs else 0.0
            else:
                if n_cols < 24:
                    continue
                mac = cols[2].strip().upper()
                if tx_mac_norm and mac != tx_mac_norm:
                    continue

                rx_state = int(cols[21])
                if rx_state != 0:
                    continue

                rssi = float(cols[3])
                noise_floor = float(cols[14])
                local_ts = int(cols[18])  # microseconds

                if n_cols >= 25:
                    # 26-column ESP32-CSI-Tool format: ..., rx_state(21), real_time_set(22), real_ts(23), len(24)
                    real_time_set = int(cols[22])
                    real_ts = float(cols[23])
                    declared_len = int(cols[24])
                else:
                    # 25-column esp-csi / SHD-HAR format: ..., rx_state(21), len(22), first_word(23)
                    declared_len = int(cols[22])
                    real_time_set = 0
                    real_ts = 0.0

            if pc_ts_val is not None:
                real_time_set = 1
                real_ts = pc_ts_val

            if declared_len < 8 or declared_len % 2 != 0:
                continue

            opt_label = suffix.split(",")[0].strip() if suffix else None
        except (ValueError, IndexError):
            continue

        meta_rows.append(
            (mac, rssi, noise_floor, local_ts, real_ts, real_time_set, declared_len, csi_body, opt_label)
        )

    if not meta_rows:
        raise ValueError(f"No valid CSI_DATA packets found in {path}")

    # Determine target CSI byte length (explicit config or statistical mode of declared_len)
    target_bytes = cfg.expected_csi_bytes
    if target_bytes is None:
        decl_lens = np.array([r[6] for r in meta_rows], dtype=np.int32)
        vals, counts = np.unique(decl_lens, return_counts=True)
        target_bytes = int(vals[np.argmax(counts)])

    candidates = [r for r in meta_rows if r[6] == target_bytes]
    if not candidates:
        available = sorted({r[6] for r in meta_rows})
        raise ValueError(
            f"No packets in {path} matched expected_csi_bytes={target_bytes}. "
            f"Available lengths: {available}"
        )

    # Fast vectorized parse when all candidate rows are well-formed (4x faster on large CSVs)
    joined = " ".join(r[7] for r in candidates)
    if "," in joined:
        joined = joined.replace(",", " ")
    flat_vals = np.fromstring(joined, dtype=np.int16, sep=" ")

    if flat_vals.size == len(candidates) * target_bytes:
        csi_mat = flat_vals.reshape(len(candidates), target_bytes).astype(np.float32)
        valid_rows = candidates
    else:
        # Handle firmware declaring 384 bytes while emitting 128 LLTF values, or truncated rows
        valid_rows = []
        parsed_vecs: list[np.ndarray] = []
        for r in meta_rows:
            arr = _parse_csi_array(r[7])
            if arr is not None:
                parsed_vecs.append(arr)
                valid_rows.append(r)
        if not valid_rows:
            raise ValueError(f"All candidate CSI arrays were malformed in {path}")

        actual_lens = np.array([v.size for v in parsed_vecs], dtype=np.int32)
        eff_target = (
            cfg.expected_csi_bytes
            if cfg.expected_csi_bytes is not None
            else int(np.unique(actual_lens)[np.argmax(np.unique(actual_lens, return_counts=True)[1])])
        )
        kept_rows: list[tuple] = []
        kept_vecs: list[np.ndarray] = []
        for r, vec in zip(valid_rows, parsed_vecs):
            if vec.size >= eff_target:
                kept_vecs.append(vec[:eff_target])
                kept_rows.append(r)
        if not kept_rows:
            raise ValueError(f"No CSI arrays matched length {eff_target} in {path}")
        valid_rows = kept_rows
        csi_mat = np.stack(kept_vecs, axis=0)

    macs = {r[0] for r in valid_rows}
    rssi_arr = np.array([r[1] for r in valid_rows], dtype=np.float32)
    nf_arr = np.array([r[2] for r in valid_rows], dtype=np.float32)
    local_ts_arr = np.array([r[3] for r in valid_rows], dtype=np.float64)
    real_ts_arr = np.array([r[4] for r in valid_rows], dtype=np.float64)
    rt_set_arr = np.array([r[5] for r in valid_rows], dtype=np.int32)

    # Unwrap 32-bit ESP32 microsecond local_timestamp rollover (~4294.97 sec)
    diffs = np.diff(local_ts_arr)
    rollovers = np.where(diffs < -2_000_000_000, 4_294_967_296.0, 0.0)
    local_sec = (local_ts_arr + np.concatenate([[0.0], np.cumsum(rollovers)])) * 1e-6

    # Use real_timestamp if populated and strictly progressing; otherwise relative local clock
    real_valid = bool(np.all(rt_set_arr == 1) and (np.ptp(real_ts_arr) > 0.0))
    if real_valid:
        ts_sec = real_ts_arr * 1e-3 if np.median(real_ts_arr) > 1e11 else real_ts_arr
    else:
        ts_sec = local_sec - local_sec[0]

    # ESP32 CSI byte layout: [Imag_0, Real_0, Imag_1, Real_1, ...]
    imag = csi_mat[:, 0::2]
    real = csi_mat[:, 1::2]
    num_subcarriers = imag.shape[1]

    if cfg.lltf52_only and num_subcarriers == 192:
        imag = imag[:, LLTF40_52_INDICES]
        real = real[:, LLTF40_52_INDICES]
    elif (cfg.use_active_subcarriers or cfg.lltf52_only) and num_subcarriers == 64:
        # ESP32 AP mode often outputs centered [-32..31] even in 128-byte packets,
        # while PASSIVE sniffer mode outputs FFT order [0..31, -32..-1].
        # Compare energy at each layout's null guard positions to pick the true active set.
        raw_amp = np.hypot(imag, real)
        centered_null_amp = float(raw_amp[:, [2, 3, 4, 5, 59, 60, 61, 62, 63]].mean())
        fft_null_amp = float(raw_amp[:, [27, 28, 29, 30, 31, 33, 34, 35, 36, 37]].mean())
        idx_64 = (
            LLTF40_52_INDICES
            if centered_null_amp < fft_null_amp * 0.5 and centered_null_amp < 2.0
            else LLTF20_52_INDICES
        )
        imag = imag[:, idx_64]
        real = real[:, idx_64]
    elif cfg.use_active_subcarriers and num_subcarriers == 192:
        imag = imag[:, HT40_166_INDICES]
        real = real[:, HT40_166_INDICES]
    else:
        # Discard first 2 invalid complex pairs (4 bytes) per ESP32 hardware specification
        imag = imag[:, 2:]
        real = real[:, 2:]

    amplitude = np.hypot(imag, real).astype(np.float32)
    raw_phase = np.arctan2(imag, real)
    phase = sanitize_csi_phase(raw_phase) if cfg.sanitize_phase else raw_phase.astype(np.float32)

    has_labels = all(r[8] is not None and r[8] != "" for r in valid_rows)
    labels = [str(r[8]) for r in valid_rows] if has_labels else None

    return CSIPacketStream(
        source_file=path,
        timestamps_sec=ts_sec,
        real_time_valid=real_valid,
        rssi=rssi_arr,
        noise_floor=nf_arr,
        amplitude=amplitude,
        phase=phase,
        macs=macs,
        labels=labels,
    )


def _resample_stream(
    stream: CSIPacketStream,
    grid_t: np.ndarray,
    include_phase: bool,
) -> np.ndarray:
    """
    Linearly interpolate a packet stream onto uniform timestamps `grid_t`.
    Returns tensor array of shape `(C_rx, len(grid_t), S)`.
    """
    order = np.argsort(stream.timestamps_sec, kind="mergesort")
    t_src = stream.timestamps_sec[order]
    amp_src = stream.amplitude[order]
    phase_src = stream.phase[order]

    unique_mask = np.concatenate([[True], np.diff(t_src) > 1e-9])
    t_src = t_src[unique_mask]
    amp_src = amp_src[unique_mask]
    phase_src = phase_src[unique_mask]

    n_sub = amp_src.shape[1]
    amp_interp = np.empty((grid_t.size, n_sub), dtype=np.float32)
    for s in range(n_sub):
        amp_interp[:, s] = np.interp(grid_t, t_src, amp_src[:, s])

    if not include_phase:
        return amp_interp[None, :, :]  # (1, T_total, S)

    phase_interp = np.empty((grid_t.size, n_sub), dtype=np.float32)
    for s in range(n_sub):
        phase_interp[:, s] = np.interp(grid_t, t_src, phase_src[:, s])

    return np.stack([amp_interp, phase_interp], axis=0)  # (2, T_total, S)


def align_and_window_dual_rx(
    rx1: CSIPacketStream,
    rx2: CSIPacketStream,
    config: FetchConfig | None = None,
) -> tuple[np.ndarray, list[str] | None]:
    """
    Synchronize RX1 and RX2 CSI streams onto a common uniform time grid and slice into
    windows of shape `(N_windows, C, T, S)` where:
      - `C = 4` if `include_phase=True` (`[rx1_amp, rx1_phase, rx2_amp, rx2_phase]`)
      - `C = 2` if `include_phase=False` (`[rx1_amp, rx2_amp]`)
      - `T = config.window_size`
      - `S = subcarriers` (`52` for 20 MHz LLTF, `166` for 40 MHz HT)
    """
    cfg = config or FetchConfig()
    if rx1.amplitude.shape[1] != rx2.amplitude.shape[1]:
        raise ValueError(
            f"Subcarrier mismatch between RX1 ({rx1.amplitude.shape[1]}) "
            f"and RX2 ({rx2.amplitude.shape[1]})"
        )

    if rx1.real_time_valid and rx2.real_time_valid:
        t_start = max(float(rx1.timestamps_sec.min()), float(rx2.timestamps_sec.min()))
        t_end = min(float(rx1.timestamps_sec.max()), float(rx2.timestamps_sec.max()))
        t1 = rx1.timestamps_sec
        t2 = rx2.timestamps_sec
    else:
        t1 = rx1.timestamps_sec - rx1.timestamps_sec.min()
        t2 = rx2.timestamps_sec - rx2.timestamps_sec.min()
        rx1 = CSIPacketStream(
            rx1.source_file, t1, False, rx1.rssi, rx1.noise_floor,
            rx1.amplitude, rx1.phase, rx1.macs, rx1.labels
        )
        rx2 = CSIPacketStream(
            rx2.source_file, t2, False, rx2.rssi, rx2.noise_floor,
            rx2.amplitude, rx2.phase, rx2.macs, rx2.labels
        )
        t_start = 0.0
        t_end = min(float(t1.max()), float(t2.max()))

    dt = 1.0 / cfg.resample_hz
    if t_end - t_start < cfg.window_size * dt:
        raise ValueError(
            f"Overlapping duration ({t_end - t_start:.2f}s) between {rx1.source_file.name} and "
            f"{rx2.source_file.name} is shorter than one window ({cfg.window_size * dt:.2f}s)."
        )

    grid_t = np.arange(t_start, t_end, dt, dtype=np.float64)
    feat1 = _resample_stream(rx1, grid_t, cfg.include_phase)
    feat2 = _resample_stream(rx2, grid_t, cfg.include_phase)
    fused = np.concatenate([feat1, feat2], axis=0)

    src_labels = rx1.labels or rx2.labels
    src_ts = t1 if rx1.labels is not None else t2

    windows: list[np.ndarray] = []
    win_labels: list[str] = []

    total_steps = fused.shape[1]
    for start in range(0, total_steps - cfg.window_size + 1, cfg.window_stride):
        end = start + cfg.window_size
        win = fused[:, start:end, :]
        windows.append(win)

        if src_labels is not None:
            t_mid_low = grid_t[start]
            t_mid_high = grid_t[end - 1]
            mask = (src_ts >= t_mid_low) & (src_ts <= t_mid_high)
            if np.any(mask):
                sub_lbls = [src_labels[i] for i in np.nonzero(mask)[0]]
                vals, counts = np.unique(sub_lbls, return_counts=True)
                win_labels.append(str(vals[np.argmax(counts)]))
            else:
                nearest_idx = int(np.argmin(np.abs(src_ts - 0.5 * (t_mid_low + t_mid_high))))
                win_labels.append(src_labels[nearest_idx])

    stacked = np.stack(windows, axis=0).astype(np.float32)
    return stacked, (win_labels if src_labels is not None else None)


def _natural_sort_key(text: str) -> list[int | str]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def _infer_label_from_stem(stem: str) -> str | None:
    """
    Infer label from filenames while preserving compound labels:
      - `walk_2p_01.csv`     -> `walk_2p`
      - `walk_session01.csv` -> `walk`
      - `clap12.csv`         -> `clap`
      - `rx1_sit_02.csv`     -> `sit`
      - `raw_01.csv`         -> `None`
    """
    parts = [p for p in re.split(r"[_\-\s]+", stem.lower()) if p]
    parts = [p for p in parts if p not in {"rx1", "rx2", "rx", "front", "side", "csi"}]
    while parts and (
        parts[-1].isdigit()
        or re.fullmatch(r"(session|capture|rep|take|clip|part)\d*", parts[-1]) is not None
    ):
        parts.pop()
    if not parts:
        return None
    if len(parts) == 1:
        head = re.sub(r"\d+$", "", parts[0])
    else:
        head = "_".join(parts)
    if not head or head in {"raw", "unlabeled", "unlabelled", "session", "capture", "data"}:
        return None
    return head


def discover_dual_rx_pairs(
    rx1_dir: str | Path,
    rx2_dir: str | Path,
) -> list[tuple[Path, Path, str | None]]:
    """
    Match CSV files from `rx1_dir` and `rx2_dir` by relative path or normalized filename.

    Supports:
      1) Subfolder-per-class: `rx1_dir/<label>/session1.csv` <-> `rx2_dir/<label>/session1.csv`
                              (including `SHD-HAR/raw/front/<label>/<label>1.csv` <-> `side/...`)
      2) Flat directory:      `rx1_dir/walk_01.csv`          <-> `rx2_dir/walk_01.csv`

    Returns naturally sorted list of `(rx1_csv, rx2_csv, folder_or_filename_label_or_None)`.
    """
    d1 = Path(rx1_dir)
    d2 = Path(rx2_dir)
    if not d1.exists() or not d2.exists():
        raise FileNotFoundError(f"Both RX directories must exist: rx1={d1}, rx2={d2}")

    def _norm_key(base: Path, p: Path) -> str:
        rel = p.relative_to(base).as_posix()
        rel = re.sub(r"(^|/)(rx[12]|front|side)([_\-])", r"\1", rel, flags=re.IGNORECASE)
        return rel.lower()

    map1 = {_norm_key(d1, p): p for p in d1.rglob("*.csv")}
    map2 = {_norm_key(d2, p): p for p in d2.rglob("*.csv")}

    shared_keys = sorted(set(map1.keys()) & set(map2.keys()), key=_natural_sort_key)
    if not shared_keys:
        raise ValueError(
            f"No matching CSV pairs found between {d1} ({len(map1)} CSVs) "
            f"and {d2} ({len(map2)} CSVs). Ensure paired sessions share filenames."
        )

    pairs: list[tuple[Path, Path, str | None]] = []
    for k in shared_keys:
        p1, p2 = map1[k], map2[k]
        rel_parts = p1.relative_to(d1).parts
        if len(rel_parts) >= 2:
            inferred_label: str | None = rel_parts[0]
            if inferred_label.lower() in {"raw", "unlabeled", "unlabelled"}:
                inferred_label = None
        else:
            inferred_label = _infer_label_from_stem(p1.stem)
        pairs.append((p1, p2, inferred_label))

    return pairs


@dataclass(slots=True)
class CSIDatasetBundle:
    """Loaded 2-RX CSI windows paired with labels and recording session IDs."""

    X: np.ndarray               # shape: (N_windows, C, T, S), float32
    y: np.ndarray | None        # shape: (N_windows,), int64 or None if unlabeled
    class_names: list[str]      # sorted class names (empty if unlabeled)
    session_ids: np.ndarray     # shape: (N_windows,), int64 ID of source CSV pair
    session_names: list[str]    # session_names[sid] -> human-readable pair label/path


def load_dual_rx_dataset(
    rx1_dir: str | Path,
    rx2_dir: str | Path,
    config: FetchConfig | None = None,
    require_labels: bool = False,
) -> CSIDatasetBundle:
    """
    Fetch paired RX1 & RX2 CSV sessions and return a `CSIDatasetBundle`.
    Gracefully skips any truncated/corrupt CSV pair shorter than one window, and
    respects `config.max_sessions_per_class` when loading large datasets directly.
    """
    cfg = config or FetchConfig()
    d1 = Path(rx1_dir)
    pairs = discover_dual_rx_pairs(rx1_dir, rx2_dir)

    all_x: list[np.ndarray] = []
    all_str_labels: list[str] = []
    all_session_ids: list[np.ndarray] = []
    session_names: list[str] = []
    unlabeled_found = False
    skipped_pairs = 0
    accepted_per_bucket: dict[str, int] = {}

    for p1, p2, file_label in pairs:
        bucket = file_label or "__unlabeled__"
        if (
            cfg.max_sessions_per_class is not None
            and accepted_per_bucket.get(bucket, 0) >= cfg.max_sessions_per_class
        ):
            continue

        try:
            s1 = parse_esp32_csi_csv(p1, cfg)
            s2 = parse_esp32_csi_csv(p2, cfg)
            windows, pkt_labels = align_and_window_dual_rx(s1, s2, cfg)
        except ValueError:
            skipped_pairs += 1
            continue

        if pkt_labels is not None:
            lbls = pkt_labels
        elif file_label is not None:
            lbls = [file_label] * len(windows)
        else:
            lbls = None

        if lbls is None:
            if require_labels:
                continue
            unlabeled_found = True
        else:
            all_str_labels.extend(lbls)

        accepted_per_bucket[bucket] = accepted_per_bucket.get(bucket, 0) + 1
        sid = len(session_names)
        session_names.append(p1.relative_to(d1).as_posix())
        all_session_ids.append(np.full(len(windows), sid, dtype=np.int64))
        all_x.append(windows)

    if skipped_pairs > 0:
        print(f"[CSIFetcher] Skipped {skipped_pairs} short/malformed CSV pair(s) (<1 window).")

    if not all_x:
        raise ValueError(
            f"No usable CSI windows loaded from rx1={rx1_dir}, rx2={rx2_dir} "
            f"(require_labels={require_labels}, skipped={skipped_pairs})."
        )

    X = np.concatenate(all_x, axis=0)
    session_ids = np.concatenate(all_session_ids, axis=0)

    if unlabeled_found or not all_str_labels:
        return CSIDatasetBundle(
            X=X,
            y=None,
            class_names=[],
            session_ids=session_ids,
            session_names=session_names,
        )

    class_names = sorted(set(all_str_labels))
    label_to_idx = {name: i for i, name in enumerate(class_names)}
    y = np.array([label_to_idx[name] for name in all_str_labels], dtype=np.int64)
    return CSIDatasetBundle(
        X=X,
        y=y,
        class_names=class_names,
        session_ids=session_ids,
        session_names=session_names,
    )


@dataclass(slots=True)
class ChannelNormalizer:
    """
    CSI Normalizer supporting two modes:
      - `global` (default): per-channel mean/std across `(N, T, S)`.
      - `window_demean`: subtracts each window's temporal mean per `(channel, subcarrier)`
        along `T` (removing static room/session multipath offset without erasing empty-room
        low variance), then scales by one dataset-level scalar per modality (`amp` / `phase`).
    """

    mean: np.ndarray  # shape (1, C, 1, 1)
    std: np.ndarray   # shape (1, C, 1, 1)
    norm_mode: str = "global"

    @classmethod
    def fit(cls, X: np.ndarray, norm_mode: str = "global") -> ChannelNormalizer:
        C = int(X.shape[1])
        if norm_mode == "window_demean":
            x_dem = X - X.mean(axis=2, keepdims=True)
            mean = np.zeros((1, C, 1, 1), dtype=np.float32)
            std = np.ones((1, C, 1, 1), dtype=np.float32)
            if C == 4:
                amp_s = max(float(x_dem[:, [0, 2], :, :].std()), 1e-6)
                pha_s = max(float(x_dem[:, [1, 3], :, :].std()), 1e-6)
                std[0, 0, 0, 0] = amp_s
                std[0, 2, 0, 0] = amp_s
                std[0, 1, 0, 0] = pha_s
                std[0, 3, 0, 0] = pha_s
            else:
                s = max(float(x_dem.std()), 1e-6)
                std.fill(s)
            return cls(mean=mean, std=std, norm_mode="window_demean")
        if norm_mode != "global":
            raise ValueError(f"Unsupported norm_mode='{norm_mode}'. Expected 'global' or 'window_demean'.")

        mean = X.mean(axis=(0, 2, 3), keepdims=True).astype(np.float32)
        std = X.std(axis=(0, 2, 3), keepdims=True).astype(np.float32)
        std = np.where(std < 1e-6, 1.0, std)
        return cls(mean=mean, std=std, norm_mode="global")

    def transform(self, X: np.ndarray) -> np.ndarray:
        if self.norm_mode == "window_demean":
            x_dem = X - X.mean(axis=2, keepdims=True)
            return (x_dem / self.std).astype(np.float32)
        return ((X - self.mean) / self.std).astype(np.float32)

    def to_dict(self) -> dict[str, list | str]:
        return {
            "mean": self.mean.tolist(),
            "std": self.std.tolist(),
            "norm_mode": self.norm_mode,
        }

    @classmethod
    def from_dict(cls, d: dict) -> ChannelNormalizer:
        return cls(
            mean=np.array(d["mean"], dtype=np.float32),
            std=np.array(d["std"], dtype=np.float32),
            norm_mode=str(d.get("norm_mode", "global")),
        )


class LabeledCSIDataset(Dataset):
    """PyTorch Dataset for supervised training / evaluation."""

    def __init__(self, X: np.ndarray, y: np.ndarray) -> None:
        self.X = torch.from_numpy(X.astype(np.float32))
        self.y = torch.from_numpy(y.astype(np.int64))

    def __len__(self) -> int:
        return int(self.X.shape[0])

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, torch.Tensor]:
        return self.X[idx], self.y[idx]


class UnlabeledCSIDataset(Dataset):
    """PyTorch Dataset for Self-Supervised Learning (returns raw CSI window)."""

    def __init__(self, X: np.ndarray) -> None:
        self.X = torch.from_numpy(X.astype(np.float32))

    def __len__(self) -> int:
        return int(self.X.shape[0])

    def __getitem__(self, idx: int) -> torch.Tensor:
        return self.X[idx]


def stratified_group_kfold_splits(
    y: np.ndarray,
    session_ids: np.ndarray,
    n_splits: int = 5,
    seed: int = 42,
) -> list[tuple[np.ndarray, np.ndarray]]:
    """
    Deterministic Stratified Group K-Fold cross-validation splitter.

    Guarantees:
      1. **Zero session leakage**: All sliding windows belonging to a given CSV recording
         (`session_id`) are kept strictly together in either train or validation for every fold.
      2. **Class stratification**: Recording sessions are balanced across folds by class.
      3. **Reproducibility**: Fixed `seed` yields identical folds across workflows and runs.
    """
    if n_splits < 2:
        raise ValueError(f"n_splits must be >= 2 for k-fold cross-validation, got {n_splits}.")

    unique_sessions = np.unique(session_ids)
    n_sessions = len(unique_sessions)
    if n_sessions < n_splits:
        raise ValueError(
            f"Cannot create {n_splits} session-grouped folds from only {n_sessions} "
            f"recording sessions. Lower --cv-folds to <= {n_sessions}."
        )

    num_classes = int(y.max()) + 1
    rng = np.random.default_rng(seed)

    session_class_counts: dict[int, np.ndarray] = {}
    session_majority_class: dict[int, int] = {}
    for sid in unique_sessions:
        s_mask = session_ids == sid
        counts = np.bincount(y[s_mask], minlength=num_classes)
        session_class_counts[int(sid)] = counts
        session_majority_class[int(sid)] = int(np.argmax(counts))

    class_to_sessions: dict[int, list[int]] = {c: [] for c in range(num_classes)}
    for sid in unique_sessions:
        class_to_sessions[session_majority_class[int(sid)]].append(int(sid))

    for c in class_to_sessions:
        sids = class_to_sessions[c]
        rng.shuffle(sids)
        sids.sort(key=lambda s: int(session_class_counts[s].sum()), reverse=True)

    class_order = sorted(
        range(num_classes),
        key=lambda c: (
            len(class_to_sessions[c]),
            sum(int(session_class_counts[s].sum()) for s in class_to_sessions[c]),
        ),
    )

    fold_sessions: list[list[int]] = [[] for _ in range(n_splits)]
    fold_class_counts = np.zeros((n_splits, num_classes), dtype=np.int64)
    fold_session_class_counts = np.zeros((n_splits, num_classes), dtype=np.int64)
    fold_totals = np.zeros(n_splits, dtype=np.int64)

    for c in class_order:
        for sid in class_to_sessions[c]:
            fold_perm = rng.permutation(n_splits)
            best_fold = min(
                fold_perm.tolist(),
                key=lambda f: (
                    int(fold_session_class_counts[f, c]),
                    int(fold_class_counts[f, c]),
                    int(fold_totals[f]),
                    len(fold_sessions[f]),
                ),
            )
            fold_sessions[best_fold].append(sid)
            s_counts = session_class_counts[sid]
            fold_class_counts[best_fold] += s_counts
            fold_session_class_counts[best_fold, c] += 1
            fold_totals[best_fold] += int(s_counts.sum())

    splits: list[tuple[np.ndarray, np.ndarray]] = []
    for f in range(n_splits):
        val_sids = set(fold_sessions[f])
        val_mask = np.isin(session_ids, list(val_sids))
        train_idx = np.nonzero(~val_mask)[0].astype(np.int64)
        val_idx = np.nonzero(val_mask)[0].astype(np.int64)

        if len(val_idx) == 0 or len(train_idx) == 0:
            raise ValueError(
                f"Fold {f + 1}/{n_splits} ended up empty (train={len(train_idx)}, val={len(val_idx)}). "
                f"Add more recording sessions or reduce --cv-folds."
            )

        assert set(session_ids[train_idx].tolist()).isdisjoint(set(session_ids[val_idx].tolist()))
        rng.shuffle(train_idx)
        splits.append((train_idx, val_idx))

    return splits


def stratified_group_train_val_split(
    y: np.ndarray,
    session_ids: np.ndarray,
    val_ratio: float = 0.2,
    seed: int = 42,
) -> tuple[np.ndarray, np.ndarray]:
    """Single session-grouped stratified train/val split (never mixes windows from one session)."""
    n_sessions = len(np.unique(session_ids))
    k = min(n_sessions, max(2, int(round(1.0 / max(val_ratio, 1e-6)))))
    splits = stratified_group_kfold_splits(y, session_ids, n_splits=k, seed=seed)
    return splits[0]


def sample_k_shot_recordings(
    y: np.ndarray,
    session_ids: np.ndarray,
    k: int,
    seed: int = 42,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Recording-level few-shot sampler (Memo Sec. 4.4 & 5.4):
      - A 'shot' is a complete labeled recording (take), never an isolated window.
      - Draws `k` takes per class for training and places all remaining takes of that class
        into the held-out evaluation split (`zero` session overlap guaranteed).
    """
    if k < 1:
        raise ValueError(f"k shots must be >= 1, got {k}.")

    rng = np.random.default_rng(seed)
    num_classes = int(y.max()) + 1
    unique_sessions = np.unique(session_ids)

    class_to_sids: dict[int, list[int]] = {c: [] for c in range(num_classes)}
    for sid in unique_sessions:
        s_mask = session_ids == sid
        maj_cls = int(np.argmax(np.bincount(y[s_mask], minlength=num_classes)))
        class_to_sids[maj_cls].append(int(sid))

    train_sids: set[int] = set()
    test_sids: set[int] = set()
    for c in range(num_classes):
        sids = class_to_sids[c]
        if len(sids) <= k:
            raise ValueError(
                f"Class index {c} has only {len(sids)} recording(s), cannot sample k={k} train takes "
                f"and >=1 held-out test take. Lower --shots to <= {max(len(sids) - 1, 0)} or add takes."
            )
        perm = rng.permutation(sids).tolist()
        train_sids.update(perm[:k])
        test_sids.update(perm[k:])

    assert train_sids.isdisjoint(test_sids)
    tr_idx = np.nonzero(np.isin(session_ids, list(train_sids)))[0].astype(np.int64)
    te_idx = np.nonzero(np.isin(session_ids, list(test_sids)))[0].astype(np.int64)
    rng.shuffle(tr_idx)
    return tr_idx, te_idx


def sample_n_shot_windows(
    y: np.ndarray,
    pool_indices: np.ndarray,
    n_shots: int,
    seed: int = 42,
) -> np.ndarray:
    """
    Algorithm 1 line 29 (`SampleNPerClass(D2_train, n)`):
    Subsamples up to `n_shots` windows per class strictly from `pool_indices` (`D2_train`),
    while evaluation remains on a strictly disjoint set of takes/blocks (`D2_test`).
    """
    if n_shots <= 0:
        return pool_indices.copy()

    rng = np.random.default_rng(seed)
    chosen: list[int] = []
    for c in sorted(set(y[pool_indices].tolist())):
        c_pool = pool_indices[y[pool_indices] == c]
        if len(c_pool) <= n_shots:
            chosen.extend(c_pool.tolist())
        else:
            picked = rng.choice(c_pool, size=n_shots, replace=False)
            chosen.extend(picked.tolist())
    out = np.array(chosen, dtype=np.int64)
    rng.shuffle(out)
    return out

