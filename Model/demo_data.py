"""
Synthetic 1TX-2RX ESP32-CSI-Tool CSV Generator for immediate end-to-end testing.

Produces authentic 26-column ESP32-CSI-Tool CSV files (including invalid first 4 bytes,
null guard/DC subcarriers, random per-packet CFO/SFO phase offsets, packet jitter,
and occasional ESP-IDF boot/status lines) for two spatially separated receivers:
  - `data/labeled/rx1/<activity>/session_*.csv` & `data/labeled/rx2/<activity>/session_*.csv`
  - `data/raw/rx1/raw_*.csv`                    & `data/raw/rx2/raw_*.csv`
"""

from __future__ import annotations

from pathlib import Path
import numpy as np

CSV_HEADER = (
    "type,role,mac,rssi,rate,sig_mode,mcs,bandwidth,smoothing,not_sounding,"
    "aggregation,stbc,fec_coding,sgi,noise_floor,ampdu_cnt,channel,"
    "secondary_channel,local_timestamp,ant,sig_len,rx_state,real_time_set,"
    "real_timestamp,len,CSI_DATA"
)

TX_MAC = "24:6F:28:AA:BB:01"
ACTIVITIES = ("empty", "sit", "wave", "walk")


def _simulate_dual_rx_activity(
    activity: str,
    duration_sec: float,
    packet_rate_hz: float,
    rng: np.random.Generator,
    base_epoch: float,
) -> tuple[tuple[np.ndarray, np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """
    Simulate complex 64-subcarrier CSI streams for RX1 and RX2 observing 1 TX.
    Returns `(t1, rssi1, csi_bytes1), (t2, rssi2, csi_bytes2)`.
    """
    sub_idx = np.arange(64, dtype=np.float64)[None, :]  # (1, 64)
    active_mask = np.zeros(64, dtype=bool)
    for idx in range(6, 59):
        if idx != 32:
            active_mask[idx] = True

    # Shared room environment parameters for this capture session
    room_phase_rx1 = rng.uniform(-0.4, 0.4)
    room_phase_rx2 = rng.uniform(-0.4, 0.4)
    motion_freq = {
        "empty": 0.0,
        "sit": rng.uniform(0.25, 0.45),     # Breathing / micro-posture
        "wave": rng.uniform(2.0, 3.2),      # Hand/arm oscillation
        "walk": rng.uniform(4.8, 7.5),      # Walking Doppler
    }[activity]

    outputs: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    for rx_id, base_delay in enumerate((0.0, 0.35)):
        n_pkts = int(duration_sec * packet_rate_hz)
        # Slightly jittered independent packet arrivals per ESP32 receiver
        dt = rng.exponential(scale=1.0 / packet_rate_hz, size=n_pkts)
        t = np.cumsum(dt)
        t = t * (duration_sec / max(t[-1], 1e-6))  # (N,)
        t_col = t[:, None]                         # (N, 1)

        # Static line-of-sight + wall reflection baseline per receiver
        freq_ripple = 0.22 * np.cos(0.18 * sub_idx + (0.9 if rx_id == 0 else -0.7))
        base_amp = (22.0 if rx_id == 0 else 19.5) * (1.0 + freq_ripple)
        true_phase = (room_phase_rx1 if rx_id == 0 else room_phase_rx2) + 0.25 * np.sin(
            0.12 * sub_idx + rx_id
        )

        if activity == "empty":
            amp = base_amp + rng.normal(0.0, 0.55, size=(n_pkts, 64))
            dyn_phase = np.broadcast_to(true_phase, (n_pkts, 64)).copy()
        elif activity == "sit":
            # Static body attenuation + subtle low-freq breathing strongest on RX1
            rx_weight = 1.35 if rx_id == 0 else 0.65
            attenuation = 1.0 - 0.18 * np.exp(-((sub_idx - (24 + 8 * rx_id)) / 11.0) ** 2)
            breath = rx_weight * 1.6 * np.sin(2 * np.pi * motion_freq * t_col + base_delay)
            amp = base_amp * attenuation + breath + rng.normal(0.0, 0.65, size=(n_pkts, 64))
            dyn_phase = (
                true_phase
                + 0.35 * np.exp(-((sub_idx - 30) / 14.0) ** 2)
                + 0.18 * rx_weight * np.sin(2 * np.pi * motion_freq * t_col)
            )
        elif activity == "wave":
            # Periodic Fresnel zone ripple strongest on RX2 with frequency selectivity
            rx_weight = 0.60 if rx_id == 0 else 1.55
            wave_mod = rx_weight * 4.2 * np.sin(
                2 * np.pi * motion_freq * t_col + 0.11 * sub_idx + base_delay
            )
            amp = base_amp + wave_mod + rng.normal(0.0, 0.85, size=(n_pkts, 64))
            dyn_phase = true_phase + 0.55 * rx_weight * np.cos(
                2 * np.pi * motion_freq * t_col + 0.08 * sub_idx
            )
        elif activity == "walk":
            # Strong time-varying multipath fading + sweeping subcarrier notch on both RXs
            sweep_center = 32.0 + 18.0 * np.sin(1.4 * t_col + rx_id * 1.1)
            notch = 1.0 - 0.52 * np.exp(-((sub_idx - sweep_center) / 7.5) ** 2)
            doppler = 5.5 * np.sin(2 * np.pi * motion_freq * t_col - 0.16 * sub_idx + base_delay)
            amp = base_amp * notch + doppler + rng.normal(0.0, 1.2, size=(n_pkts, 64))
            dyn_phase = (
                true_phase
                + 0.95 * np.sin(2 * np.pi * (motion_freq * 0.5) * t_col + 0.19 * sub_idx)
            )
        else:
            raise ValueError(f"Unsupported demo activity: {activity}")

        amp = np.clip(amp, 1.0, 62.0)

        # Inject realistic hardware CFO (random per-packet offset) + SFO (linear slope)
        cfo = rng.uniform(-np.pi, np.pi, size=(n_pkts, 1))
        sfo = rng.normal(0.0, 0.08, size=(n_pkts, 1)) * (sub_idx - 32.0)
        corrupted_phase = dyn_phase + cfo + sfo + rng.normal(0.0, 0.05, size=(n_pkts, 64))

        imag = np.round(amp * np.sin(corrupted_phase))
        real = np.round(amp * np.cos(corrupted_phase))

        # Zero out null/guard subcarriers (simulated in centered order -26..+26)
        imag[:, ~active_mask] = 0
        real[:, ~active_mask] = 0

        # Reorder centered [-32..31] -> Espressif 20 MHz storage order [0..31, -32..-1]
        imag = np.fft.ifftshift(imag, axes=1)
        real = np.fft.ifftshift(real, axes=1)

        # Inject hardware garbage into the stored DC pair (dropped by the parser)
        imag[:, 0] = rng.integers(-120, 120, size=n_pkts)
        real[:, 0] = rng.integers(-120, 120, size=n_pkts)

        csi_bytes = np.empty((n_pkts, 128), dtype=np.int16)
        csi_bytes[:, 0::2] = np.clip(imag, -127, 127).astype(np.int16)
        csi_bytes[:, 1::2] = np.clip(real, -127, 127).astype(np.int16)

        rssi = np.round(-48.0 - 3.0 * rx_id + 2.0 * np.mean(amp[:, active_mask], axis=1) / 22.0)
        outputs.append((base_epoch + t, rssi.astype(np.int32), csi_bytes))

    return outputs[0], outputs[1]


def _write_esp32_csv(
    path: Path,
    epoch_ts: np.ndarray,
    rssi: np.ndarray,
    csi_bytes: np.ndarray,
    rng: np.random.Generator,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    t0 = float(epoch_ts[0])

    lines: list[str] = [
        "I (312) wifi:wifi firmware version: demo-esp32-csi-tool",
        CSV_HEADER,
    ]
    for i in range(len(epoch_ts)):
        local_us = int((float(epoch_ts[i]) - t0) * 1_000_000) + 25_000
        csi_str = "[" + " ".join(str(int(v)) for v in csi_bytes[i]) + " ]"
        row = (
            f"CSI_DATA,STA,{TX_MAC},{int(rssi[i])},11,1,7,0,1,1,0,0,0,0,-92,0,6,0,"
            f"{local_us},0,84,0,1,{epoch_ts[i]:.6f},128,{csi_str}"
        )
        lines.append(row)

        # Inject a rare corrupted rx_state=1 line to verify parser filtering
        if i == 10 and rng.random() < 0.5:
            bad = (
                f"CSI_DATA,STA,{TX_MAC},-88,11,1,7,0,1,1,0,0,0,0,-92,0,6,0,"
                f"{local_us + 100},0,84,1,1,{epoch_ts[i] + 0.0001:.6f},128,{csi_str}"
            )
            lines.append(bad)

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_demo_dataset(
    base_dir: str | Path = "data",
    sessions_per_class: int = 5,
    raw_sessions: int = 8,
    duration_sec: float = 6.0,
    packet_rate_hz: float = 55.0,
    seed: int = 2026,
) -> dict[str, Path]:
    """
    Create synthetic 1TX-2RX ESP32-CSI-Tool CSV directories:
      - `<base_dir>/labeled/rx1/<class>/session_XX.csv`
      - `<base_dir>/labeled/rx2/<class>/session_XX.csv`
      - `<base_dir>/raw/rx1/raw_session_XX.csv`
      - `<base_dir>/raw/rx2/raw_session_XX.csv`
    """
    root = Path(base_dir)
    rng = np.random.default_rng(seed)
    epoch_cursor = 1_765_000_000.0

    labeled_rx1 = root / "labeled" / "rx1"
    labeled_rx2 = root / "labeled" / "rx2"
    raw_rx1 = root / "raw" / "rx1"
    raw_rx2 = root / "raw" / "rx2"

    for cls_name in ACTIVITIES:
        for s_idx in range(1, sessions_per_class + 1):
            (t1, r1, b1), (t2, r2, b2) = _simulate_dual_rx_activity(
                cls_name, duration_sec, packet_rate_hz, rng, epoch_cursor
            )
            epoch_cursor += duration_sec + 5.0
            fname = f"session_{s_idx:02d}.csv"
            _write_esp32_csv(labeled_rx1 / cls_name / fname, t1, r1, b1, rng)
            _write_esp32_csv(labeled_rx2 / cls_name / fname, t2, r2, b2, rng)

    for r_idx in range(1, raw_sessions + 1):
        cls_name = str(rng.choice(ACTIVITIES))
        (t1, r1, b1), (t2, r2, b2) = _simulate_dual_rx_activity(
            cls_name, duration_sec + 2.0, packet_rate_hz, rng, epoch_cursor
        )
        epoch_cursor += duration_sec + 7.0
        fname = f"raw_session_{r_idx:02d}.csv"
        _write_esp32_csv(raw_rx1 / fname, t1, r1, b1, rng)
        _write_esp32_csv(raw_rx2 / fname, t2, r2, b2, rng)

    print(
        f"[DemoData] Generated 1TX-2RX ESP32-CSI-Tool CSVs under '{root}':\n"
        f"  - Labeled RX1/RX2: {len(ACTIVITIES)} classes x {sessions_per_class} sessions\n"
        f"  - Raw Unlabeled RX1/RX2: {raw_sessions} sessions"
    )
    return {
        "labeled_rx1": labeled_rx1,
        "labeled_rx2": labeled_rx2,
        "raw_rx1": raw_rx1,
        "raw_rx2": raw_rx2,
    }
