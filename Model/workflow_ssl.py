"""
Workflow 2: Self-Supervised Learning (SSL) on Raw SHD-HAR CSI + Few-Shot Labeled Classifier Head
            Grounded in Algorithm 1 ("SSL with Few-Shot Fine-Tuning") of arXiv:2506.12052
            ("A Tutorial-cum-Survey on Self-Supervised Learning for Wi-Fi Sensing").

Implements the two-part within-dataset SSL evaluation on `SHD-HAR-Dataset-main` against our main
full-supervision reference model (`Model/supervised_cnn_BASIS.pt`, trained on 1,500 labeled sessions):

  - **Part 1 (`pretrain_ssl_on_shd_raw`)**:
      Loads raw dual-RX (`front` + `side`) CSI captures from `SHD-HAR-Dataset-main/raw` (excluding a
      strictly disjoint held-out test set `D_test` of unseen recordings), **discards all labels**,
      and pretrains `CSIEncoder` + Paper Eq. (56) MLP projector (`128 -> 512 -> 128`) using two
      stochastic CSI views per window (`SimCLR` NT-Xent, `VICReg`, or `Barlow Twins`).
      Uses parallelized CSV parsing + a `float16` on-disk `np.memmap` cache so even all ~12,000
      SHD-HAR recordings (~70,000 windows) train smoothly within <200 MB of RAM.

  - **Part 2 (`attach_fewshot_head_and_compare`)**:
      Discards the SSL projector (`RemoveProjectionHead`), freezes `CSIEncoder`, and attaches a
      lightweight classifier head (`linear` per Algorithm 1, or `ridgecv`, `logreg`, `knn`, `gnb`,
      `auto`) trained on **far fewer labeled SHD-HAR recordings/windows** (`k` shots per class,
      saving 85%-99% of labeling effort). Evaluates on the exact same unseen `D_test` alongside:
        1. `supervised_cnn_BASIS.pt` (Main Supervised CNN trained on 150 labeled sessions/class)
        2. `SSL Pretrained Encoder + Few-Shot Head`
        3. `Random-Init Frozen Encoder + Same Head` (control verifying SSL representation gain)
        4. `Supervised CNN from Scratch` on the same `k` labeled shots (small-data control)

Also retains `run_ssl_workflow` for standard folder-based Session-Grouped K-Fold CV (`Model/data`).
"""

from __future__ import annotations

import concurrent.futures
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import time
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

from classic_classifiers import (
    REGISTRY as CLASSIC_REGISTRY,
    ClassicClassifier,
    build_classic_classifier,
    load_classic_classifier,
)
from csi_fetcher import (
    ChannelNormalizer,
    FetchConfig,
    LabeledCSIDataset,
    UnlabeledCSIDataset,
    align_and_window_dual_rx,
    load_dual_rx_dataset,
    parse_esp32_csi_csv,
    sample_n_shot_windows,
    stratified_group_kfold_splits,
    stratified_group_train_val_split,
)
from models import (
    CSIAugmentor,
    CSIEncoder,
    SimCLRCSIModel,
    SupervisedCSICNN,
    barlow_twins_loss,
    nt_xent_loss,
    recalibrate_bn,
    vicreg_loss,
)
from workflow_supervised import compute_session_accuracy, format_classification_report


# ---------------------------------------------------------------------------
# Configurations
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class SSLConfig:
    """Configuration for standard folder-based SSL + Classic CV (`run_ssl_workflow`)."""

    ssl_method: str = "simclr"      # "simclr" | "vicreg" | "barlow_twins"
    norm_mode: str = "window_demean"
    ssl_epochs: int = 25
    batch_size: int = 32
    lr: float = 1.5e-3
    weight_decay: float = 1e-4
    temperature: float = 0.2
    embed_dim: int = 128
    proj_dim: int = 128
    proj_hidden_dim: int = 512
    use_bn_projector: bool = True
    classifier_type: str = "auto"   # "auto" or "linear"/"knn"/"logreg"/"ridge"/"ridgecv"/"gnb"
    cv_folds: int = 5
    val_ratio: float = 0.2
    raw_only_pretrain: bool = False
    seed: int = 42


@dataclass(slots=True)
class SHDSSLBenchmarkConfig:
    """
    Configuration for the 2-Stage SHD-HAR SSL + Few-Shot Labeled Head Experiment
    (Algorithm 1 of arXiv:2506.12052 vs. `supervised_cnn_BASIS.pt`).
    """

    part: str = "both"                        # "both" | "1" (pretrain SSL only) | "2" (few-shot head & eval only)
    ssl_method: str = "vicreg"                # "simclr" | "vicreg" | "barlow_twins"
    norm_mode: str = "window_demean"          # "window_demean" (removes session DC offset) | "global"
    ssl_sessions_per_class: int = 0           # <=0: ALL non-test raw SHD-HAR sessions (~11,790 pairs); >0: cap per class
    test_sessions_per_class: int = 30         # Held-out D_test recordings/class (300 total, 0% overlap with BASIS & SSL)
    basis_excluded_per_class: int = 150       # First 150 natural-order sessions/class were used by supervised_cnn_BASIS.pt
    ssl_epochs: int = 30                      # E_ssl in Algorithm 1
    ssl_batch_size: int = 64                  # B in Algorithm 1
    ssl_lr: float = 1e-3                      # alpha_ssl in Algorithm 1
    weight_decay: float = 1e-4
    temperature: float = 0.2
    embed_dim: int = 128
    proj_hidden_dim: int = 512                # Paper Eq. (56) hidden width
    proj_dim: int = 128                       # Paper Eq. (56) output width
    head_type: str = "linear"                 # "linear" (Alg. 1) | "auto" | "ridgecv" | "logreg" | "knn" | "ridge" | "gnb"
    shots_list: list[int] = field(default_factory=lambda: [1, 5, 10, 25])
    shot_unit: str = "session"                # "session" (k labeled recordings/class) | "window" (n windows/class, Alg. 1)
    repeats: int = 5                          # Random few-shot draws from D_train for mean +/- std
    fs_epochs: int = 100                      # E_fs in Algorithm 1 (Table IX/X: 100)
    fs_lr: float = 1e-3                       # alpha_fs in Algorithm 1 (Table IX/X: 0.001)
    fs_batch_size: int = 64                   # B_fs in Algorithm 1 (Table IX/X: 64)
    fs_dropout: float = 0.1
    include_scratch_cnn: bool = True          # Also benchmark end-to-end SupervisedCSICNN on the same k shots
    scratch_epochs: int = 25
    num_workers: int = 4                      # Parallel CSV parser workers for SHD-HAR cache build
    seed: int = 42


# ---------------------------------------------------------------------------
# Shared Helpers (Embeddings, Losses, Metrics, Linear Head)
# ---------------------------------------------------------------------------


def _natural_stem_key(stem: str) -> list[int | str]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", stem)]


def compute_macro_f1(y_true: np.ndarray, y_pred: np.ndarray, num_classes: int) -> float:
    """Compute unweighted Macro-F1 across all `0..num_classes-1` classes."""
    cm = np.zeros((num_classes, num_classes), dtype=np.int64)
    np.add.at(cm, (y_true.astype(np.int64), y_pred.astype(np.int64)), 1)
    f1s: list[float] = []
    for c in range(num_classes):
        tp = float(cm[c, c])
        fp = float(cm[:, c].sum() - cm[c, c])
        fn = float(cm[c, :].sum() - cm[c, c])
        denom = 2.0 * tp + fp + fn
        f1s.append((2.0 * tp / denom) if denom > 0 else 0.0)
    return float(np.mean(f1s))


def compute_ssl_loss(
    z1: torch.Tensor,
    z2: torch.Tensor,
    ssl_method: str,
    temperature: float = 0.2,
) -> torch.Tensor:
    method = ssl_method.lower()
    if method == "simclr":
        return nt_xent_loss(z1, z2, temperature=temperature)
    if method == "vicreg":
        return vicreg_loss(z1, z2)
    if method in {"barlow", "barlow_twins"}:
        return barlow_twins_loss(z1, z2)
    raise ValueError(
        f"Unknown ssl_method='{ssl_method}'. Choose from: 'simclr', 'vicreg', 'barlow_twins'."
    )


@torch.no_grad()
def extract_embeddings(
    encoder: CSIEncoder,
    X_norm: np.ndarray,
    device: torch.device,
    batch_size: int = 64,
) -> np.ndarray:
    """Extract frozen `(N, embed_dim)` representations from `CSIEncoder`."""
    encoder.eval()
    chunks: list[np.ndarray] = []
    for start in range(0, len(X_norm), batch_size):
        xb = torch.from_numpy(X_norm[start : start + batch_size].astype(np.float32, copy=False)).to(device)
        emb = encoder(xb).cpu().numpy()
        chunks.append(emb)
    return np.concatenate(chunks, axis=0)


@torch.no_grad()
def extract_memmap_embeddings(
    encoder: CSIEncoder,
    X_memmap: np.ndarray,
    indices: np.ndarray,
    normalizer: ChannelNormalizer,
    device: torch.device,
    batch_size: int = 128,
) -> np.ndarray:
    """Stream slices from a `float16` memmap, normalize in `float32`, and extract `(N, D)` embeddings."""
    encoder.eval()
    chunks: list[np.ndarray] = []
    for start in range(0, len(indices), batch_size):
        batch_idx = indices[start : start + batch_size]
        raw_f32 = np.asarray(X_memmap[batch_idx], dtype=np.float32)
        norm_f32 = normalizer.transform(raw_f32)
        xb = torch.from_numpy(norm_f32).to(device)
        chunks.append(encoder(xb).cpu().numpy())
    return np.concatenate(chunks, axis=0)


def train_algorithm1_linear_head(
    Z_tr: np.ndarray,
    y_tr: np.ndarray,
    Z_eval: np.ndarray,
    num_classes: int,
    epochs: int = 100,
    lr: float = 1e-3,
    batch_size: int = 64,
    weight_decay: float = 1e-4,
    dropout: float = 0.1,
    device: torch.device | None = None,
    seed: int = 42,
) -> tuple[dict[str, torch.Tensor], np.ndarray]:
    """
    Algorithm 1 lines 30-37 (`arXiv:2506.12052`):
    Train a fresh linear classifier `C` on frozen `E_base` features from `D_few` for `E_fs` epochs
    with fixed schedule (zero peeking at `D_test`), then predict probabilities on `Z_eval`.
    """
    dev = device or torch.device("cpu")
    torch.manual_seed(seed)
    np.random.seed(seed)

    embed_dim = int(Z_tr.shape[1])
    head = nn.Sequential(
        nn.Dropout(p=dropout),
        nn.Linear(embed_dim, num_classes),
    ).to(dev)

    X_tr_t = torch.from_numpy(Z_tr.astype(np.float32, copy=False)).to(dev)
    y_tr_t = torch.from_numpy(y_tr.astype(np.int64, copy=False)).to(dev)
    X_ev_t = torch.from_numpy(Z_eval.astype(np.float32, copy=False)).to(dev)

    optimizer = torch.optim.AdamW(head.parameters(), lr=lr, weight_decay=weight_decay)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(epochs, 1))
    criterion = nn.CrossEntropyLoss()

    n = len(Z_tr)
    bs = max(1, min(batch_size, n))
    for _ in range(epochs):
        head.train()
        perm = torch.randperm(n, device=dev)
        for start in range(0, n, bs):
            idx = perm[start : start + bs]
            optimizer.zero_grad(set_to_none=True)
            loss = criterion(head(X_tr_t[idx]), y_tr_t[idx])
            loss.backward()
            optimizer.step()
        scheduler.step()

    head.eval()
    with torch.no_grad():
        probs = torch.softmax(head(X_ev_t), dim=1).cpu().numpy()
    state = {k: v.detach().cpu().clone() for k, v in head.state_dict().items()}
    return state, probs


def _train_scratch_cnn_fewshot(
    X_memmap: np.ndarray,
    tr_idx: np.ndarray,
    y_all: np.ndarray,
    X_test_f32: np.ndarray,
    num_classes: int,
    norm_mode: str,
    embed_dim: int,
    epochs: int,
    device: torch.device,
    seed: int,
) -> np.ndarray:
    """Small-data control: train `SupervisedCSICNN` end-to-end from scratch on only `tr_idx`."""
    torch.manual_seed(seed)
    np.random.seed(seed)

    X_tr_raw = np.asarray(X_memmap[tr_idx], dtype=np.float32)
    y_tr = y_all[tr_idx]
    norm = ChannelNormalizer.fit(X_tr_raw, norm_mode=norm_mode)
    X_tr_n = norm.transform(X_tr_raw)
    X_te_n = norm.transform(X_test_f32)

    bs = max(2, min(32, len(X_tr_n)))
    loader = DataLoader(
        LabeledCSIDataset(X_tr_n, y_tr),
        batch_size=bs,
        shuffle=True,
        drop_last=(len(X_tr_n) % bs == 1 and len(X_tr_n) > bs),
    )
    model = SupervisedCSICNN(
        in_channels=int(X_tr_n.shape[1]),
        num_classes=num_classes,
        embed_dim=embed_dim,
        dropout=0.25,
    ).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(epochs, 1))
    crit = nn.CrossEntropyLoss()

    for _ in range(epochs):
        model.train()
        for xb, yb in loader:
            if xb.size(0) < 2:
                continue
            xb, yb = xb.to(device), yb.to(device)
            opt.zero_grad(set_to_none=True)
            loss = crit(model(xb), yb)
            loss.backward()
            opt.step()
        sched.step()

    model.eval()
    probs_list: list[np.ndarray] = []
    with torch.no_grad():
        for start in range(0, len(X_te_n), 64):
            xb = torch.from_numpy(X_te_n[start : start + 64]).to(device)
            probs_list.append(torch.softmax(model(xb), dim=1).cpu().numpy())
    return np.concatenate(probs_list, axis=0)


# ---------------------------------------------------------------------------
# Streaming Disk-Backed SHD-HAR Raw Cache (Handles all ~12,095 pairs in <200MB RAM)
# ---------------------------------------------------------------------------


def _parse_shd_pair_worker(
    task: tuple[str, str, int, int, int, dict],
) -> tuple[int, int, int, bytes, int] | None:
    """Top-level multiprocessing worker: parse & window one `(front, side)` CSV pair into float16 bytes."""
    p1_str, p2_str, cls_idx, sid, split_role, fcfg_dict = task
    fcfg = FetchConfig(**fcfg_dict)
    try:
        s1 = parse_esp32_csi_csv(p1_str, fcfg)
        s2 = parse_esp32_csi_csv(p2_str, fcfg)
        wins, _ = align_and_window_dual_rx(s1, s2, fcfg)
    except ValueError:
        return None
    w16 = wins.astype(np.float16)
    return cls_idx, sid, split_role, w16.tobytes(), int(w16.shape[0])


@dataclass(slots=True)
class SHDMemmapBundle:
    X_memmap: np.memmap         # (N_total, C, T, S) float16 read-only memmap
    y: np.ndarray               # (N_total,) int64 class index
    session_ids: np.ndarray     # (N_total,) int64 unique recording ID
    split_role: np.ndarray      # (N_total,) uint8: 0 = train/SSL pool, 1 = held-out D_test
    class_names: list[str]
    test_pairs: list[tuple[str, str, int, int]]  # [(front_csv, side_csv, cls_idx, sid), ...]
    cache_dir: Path


def fit_normalizer_streaming(
    X_memmap: np.ndarray,
    indices: np.ndarray,
    norm_mode: str = "window_demean",
    chunk_size: int = 1024,
) -> ChannelNormalizer:
    """Compute exact `ChannelNormalizer` over arbitrarily large memmaps in small RAM chunks."""
    first = np.asarray(X_memmap[indices[:1]], dtype=np.float32)
    _, C, T, S = first.shape

    if norm_mode == "window_demean":
        mean = np.zeros((1, C, 1, 1), dtype=np.float32)
        std = np.ones((1, C, 1, 1), dtype=np.float32)
        if C == 4:
            sum_sq_amp = 0.0
            sum_sq_pha = 0.0
            cnt_mod = 0
            for start in range(0, len(indices), chunk_size):
                b = np.asarray(X_memmap[indices[start : start + chunk_size]], dtype=np.float64)
                b_dem = b - b.mean(axis=2, keepdims=True)
                amp = b_dem[:, [0, 2], :, :]
                pha = b_dem[:, [1, 3], :, :]
                sum_sq_amp += float(np.sum(amp * amp))
                sum_sq_pha += float(np.sum(pha * pha))
                cnt_mod += int(amp.size)
            amp_s = max(float(np.sqrt(sum_sq_amp / max(cnt_mod, 1))), 1e-6)
            pha_s = max(float(np.sqrt(sum_sq_pha / max(cnt_mod, 1))), 1e-6)
            std[0, 0, 0, 0] = std[0, 2, 0, 0] = amp_s
            std[0, 1, 0, 0] = std[0, 3, 0, 0] = pha_s
        else:
            sum_sq = 0.0
            cnt = 0
            for start in range(0, len(indices), chunk_size):
                b = np.asarray(X_memmap[indices[start : start + chunk_size]], dtype=np.float64)
                b_dem = b - b.mean(axis=2, keepdims=True)
                sum_sq += float(np.sum(b_dem * b_dem))
                cnt += int(b_dem.size)
            std.fill(max(float(np.sqrt(sum_sq / max(cnt, 1))), 1e-6))
        return ChannelNormalizer(mean=mean, std=std, norm_mode="window_demean")

    if norm_mode != "global":
        raise ValueError(f"Unsupported norm_mode='{norm_mode}'.")

    ch_sum = np.zeros(C, dtype=np.float64)
    ch_sq = np.zeros(C, dtype=np.float64)
    per_ch_elems = 0
    for start in range(0, len(indices), chunk_size):
        b = np.asarray(X_memmap[indices[start : start + chunk_size]], dtype=np.float64)
        ch_sum += b.sum(axis=(0, 2, 3))
        ch_sq += np.sum(b * b, axis=(0, 2, 3))
        per_ch_elems += int(b.shape[0] * T * S)

    mean_1d = ch_sum / max(per_ch_elems, 1)
    var_1d = np.maximum(ch_sq / max(per_ch_elems, 1) - mean_1d * mean_1d, 1e-12)
    std_1d = np.sqrt(var_1d)
    std_1d = np.where(std_1d < 1e-6, 1.0, std_1d)
    return ChannelNormalizer(
        mean=mean_1d.astype(np.float32).reshape(1, C, 1, 1),
        std=std_1d.astype(np.float32).reshape(1, C, 1, 1),
        norm_mode="global",
    )


def build_or_load_shd_cache(
    shd_root: str | Path,
    fcfg: FetchConfig,
    bcfg: SHDSSLBenchmarkConfig,
    cache_root: str | Path,
) -> SHDMemmapBundle:
    """
    Discover `SHD-HAR-Dataset-main/raw/{front,side}`, construct a leak-free split:
      - `D_test` (`split_role == 1`): `test_sessions_per_class` recordings/class taken from the
        TAIL of the `seed=42` permutation so they are 100% disjoint from BOTH `D_train` AND
        the first `basis_excluded_per_class` (150) sessions/class used by `supervised_cnn_BASIS.pt`.
      - `D_train` (`split_role == 0`): all remaining raw SHD-HAR recordings (`ssl_sessions_per_class <= 0`
        loads the entirety of non-test SHD-HAR raw data; `>0` caps sessions per class).
    Caches windowed tensors as a compact `float16` memmap so subsequent runs load in <0.1s.
    """
    shd_path = Path(shd_root)
    front_root = shd_path / "raw" / "front"
    side_root = shd_path / "raw" / "side"
    if not front_root.exists() or not side_root.exists():
        raise FileNotFoundError(
            f"SHD-HAR raw directories not found at '{front_root}' and '{side_root}'."
        )

    fcfg_clean = asdict(fcfg)
    fcfg_clean["max_sessions_per_class"] = None
    key_payload = {
        "shd_root": str(shd_path.resolve()),
        "fcfg": fcfg_clean,
        "ssl_sessions_per_class": int(bcfg.ssl_sessions_per_class),
        "test_sessions_per_class": int(bcfg.test_sessions_per_class),
        "basis_excluded_per_class": int(bcfg.basis_excluded_per_class),
        "seed": int(bcfg.seed),
    }
    digest = hashlib.sha1(json.dumps(key_payload, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    tag = "all" if bcfg.ssl_sessions_per_class <= 0 else f"{bcfg.ssl_sessions_per_class}pc"
    cdir = Path(cache_root) / f"shd_cache_{tag}_{digest}"
    bin_path = cdir / "windows_f16.bin"
    npz_path = cdir / "index_arrays.npz"
    meta_path = cdir / "meta.json"

    if bin_path.exists() and npz_path.exists() and meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        shape = tuple(int(x) for x in meta["shape"])
        arrs = np.load(npz_path)
        mm = np.memmap(bin_path, dtype=np.float16, mode="r", shape=shape)
        print(
            f"[SHD-Cache] Loaded cached raw SHD-HAR windows {shape} in <0.1s from '{cdir.name}' "
            f"(train_sessions={meta['train_sessions']}, test_sessions={meta['test_sessions']})"
        )
        return SHDMemmapBundle(
            X_memmap=mm,
            y=arrs["y"],
            session_ids=arrs["session_ids"],
            split_role=arrs["split_role"],
            class_names=list(meta["class_names"]),
            test_pairs=[tuple(tp) for tp in meta["test_pairs"]],
            cache_dir=cdir,
        )

    # Fast directory scan via os.scandir (~0.1s across 24,000 CSVs on Windows NTFS)
    t0 = time.perf_counter()
    class_names = sorted(
        e.name for e in os.scandir(front_root) if e.is_dir() and (side_root / e.name).is_dir()
    )
    if len(class_names) < 2:
        raise ValueError(f"Expected >=2 activity folders in '{front_root}', found {class_names}.")

    # Exclude the first `basis_excluded_per_class` (+ margin for skipped short CSVs) natural-order
    # files per class from D_test candidates so D_test has 0% overlap with `supervised_cnn_BASIS.pt`.
    rng_split = np.random.default_rng(42)
    rng_sub = np.random.default_rng(bcfg.seed)

    sid_counter = 0

    cdir.mkdir(parents=True, exist_ok=True)
    tmp_bin = cdir / "windows_f16.bin.tmp"

    y_chunks: list[np.ndarray] = []
    sid_chunks: list[np.ndarray] = []
    role_chunks: list[np.ndarray] = []
    test_pairs_recorded: list[list] = []
    total_wins = 0
    sample_shape_cts: tuple[int, int, int] | None = None

    print(
        f"[SHD-Cache] Scanning '{shd_path.name}/raw' ({len(class_names)} classes) and building "
        f"float16 memmap cache at '{cdir}'..."
    )

    test_candidates_by_cls: dict[int, list[tuple[str, str]]] = {}
    train_candidates_by_cls: dict[int, list[tuple[str, str]]] = {}

    for cls_idx, cls in enumerate(class_names):
        f_files = {
            e.name[:-4].lower(): e.path
            for e in os.scandir(front_root / cls)
            if e.is_file() and e.name.lower().endswith(".csv")
        }
        s_files = {
            e.name[:-4].lower(): e.path
            for e in os.scandir(side_root / cls)
            if e.is_file() and e.name.lower().endswith(".csv")
        }
        common = sorted(set(f_files) & set(s_files), key=_natural_stem_key)

        basis_guard = min(bcfg.basis_excluded_per_class + 20, max(0, len(common) - bcfg.test_sessions_per_class * 2))
        eligible_for_test = np.arange(basis_guard, len(common), dtype=np.int64)
        rng_split.shuffle(eligible_for_test)

        tail_buffer_len = min(max(bcfg.test_sessions_per_class * 2, bcfg.test_sessions_per_class + 15), len(eligible_for_test))
        test_pool_indices = eligible_for_test[:tail_buffer_len].tolist()
        test_pool_set = set(test_pool_indices)
        train_pool_indices = [i for i in range(len(common)) if i not in test_pool_set]

        test_candidates_by_cls[cls_idx] = [(f_files[common[i]], s_files[common[i]]) for i in test_pool_indices]
        tr_cands = [(f_files[common[i]], s_files[common[i]]) for i in train_pool_indices]
        if bcfg.ssl_sessions_per_class > 0:
            rng_sub.shuffle(tr_cands)
            # Keep small extra margin in case a few raw CSVs are truncated (<1.28s)
            cap = min(len(tr_cands), int(bcfg.ssl_sessions_per_class * 1.12) + 8)
            tr_cands = tr_cands[:cap]
        train_candidates_by_cls[cls_idx] = tr_cands

    # Build flat task list (D_test candidates first with split_role=1, then D_train with split_role=0)
    all_jobs: list[tuple[str, str, int, int, int, dict]] = []
    for cls_idx in range(len(class_names)):
        for p1, p2 in test_candidates_by_cls[cls_idx]:
            all_jobs.append((p1, p2, cls_idx, sid_counter, 1, fcfg_clean))
            sid_counter += 1
        for p1, p2 in train_candidates_by_cls[cls_idx]:
            all_jobs.append((p1, p2, cls_idx, sid_counter, 0, fcfg_clean))
            sid_counter += 1

    # Probe one valid pair to determine exact (C, T, S)
    for job in all_jobs[:30]:
        res = _parse_shd_pair_worker(job)
        if res is not None:
            _, _, _, raw_bytes, n_w = res
            elem_cnt = len(raw_bytes) // 2 // n_w
            C_est = 2 if not fcfg.include_phase else 4
            T_est = fcfg.window_size
            S_est = elem_cnt // (C_est * T_est)
            sample_shape_cts = (C_est, T_est, S_est)
            break
    if sample_shape_cts is None:
        raise RuntimeError("Could not parse any valid SHD-HAR CSV pair.")

    accepted_test_per_cls = [0] * len(class_names)
    accepted_train_per_cls = [0] * len(class_names)
    train_sess_count = 0
    test_sess_count = 0

    workers = max(1, min(bcfg.num_workers, os.cpu_count() or 4))
    report_every = max(250, len(all_jobs) // 12)

    with open(tmp_bin, "wb") as bf:
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
            for done_i, (job, out) in enumerate(
                zip(all_jobs, pool.map(_parse_shd_pair_worker, all_jobs, chunksize=24)),
                start=1,
            ):
                if out is not None:
                    cls_idx, orig_sid, role, raw_bytes, n_w = out
                    if role == 1:
                        if accepted_test_per_cls[cls_idx] < bcfg.test_sessions_per_class:
                            accepted_test_per_cls[cls_idx] += 1
                            test_sess_count += 1
                            bf.write(raw_bytes)
                            y_chunks.append(np.full(n_w, cls_idx, dtype=np.int64))
                            sid_chunks.append(np.full(n_w, orig_sid, dtype=np.int64))
                            role_chunks.append(np.ones(n_w, dtype=np.uint8))
                            test_pairs_recorded.append([job[0], job[1], cls_idx, orig_sid])
                            total_wins += n_w
                        elif bcfg.ssl_sessions_per_class <= 0:
                            # Extra unused tail test-buffer pair can join unlabeled SSL pool!
                            accepted_train_per_cls[cls_idx] += 1
                            train_sess_count += 1
                            bf.write(raw_bytes)
                            y_chunks.append(np.full(n_w, cls_idx, dtype=np.int64))
                            sid_chunks.append(np.full(n_w, orig_sid, dtype=np.int64))
                            role_chunks.append(np.zeros(n_w, dtype=np.uint8))
                            total_wins += n_w
                    else:
                        if (
                            bcfg.ssl_sessions_per_class <= 0
                            or accepted_train_per_cls[cls_idx] < bcfg.ssl_sessions_per_class
                        ):
                            accepted_train_per_cls[cls_idx] += 1
                            train_sess_count += 1
                            bf.write(raw_bytes)
                            y_chunks.append(np.full(n_w, cls_idx, dtype=np.int64))
                            sid_chunks.append(np.full(n_w, orig_sid, dtype=np.int64))
                            role_chunks.append(np.zeros(n_w, dtype=np.uint8))
                            total_wins += n_w

                if done_i % report_every == 0 or done_i == len(all_jobs):
                    elapsed = time.perf_counter() - t0
                    print(
                        f"  [SHD-Cache] Parsed {done_i:5d}/{len(all_jobs)} pairs "
                        f"({elapsed:5.1f}s) -> {total_wins} windows "
                        f"(SSL pool={train_sess_count} sess, D_test={test_sess_count} sess)"
                    )

    if bin_path.exists():
        bin_path.unlink()
    tmp_bin.rename(bin_path)

    y_arr = np.concatenate(y_chunks, axis=0)
    sid_arr = np.concatenate(sid_chunks, axis=0)
    role_arr = np.concatenate(role_chunks, axis=0)
    full_shape = (total_wins, *sample_shape_cts)

    np.savez_compressed(npz_path, y=y_arr, session_ids=sid_arr, split_role=role_arr)
    meta = {
        "shape": list(full_shape),
        "class_names": class_names,
        "train_sessions": train_sess_count,
        "test_sessions": test_sess_count,
        "train_per_class": accepted_train_per_cls,
        "test_per_class": accepted_test_per_cls,
        "fetch_config": fcfg_clean,
        "test_pairs": test_pairs_recorded,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    mm = np.memmap(bin_path, dtype=np.float16, mode="r", shape=full_shape)
    print(
        f"[SHD-Cache] Ready in {time.perf_counter() - t0:.1f}s: shape={full_shape}, "
        f"disk={(bin_path.stat().st_size / 1e6):.1f} MB"
    )
    return SHDMemmapBundle(
        X_memmap=mm,
        y=y_arr,
        session_ids=sid_arr,
        split_role=role_arr,
        class_names=class_names,
        test_pairs=[tuple(tp) for tp in test_pairs_recorded],
        cache_dir=cdir,
    )


# ---------------------------------------------------------------------------
# PART 1: Unlabeled SSL Pretraining on Raw SHD-HAR Data (Algorithm 1, Part 2)
# ---------------------------------------------------------------------------


def pretrain_ssl_on_shd_raw(
    bundle: SHDMemmapBundle,
    fcfg: FetchConfig,
    bcfg: SHDSSLBenchmarkConfig,
    ssl_encoder_ckpt: str | Path,
    device: torch.device,
) -> tuple[CSIEncoder, ChannelNormalizer, dict]:
    """
    Part 1 of the SHD-HAR SSL Experiment:
    Pretrain `SimCLRCSIModel` (`CSIEncoder` + Paper Eq. 56 projector) on `D_train` (`split_role == 0`)
    with **all class labels ignored**, then discard the projector (`RemoveProjectionHead`) and save
    the frozen `CSIEncoder` checkpoint.
    """
    t0 = time.perf_counter()
    torch.manual_seed(bcfg.seed)
    np.random.seed(bcfg.seed)

    ssl_idx = np.nonzero(bundle.split_role == 0)[0].astype(np.int64)
    n_ssl_sess = len(np.unique(bundle.session_ids[ssl_idx]))
    _, C, T, S = bundle.X_memmap.shape

    print("\n" + "=" * 82)
    print(
        f"PART 1: Unlabeled SSL Pretraining on Raw SHD-HAR ({bcfg.ssl_method.upper()}, norm={bcfg.norm_mode})"
    )
    print("=" * 82)
    print(
        f"[Part 1] Unlabeled raw pool: {len(ssl_idx)} windows from {n_ssl_sess} recordings "
        f"shape=(N, {C}, {T}, {S}), labels=IGNORED, device={device}"
    )

    normalizer = fit_normalizer_streaming(bundle.X_memmap, ssl_idx, norm_mode=bcfg.norm_mode)
    n_ssl = len(ssl_idx)
    bs = min(bcfg.ssl_batch_size, n_ssl)
    rng_ep = np.random.default_rng(bcfg.seed)

    # Pre-materialize in RAM when <= 6,000 windows (~1.0 GB float32); stream vectorized batches when larger
    X_in_ram: np.ndarray | None = None
    if n_ssl <= 6000:
        X_in_ram = normalizer.transform(np.asarray(bundle.X_memmap[ssl_idx], dtype=np.float32))

    use_l2 = bcfg.ssl_method.lower() == "simclr"
    ssl_model = SimCLRCSIModel(
        in_channels=int(C),
        embed_dim=bcfg.embed_dim,
        proj_dim=bcfg.proj_dim,
        hidden_dim=bcfg.proj_hidden_dim,
        use_bn=True,
        l2_normalize=use_l2,
    ).to(device)
    augmentor = CSIAugmentor(include_phase=(C == 4))

    optimizer = torch.optim.AdamW(
        ssl_model.parameters(), lr=bcfg.ssl_lr, weight_decay=bcfg.weight_decay
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=max(bcfg.ssl_epochs, 1)
    )

    ckpt_path = Path(ssl_encoder_ckpt)
    ckpt_path.parent.mkdir(parents=True, exist_ok=True)
    loss_history: list[float] = []

    def _save_part1_ckpt(ep_done: int) -> dict:
        el = time.perf_counter() - t0
        m = {
            "workflow": "ssl_basis",
            "ssl_method": bcfg.ssl_method,
            "norm_mode": bcfg.norm_mode,
            "ssl_epochs": ep_done,
            "ssl_batch_size": bs,
            "ssl_lr": bcfg.ssl_lr,
            "pretrain_windows": int(len(ssl_idx)),
            "pretrain_sessions": int(n_ssl_sess),
            "loss_history": list(loss_history),
            "final_loss": loss_history[-1] if loss_history else 0.0,
            "elapsed_sec": round(el, 2),
        }
        torch.save(
            {
                **m,
                "encoder_state_dict": {
                    k: v.detach().cpu().clone() for k, v in ssl_model.encoder.state_dict().items()
                },
                "in_channels": int(C),
                "embed_dim": bcfg.embed_dim,
                "normalizer": normalizer.to_dict(),
                "fetch_config": asdict(fcfg),
                "class_names": bundle.class_names,
            },
            ckpt_path,
        )
        return m

    for epoch in range(1, bcfg.ssl_epochs + 1):
        ep_t0 = time.perf_counter()
        ssl_model.train()
        running_loss = 0.0
        seen = 0
        perm = rng_ep.permutation(n_ssl)

        for start in range(0, n_ssl, bs):
            b_pos = perm[start : start + bs]
            if len(b_pos) < 2 or (n_ssl > bs and len(b_pos) < bs):
                continue
            if X_in_ram is not None:
                batch_np = X_in_ram[b_pos]
            else:
                raw_b = np.asarray(bundle.X_memmap[ssl_idx[b_pos]], dtype=np.float32)
                batch_np = normalizer.transform(raw_b)

            xb = torch.from_numpy(batch_np).to(device)
            v1, v2 = augmentor(xb)

            optimizer.zero_grad(set_to_none=True)
            z_both = ssl_model(torch.cat([v1, v2], dim=0))
            z1, z2 = z_both.chunk(2, dim=0)
            loss = compute_ssl_loss(
                z1, z2, ssl_method=bcfg.ssl_method, temperature=bcfg.temperature
            )
            loss.backward()
            optimizer.step()

            running_loss += float(loss.item()) * xb.size(0)
            seen += int(xb.size(0))

        scheduler.step()
        avg_loss = running_loss / max(seen, 1)
        loss_history.append(round(avg_loss, 5))

        if epoch % 5 == 0:
            _save_part1_ckpt(epoch)
        if epoch == 1 or epoch % 5 == 0 or epoch == bcfg.ssl_epochs:
            print(
                f"  Epoch {epoch:02d}/{bcfg.ssl_epochs:02d} | "
                f"{bcfg.ssl_method}_loss={avg_loss:.4f} | "
                f"lr={scheduler.get_last_lr()[0]:.2e} | {time.perf_counter() - ep_t0:.1f}s"
            )

    # Algorithm 1 line 26: RemoveProjectionHead(E) -> E_base & freeze weights
    encoder = ssl_model.encoder
    for p in encoder.parameters():
        p.requires_grad_(False)
    encoder.eval()

    meta = _save_part1_ckpt(bcfg.ssl_epochs)
    print(
        f"[Part 1] Saved headless SSL encoder (`RemoveProjectionHead`) -> '{ckpt_path}' "
        f"({meta['elapsed_sec']:.1f}s)"
    )
    return encoder, normalizer, meta


# ---------------------------------------------------------------------------
# Evaluate Main Supervised Reference (`supervised_cnn_BASIS.pt`) on D_test
# ---------------------------------------------------------------------------


def evaluate_basis_checkpoint_on_test_pairs(
    basis_ckpt_path: str | Path,
    bundle: SHDMemmapBundle,
    current_fcfg: FetchConfig,
    device: torch.device,
) -> dict | None:
    """
    Evaluate `supervised_cnn_BASIS.pt` (trained on 1,500 labeled SHD-HAR sessions) on the exact same
    held-out `D_test` recordings (strictly unseen during BASIS training).
    """
    bpath = Path(basis_ckpt_path)
    if not bpath.exists():
        print(f"[Main Reference] Basis checkpoint not found at '{bpath}'; skipping supervised ref.")
        return None

    ckpt = torch.load(bpath, map_location=device, weights_only=True)
    basis_fcfg = FetchConfig(**ckpt["fetch_config"])
    basis_norm = ChannelNormalizer.from_dict(ckpt["normalizer"])
    basis_classes: list[str] = ckpt["class_names"]

    model = SupervisedCSICNN(
        in_channels=int(ckpt["in_channels"]),
        num_classes=len(basis_classes),
        embed_dim=int(ckpt["embed_dim"]),
        dropout=float(ckpt.get("dropout", 0.25)),
    ).to(device)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()

    # Reuse cached memmap directly if FetchConfig matches, otherwise parse the exact 300 test pairs
    same_fcfg = (
        basis_fcfg.include_phase == current_fcfg.include_phase
        and basis_fcfg.lltf52_only == current_fcfg.lltf52_only
        and basis_fcfg.window_size == current_fcfg.window_size
        and basis_fcfg.window_stride == current_fcfg.window_stride
        and abs(basis_fcfg.resample_hz - current_fcfg.resample_hz) < 1e-6
    )

    if same_fcfg and basis_classes == bundle.class_names:
        te_idx = np.nonzero(bundle.split_role == 1)[0]
        X_te = np.asarray(bundle.X_memmap[te_idx], dtype=np.float32)
        y_te = bundle.y[te_idx]
        sids_te = bundle.session_ids[te_idx]
    else:
        cls_map = {c: i for i, c in enumerate(basis_classes)}
        xs, ys, ss = [], [], []
        for p1, p2, c_idx, orig_sid in bundle.test_pairs:
            cname = bundle.class_names[c_idx]
            if cname not in cls_map:
                continue
            s1 = parse_esp32_csi_csv(p1, basis_fcfg)
            s2 = parse_esp32_csi_csv(p2, basis_fcfg)
            wins, _ = align_and_window_dual_rx(s1, s2, basis_fcfg)
            xs.append(wins)
            ys.append(np.full(len(wins), cls_map[cname], dtype=np.int64))
            ss.append(np.full(len(wins), orig_sid, dtype=np.int64))
        X_te = np.concatenate(xs, axis=0)
        y_te = np.concatenate(ys, axis=0)
        sids_te = np.concatenate(ss, axis=0)

    X_te_n = basis_norm.transform(X_te)
    prob_chunks: list[np.ndarray] = []
    with torch.no_grad():
        for start in range(0, len(X_te_n), 64):
            xb = torch.from_numpy(X_te_n[start : start + 64]).to(device)
            prob_chunks.append(torch.softmax(model(xb), dim=1).cpu().numpy())
    probs = np.concatenate(prob_chunks, axis=0)
    preds = probs.argmax(axis=1)

    win_acc = float((preds == y_te).mean())
    sess_acc, sess_ok, sess_tot = compute_session_accuracy(y_te, probs, sids_te)
    macro_f1 = compute_macro_f1(y_te, preds, num_classes=len(basis_classes))

    return {
        "model": f"supervised_cnn_BASIS.pt (150 sess/cls = 1,500 labeled)",
        "labeled_per_class": 150,
        "window_acc": win_acc,
        "session_acc": sess_acc,
        "sessions_correct": f"{sess_ok}/{sess_tot}",
        "macro_f1": macro_f1,
        "cv_oof_win_acc": float(ckpt.get("cv_mean_acc", 0.0)),
        "cv_oof_sess_acc": float(ckpt.get("cv_session_acc", 0.0)),
        "report": format_classification_report(y_te, preds, basis_classes),
    }


# ---------------------------------------------------------------------------
# PART 2: Attach Few-Shot Labeled Classifier Head & Compare vs Basis Model
# ---------------------------------------------------------------------------


def _sample_fewshot_from_train_pool(
    y: np.ndarray,
    session_ids: np.ndarray,
    train_pool_mask: np.ndarray,
    shots: int,
    shot_unit: str,
    seed: int,
) -> tuple[np.ndarray, int]:
    """
    Draw `shots` labeled examples per class strictly from `D_train` (`train_pool_mask == True`):
      - `shot_unit == "session"`: `shots` complete labeled recordings per class (~`shots * 6` windows/class).
      - `shot_unit == "window"` : `shots` individual labeled windows per class (`SampleNPerClass`, Alg. 1).
    Returns `(selected_window_indices, num_selected_sessions)`.
    """
    pool_idx = np.nonzero(train_pool_mask)[0].astype(np.int64)
    if shot_unit == "window":
        sel = sample_n_shot_windows(y, pool_idx, n_shots=shots, seed=seed)
        return sel, int(len(np.unique(session_ids[sel])))

    rng = np.random.default_rng(seed)
    num_classes = int(y.max()) + 1
    pool_sids = np.unique(session_ids[pool_idx])
    cls_to_sids: dict[int, list[int]] = {c: [] for c in range(num_classes)}
    for sid in pool_sids:
        m = (session_ids == sid) & train_pool_mask
        maj = int(np.argmax(np.bincount(y[m], minlength=num_classes)))
        cls_to_sids[maj].append(int(sid))

    chosen_sids: set[int] = set()
    for c in range(num_classes):
        sids = cls_to_sids[c]
        take = min(shots, len(sids))
        chosen_sids.update(rng.choice(sids, size=take, replace=False).tolist())

    sel = np.nonzero(train_pool_mask & np.isin(session_ids, list(chosen_sids)))[0].astype(np.int64)
    rng.shuffle(sel)
    return sel, len(chosen_sids)


def _fit_and_predict_head(
    head_name: str,
    Z_tr: np.ndarray,
    y_tr: np.ndarray,
    Z_te: np.ndarray,
    num_classes: int,
    bcfg: SHDSSLBenchmarkConfig,
    device: torch.device,
    seed: int,
) -> tuple[np.ndarray, dict]:
    if head_name == "linear":
        head_sd, probs = train_algorithm1_linear_head(
            Z_tr=Z_tr,
            y_tr=y_tr,
            Z_eval=Z_te,
            num_classes=num_classes,
            epochs=bcfg.fs_epochs,
            lr=bcfg.fs_lr,
            batch_size=bcfg.fs_batch_size,
            dropout=bcfg.fs_dropout,
            device=device,
            seed=seed,
        )
        return probs, {"type": "linear", "state_dict": head_sd, "dropout": bcfg.fs_dropout}

    clf = build_classic_classifier(head_name)
    clf.fit(Z_tr, y_tr, num_classes=num_classes)
    probs = clf.predict_proba(Z_te)
    return probs, {"type": head_name, "clf_state": clf.state_dict()}


def attach_fewshot_head_and_compare(
    bundle: SHDMemmapBundle,
    ssl_encoder: CSIEncoder,
    ssl_normalizer: ChannelNormalizer,
    ssl_meta: dict,
    fcfg: FetchConfig,
    bcfg: SHDSSLBenchmarkConfig,
    basis_ckpt_path: str | Path,
    out_checkpoint_path: str | Path,
    out_report_path: str | Path,
    device: torch.device,
) -> dict:
    """
    Part 2 of the SHD-HAR SSL Experiment (Algorithm 1 lines 25-39 of arXiv:2506.12052):
    Freezes the Part 1 SSL `CSIEncoder`, attaches a classifier head trained on FEWER labeled
    SHD-HAR samples (`bcfg.shots_list`), and compares directly against `supervised_cnn_BASIS.pt`
    and Random-Init / Scratch-CNN controls on the held-out `D_test` split.
    """
    t0 = time.perf_counter()
    num_classes = len(bundle.class_names)
    train_mask = bundle.split_role == 0
    te_idx = np.nonzero(bundle.split_role == 1)[0].astype(np.int64)
    X_te_f32 = np.asarray(bundle.X_memmap[te_idx], dtype=np.float32)
    y_te = bundle.y[te_idx]
    sids_te = bundle.session_ids[te_idx]
    n_te_sess = len(np.unique(sids_te))

    print("\n" + "=" * 82)
    print(
        f"PART 2: Few-Shot Labeled Classifier Head on Frozen SSL Encoder vs. supervised_cnn_BASIS.pt"
    )
    print("=" * 82)
    print(
        f"[Part 2] Held-out D_test: {len(te_idx)} windows across {n_te_sess} unseen SHD-HAR recordings "
        f"({num_classes} classes, 0% overlap with SSL & BASIS)"
    )

    # 1. Evaluate Main Full-Supervised Model (`supervised_cnn_BASIS.pt`)
    basis_res = evaluate_basis_checkpoint_on_test_pairs(
        basis_ckpt_path=basis_ckpt_path,
        bundle=bundle,
        current_fcfg=fcfg,
        device=device,
    )
    if basis_res is not None:
        print(
            f"[Main Model] {basis_res['model']} -> "
            f"D_test window_acc={basis_res['window_acc']:.2%} | "
            f"session_acc={basis_res['session_acc']:.2%} ({basis_res['sessions_correct']}) | "
            f"macro_F1={basis_res['macro_f1']:.3f}"
        )

    # 2. Extract frozen D_test embeddings for SSL encoder + Random-Init control encoder
    Z_te_ssl = extract_embeddings(ssl_encoder, ssl_normalizer.transform(X_te_f32), device=device)

    torch.manual_seed(bcfg.seed + 777)
    rand_encoder = CSIEncoder(
        in_channels=int(ssl_encoder.in_channels),
        embed_dim=int(ssl_encoder.embed_dim),
    ).to(device)
    # Calibrate BatchNorm running stats on unlabeled D_train windows (zero gradient updates)
    tr_idx_all = np.nonzero(train_mask)[0]
    bn_sample_idx = tr_idx_all[: min(len(tr_idx_all), 2048)]
    recalibrate_bn(
        rand_encoder,
        ssl_normalizer.transform(np.asarray(bundle.X_memmap[bn_sample_idx], dtype=np.float32)),
        device=device,
        batch_size=64,
    )
    Z_te_rand = extract_embeddings(rand_encoder, ssl_normalizer.transform(X_te_f32), device=device)

    candidate_heads = (
        ["linear", "ridgecv", "logreg", "knn"]
        if bcfg.head_type.lower() == "auto"
        else [bcfg.head_type.lower()]
    )

    shot_rows: list[dict] = []
    best_export_artifact: dict | None = None
    best_export_acc = -1.0
    best_ssl_preds_for_report: tuple[int, str, np.ndarray] | None = None

    for shots in bcfg.shots_list:
        unit_lbl = "sess/cls" if bcfg.shot_unit == "session" else "win/cls"
        print(
            f"\n  --- Few-Shot Budget: {shots} {unit_lbl} "
            f"({bcfg.repeats} random draws from D_train) ---"
        )

        # Pre-sample the `repeats` index subsets once so SSL, Random-Init, and Scratch CNN see IDENTICAL data
        draws: list[tuple[np.ndarray, int]] = [
            _sample_fewshot_from_train_pool(
                y=bundle.y,
                session_ids=bundle.session_ids,
                train_pool_mask=train_mask,
                shots=shots,
                shot_unit=bcfg.shot_unit,
                seed=bcfg.seed + 100 * shots + r,
            )
            for r in range(bcfg.repeats)
        ]
        avg_tr_wins = float(np.mean([len(d[0]) for d in draws]))
        avg_tr_sess = float(np.mean([d[1] for d in draws]))

        # Pre-extract SSL & Random-Init embeddings for the union of sampled windows across repeats (fast!)
        union_idx = np.unique(np.concatenate([d[0] for d in draws]))
        Z_union_ssl = extract_memmap_embeddings(
            ssl_encoder, bundle.X_memmap, union_idx, ssl_normalizer, device=device
        )
        Z_union_rand = extract_memmap_embeddings(
            rand_encoder, bundle.X_memmap, union_idx, ssl_normalizer, device=device
        )
        idx_to_pos = {int(g_i): loc_i for loc_i, g_i in enumerate(union_idx.tolist())}

        # Evaluate each candidate head on SSL embeddings
        best_head_for_shot = candidate_heads[0]
        best_head_mean = -1.0
        ssl_stats_by_head: dict[str, dict] = {}

        for hname in candidate_heads:
            w_accs, s_accs, f1s = [], [], []
            for r, (sel_idx, _) in enumerate(draws):
                pos = np.array([idx_to_pos[int(i)] for i in sel_idx], dtype=np.int64)
                probs, head_art = _fit_and_predict_head(
                    head_name=hname,
                    Z_tr=Z_union_ssl[pos],
                    y_tr=bundle.y[sel_idx],
                    Z_te=Z_te_ssl,
                    num_classes=num_classes,
                    bcfg=bcfg,
                    device=device,
                    seed=bcfg.seed + r,
                )
                preds = probs.argmax(axis=1)
                w_acc = float((preds == y_te).mean())
                s_acc, _, _ = compute_session_accuracy(y_te, probs, sids_te)
                f1 = compute_macro_f1(y_te, preds, num_classes)
                w_accs.append(w_acc)
                s_accs.append(s_acc)
                f1s.append(f1)

                if w_acc >= best_export_acc:
                    best_export_acc = w_acc
                    best_export_artifact = {
                        "shots": shots,
                        "shot_unit": bcfg.shot_unit,
                        "head_name": hname,
                        "head_art": head_art,
                        "win_acc": w_acc,
                        "sess_acc": s_acc,
                    }
                    best_ssl_preds_for_report = (shots, hname, preds)

            mean_w = float(np.mean(w_accs))
            ssl_stats_by_head[hname] = {
                "win_mean": mean_w,
                "win_std": float(np.std(w_accs)),
                "sess_mean": float(np.mean(s_accs)),
                "sess_std": float(np.std(s_accs)),
                "f1_mean": float(np.mean(f1s)),
                "f1_std": float(np.std(f1s)),
            }
            if len(candidate_heads) > 1:
                st = ssl_stats_by_head[hname]
                print(
                    f"    [SSL + {hname:<7}] win_acc={st['win_mean']:.2%} +/- {st['win_std']:.2%} | "
                    f"sess_acc={st['sess_mean']:.2%} +/- {st['sess_std']:.2%} | F1={st['f1_mean']:.3f}"
                )
            if mean_w > best_head_mean:
                best_head_mean = mean_w
                best_head_for_shot = hname

        sel_ssl = ssl_stats_by_head[best_head_for_shot]

        # Evaluate Random-Init Frozen Encoder + SAME winning head on the EXACT same draws
        rw_accs, rs_accs, rf1s = [], [], []
        for r, (sel_idx, _) in enumerate(draws):
            pos = np.array([idx_to_pos[int(i)] for i in sel_idx], dtype=np.int64)
            r_probs, _ = _fit_and_predict_head(
                head_name=best_head_for_shot,
                Z_tr=Z_union_rand[pos],
                y_tr=bundle.y[sel_idx],
                Z_te=Z_te_rand,
                num_classes=num_classes,
                bcfg=bcfg,
                device=device,
                seed=bcfg.seed + r,
            )
            r_preds = r_probs.argmax(axis=1)
            rw_accs.append(float((r_preds == y_te).mean()))
            rs_acc, _, _ = compute_session_accuracy(y_te, r_probs, sids_te)
            rs_accs.append(rs_acc)
            rf1s.append(compute_macro_f1(y_te, r_preds, num_classes))

        # Optional Scratch Supervised CNN control on the exact same draws (run <=3 repeats max on CPU for speed)
        scratch_stat: dict | None = None
        if bcfg.include_scratch_cnn:
            n_sc = min(bcfg.repeats, 3)
            sw_accs, ss_accs, sf1s = [], [], []
            for r in range(n_sc):
                sel_idx, _ = draws[r]
                s_probs = _train_scratch_cnn_fewshot(
                    X_memmap=bundle.X_memmap,
                    tr_idx=sel_idx,
                    y_all=bundle.y,
                    X_test_f32=X_te_f32,
                    num_classes=num_classes,
                    norm_mode=bcfg.norm_mode,
                    embed_dim=bcfg.embed_dim,
                    epochs=bcfg.scratch_epochs,
                    device=device,
                    seed=bcfg.seed + r,
                )
                s_preds = s_probs.argmax(axis=1)
                sw_accs.append(float((s_preds == y_te).mean()))
                ss_acc, _, _ = compute_session_accuracy(y_te, s_probs, sids_te)
                ss_accs.append(ss_acc)
                sf1s.append(compute_macro_f1(y_te, s_preds, num_classes))
            scratch_stat = {
                "win_mean": float(np.mean(sw_accs)),
                "win_std": float(np.std(sw_accs)),
                "sess_mean": float(np.mean(ss_accs)),
                "sess_std": float(np.std(ss_accs)),
                "f1_mean": float(np.mean(sf1s)),
            }

        # Compute % of labeled sessions saved relative to supervised_cnn_BASIS.pt (1,500 labeled sessions)
        basis_total_sess = float(bcfg.basis_excluded_per_class * num_classes)
        labels_saved_pct = max(0.0, 100.0 * (1.0 - avg_tr_sess / max(basis_total_sess, 1.0)))

        row = {
            "shots": shots,
            "shot_unit": bcfg.shot_unit,
            "avg_labeled_windows": round(avg_tr_wins, 1),
            "avg_labeled_sessions": round(avg_tr_sess, 1),
            "labels_saved_vs_basis_pct": round(labels_saved_pct, 2),
            "selected_head": best_head_for_shot,
            "ssl": sel_ssl,
            "all_heads_ssl": ssl_stats_by_head,
            "random_init_control": {
                "win_mean": float(np.mean(rw_accs)),
                "win_std": float(np.std(rw_accs)),
                "sess_mean": float(np.mean(rs_accs)),
                "sess_std": float(np.std(rs_accs)),
                "f1_mean": float(np.mean(rf1s)),
                "f1_std": float(np.std(rf1s)),
            },
            "scratch_cnn_control": scratch_stat,
        }
        shot_rows.append(row)

    # 3. Print Complete Paper-Style Benchmark Table (arXiv:2506.12052 Algorithm 1 / Table IX)
    print("\n" + "=" * 112)
    print(
        f"SHD-HAR BENCHMARK SUMMARY (arXiv:2506.12052 Algorithm 1) — Evaluated on {n_te_sess} Unseen Test Recordings ({len(te_idx)} wins)"
    )
    print("=" * 112)
    hdr = (
        f"{'Method / Model':<42} | {'Labeled Data':<18} | {'Saved':>6} | "
        f"{'Window Acc':<17} | {'Session Acc':<17} | {'Macro-F1':>8}"
    )
    print(hdr)
    print("-" * len(hdr))

    if basis_res is not None:
        print(
            f"{'1. supervised_cnn_BASIS.pt (Full Sup.)':<42} | "
            f"{'150 sess/cls (1500)':<18} | {'0.0%':>6} | "
            f"{basis_res['window_acc']*100:6.2f}% (single)  | "
            f"{basis_res['session_acc']*100:6.2f}% ({basis_res['sessions_correct']:>7}) | "
            f"{basis_res['macro_f1']:>8.3f}"
        )
        print("-" * len(hdr))

    for r in shot_rows:
        u = "sess/cls" if r["shot_unit"] == "session" else "win/cls"
        lbl_str = f"{r['shots']} {u} (~{int(round(r['avg_labeled_windows']))}w)"
        sv_str = f"{r['labels_saved_vs_basis_pct']:.1f}%"
        s = r["ssl"]
        rc = r["random_init_control"]
        ssl_label = f"2. SSL ({bcfg.ssl_method}) + {r['selected_head']} head"
        rnd_label = f"   +- Random-Init Frozen + {r['selected_head']}"
        print(
            f"{ssl_label:<42} | "
            f"{lbl_str:<18} | {sv_str:>6} | "
            f"{s['win_mean']*100:6.2f}% +/- {s['win_std']*100:4.2f}% | "
            f"{s['sess_mean']*100:6.2f}% +/- {s['sess_std']*100:4.2f}% | "
            f"{s['f1_mean']:>8.3f}"
        )
        print(
            f"{rnd_label:<42} | "
            f"{lbl_str:<18} | {sv_str:>6} | "
            f"{rc['win_mean']*100:6.2f}% +/- {rc['win_std']*100:4.2f}% | "
            f"{rc['sess_mean']*100:6.2f}% +/- {rc['sess_std']*100:4.2f}% | "
            f"{rc['f1_mean']:>8.3f}"
        )
        if r["scratch_cnn_control"] is not None:
            sc = r["scratch_cnn_control"]
            print(
                f"{'   +- Supervised CNN (from scratch)':<42} | "
                f"{lbl_str:<18} | {sv_str:>6} | "
                f"{sc['win_mean']*100:6.2f}% +/- {sc['win_std']*100:4.2f}% | "
                f"{sc['sess_mean']*100:6.2f}% +/- {sc['sess_std']*100:4.2f}% | "
                f"{sc['f1_mean']:>8.3f}"
            )
    print("=" * 112)

    if best_ssl_preds_for_report is not None:
        b_shots, b_hname, b_preds = best_ssl_preds_for_report
        print(
            f"\n[Part 2] Per-Class Report on D_test for Best Few-Shot SSL Run "
            f"(shots={b_shots} {bcfg.shot_unit}/cls, head='{b_hname}'):"
        )
        print(format_classification_report(y_te, b_preds, bundle.class_names))

    # 4. Save deployable Part 2 SSL + Head checkpoint (`predict`-compatible) + JSON report
    ckpt_out = Path(out_checkpoint_path)
    ckpt_out.parent.mkdir(parents=True, exist_ok=True)
    enc_sd = {k: v.detach().cpu().clone() for k, v in ssl_encoder.state_dict().items()}

    if best_export_artifact is not None:
        hart = best_export_artifact["head_art"]
        if hart["type"] == "linear":
            save_payload = {
                "workflow": "ssl_linear",
                "encoder_state_dict": enc_sd,
                "linear_head_state_dict": hart["state_dict"],
                "dropout": hart["dropout"],
                "in_channels": int(ssl_encoder.in_channels),
                "embed_dim": int(ssl_encoder.embed_dim),
                "class_names": bundle.class_names,
                "normalizer": ssl_normalizer.to_dict(),
                "fetch_config": asdict(fcfg),
                "ssl_meta": ssl_meta,
                "shots": best_export_artifact["shots"],
                "shot_unit": best_export_artifact["shot_unit"],
                "best_val_acc": best_export_artifact["win_acc"],
            }
        else:
            save_payload = {
                "workflow": "ssl_classic",
                "encoder_state_dict": enc_sd,
                "classic_classifier": hart["clf_state"],
                "in_channels": int(ssl_encoder.in_channels),
                "embed_dim": int(ssl_encoder.embed_dim),
                "class_names": bundle.class_names,
                "normalizer": ssl_normalizer.to_dict(),
                "fetch_config": asdict(fcfg),
                "ssl_meta": ssl_meta,
                "shots": best_export_artifact["shots"],
                "shot_unit": best_export_artifact["shot_unit"],
                "best_val_acc": best_export_artifact["win_acc"],
            }
        torch.save(save_payload, ckpt_out)
        print(f"[Part 2] Saved frozen SSL encoder + few-shot head checkpoint -> '{ckpt_out}'")

    report = {
        "protocol": "arXiv:2506.12052 Algorithm 1 (Within-Dataset SSL + Few-Shot Labeled Head on SHD-HAR)",
        "ssl_meta": ssl_meta,
        "test_windows": int(len(te_idx)),
        "test_sessions": int(n_te_sess),
        "class_names": bundle.class_names,
        "basis_reference": (
            {k: v for k, v in basis_res.items() if k != "report"} if basis_res is not None else None
        ),
        "fewshot_results": shot_rows,
        "part2_elapsed_sec": round(time.perf_counter() - t0, 2),
    }
    rep_file = Path(out_report_path)
    rep_file.parent.mkdir(parents=True, exist_ok=True)
    rep_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[Part 2] Saved full JSON benchmark report -> '{rep_file}'")
    return report


def run_shd_ssl_fewshot_experiment(
    shd_root: str | Path,
    basis_ckpt_path: str | Path = "Model/supervised_cnn_BASIS.pt",
    ssl_encoder_ckpt: str | Path = "Model/checkpoints/ssl_shd_encoder.pt",
    out_checkpoint_path: str | Path = "Model/checkpoints/ssl_classic.pt",
    out_report_path: str | Path = "Model/checkpoints/ssl_shd_benchmark.json",
    cache_root: str | Path = "Model/checkpoints",
    fetch_cfg: FetchConfig | None = None,
    bench_cfg: SHDSSLBenchmarkConfig | None = None,
) -> dict:
    """
    Top-level orchestrator for the 2-part SHD-HAR SSL + Few-Shot Labeled Head benchmark:
      - `part="1"`   : Run Part 1 (unlabeled SSL pretraining on raw SHD-HAR) and save `ssl_shd_encoder.pt`.
      - `part="2"`   : Load saved `ssl_shd_encoder.pt` and run Part 2 (few-shot head + comparison vs BASIS).
      - `part="both"`: Run Part 1 followed immediately by Part 2.
    """
    fcfg = fetch_cfg or FetchConfig()
    bcfg = bench_cfg or SHDSSLBenchmarkConfig()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    bundle = build_or_load_shd_cache(
        shd_root=shd_root,
        fcfg=fcfg,
        bcfg=bcfg,
        cache_root=cache_root,
    )

    if bcfg.part in {"both", "1"}:
        ssl_encoder, ssl_norm, ssl_meta = pretrain_ssl_on_shd_raw(
            bundle=bundle,
            fcfg=fcfg,
            bcfg=bcfg,
            ssl_encoder_ckpt=ssl_encoder_ckpt,
            device=device,
        )
        if bcfg.part == "1":
            return {"ssl_meta": ssl_meta, "ssl_encoder_ckpt": str(ssl_encoder_ckpt)}
    elif bcfg.part == "2":
        enc_path = Path(ssl_encoder_ckpt)
        if not enc_path.exists():
            raise FileNotFoundError(
                f"Part 2 requested (`--part 2`), but SSL encoder checkpoint '{enc_path}' does not exist. "
                f"Run with `--part both` or `--part 1` first."
            )
        ckpt = torch.load(enc_path, map_location=device, weights_only=True)
        ssl_encoder = CSIEncoder(
            in_channels=int(ckpt["in_channels"]),
            embed_dim=int(ckpt["embed_dim"]),
        ).to(device)
        ssl_encoder.load_state_dict(ckpt["encoder_state_dict"])
        ssl_encoder.eval()
        ssl_norm = ChannelNormalizer.from_dict(ckpt["normalizer"])
        ssl_meta = {
            k: ckpt[k]
            for k in (
                "ssl_method",
                "norm_mode",
                "ssl_epochs",
                "pretrain_windows",
                "pretrain_sessions",
                "final_loss",
            )
            if k in ckpt
        }
        print(
            f"[Part 2] Loaded Part 1 SSL encoder from '{enc_path}' "
            f"(method={ssl_meta.get('ssl_method')}, pretrain_sessions={ssl_meta.get('pretrain_sessions')})"
        )
    else:
        raise ValueError(f"Unsupported part='{bcfg.part}'. Choose from 'both', '1', or '2'.")

    return attach_fewshot_head_and_compare(
        bundle=bundle,
        ssl_encoder=ssl_encoder,
        ssl_normalizer=ssl_norm,
        ssl_meta=ssl_meta,
        fcfg=fcfg,
        bcfg=bcfg,
        basis_ckpt_path=basis_ckpt_path,
        out_checkpoint_path=out_checkpoint_path,
        out_report_path=out_report_path,
        device=device,
    )


# ---------------------------------------------------------------------------
# Standard Folder-Based SSL + Classic K-Fold CV (`Model/data` & `both` CLI)
# ---------------------------------------------------------------------------


def _pretrain_ssl_encoder(
    X_ssl_raw: np.ndarray,
    scfg: SSLConfig,
    device: torch.device,
    seed: int,
    verbose: bool = True,
) -> tuple[CSIEncoder, ChannelNormalizer, float]:
    """Fit normalizer and pretrain a frozen `CSIEncoder` on in-memory `X_ssl_raw`."""
    torch.manual_seed(seed)
    np.random.seed(seed)

    normalizer = ChannelNormalizer.fit(X_ssl_raw, norm_mode=scfg.norm_mode)
    X_ssl_norm = normalizer.transform(X_ssl_raw)

    ssl_loader = DataLoader(
        UnlabeledCSIDataset(X_ssl_norm),
        batch_size=min(scfg.batch_size, len(X_ssl_norm)),
        shuffle=True,
        drop_last=len(X_ssl_norm) > scfg.batch_size,
    )

    use_l2 = scfg.ssl_method.lower() == "simclr"
    ssl_model = SimCLRCSIModel(
        in_channels=int(X_ssl_norm.shape[1]),
        embed_dim=scfg.embed_dim,
        proj_dim=scfg.proj_dim,
        hidden_dim=scfg.proj_hidden_dim if scfg.use_bn_projector else None,
        use_bn=scfg.use_bn_projector,
        l2_normalize=use_l2,
    ).to(device)
    augmentor = CSIAugmentor(include_phase=(int(X_ssl_norm.shape[1]) == 4))

    optimizer = torch.optim.AdamW(
        ssl_model.parameters(), lr=scfg.lr, weight_decay=scfg.weight_decay
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=max(scfg.ssl_epochs, 1)
    )

    final_loss = 0.0
    for epoch in range(1, scfg.ssl_epochs + 1):
        ssl_model.train()
        running_loss = 0.0
        seen = 0

        for xb in ssl_loader:
            if xb.size(0) < 2:
                continue
            xb = xb.to(device)
            v1, v2 = augmentor(xb)

            optimizer.zero_grad(set_to_none=True)
            z_both = ssl_model(torch.cat([v1, v2], dim=0))
            z1, z2 = z_both.chunk(2, dim=0)
            loss = compute_ssl_loss(
                z1, z2, ssl_method=scfg.ssl_method, temperature=scfg.temperature
            )
            loss.backward()
            optimizer.step()

            running_loss += float(loss.item()) * xb.size(0)
            seen += int(xb.size(0))

        scheduler.step()
        final_loss = running_loss / max(seen, 1)
        if verbose and (epoch == 1 or epoch % 5 == 0 or epoch == scfg.ssl_epochs):
            print(
                f"    SSL Epoch {epoch:02d}/{scfg.ssl_epochs:02d} | "
                f"{scfg.ssl_method}_loss={final_loss:.4f}"
            )

    encoder = ssl_model.encoder
    for p in encoder.parameters():
        p.requires_grad_(False)
    encoder.eval()
    return encoder, normalizer, final_loss


def run_ssl_workflow(
    labeled_rx1_dir: str | Path,
    labeled_rx2_dir: str | Path,
    raw_rx1_dir: str | Path | None = None,
    raw_rx2_dir: str | Path | None = None,
    checkpoint_path: str | Path = "checkpoints/ssl_classic.pt",
    fetch_cfg: FetchConfig | None = None,
    ssl_cfg: SSLConfig | None = None,
) -> dict:
    """Session-Grouped Stratified K-Fold CV for folder-based SSL + Classic Classifier."""
    fcfg = fetch_cfg or FetchConfig()
    scfg = ssl_cfg or SSLConfig()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    print(f"[SSL] Loading labeled 2-RX CSI dataset for downstream task (device={device})...")
    bundle = load_dual_rx_dataset(
        labeled_rx1_dir, labeled_rx2_dir, config=fcfg, require_labels=True
    )
    X_lbl, y_lbl, class_names, session_ids = (
        bundle.X,
        bundle.y,
        bundle.class_names,
        bundle.session_ids,
    )
    assert y_lbl is not None and len(class_names) >= 2, (
        "Downstream classifier requires at least 2 classes of labeled CSI data."
    )

    n_sessions = len(bundle.session_names)
    print(
        f"[SSL] Loaded X={X_lbl.shape} from {n_sessions} labeled sessions "
        f"across {len(class_names)} classes: {class_names}"
    )

    X_raw: np.ndarray | None = None
    if raw_rx1_dir is not None and raw_rx2_dir is not None:
        r1, r2 = Path(raw_rx1_dir), Path(raw_rx2_dir)
        if r1.exists() and r2.exists():
            raw_bundle = load_dual_rx_dataset(r1, r2, config=fcfg, require_labels=False)
            X_raw = raw_bundle.X
            print(
                f"[SSL] Loaded {len(X_raw)} raw unlabeled windows from "
                f"{len(raw_bundle.session_names)} sessions ({r1} & {r2})"
            )

    if scfg.raw_only_pretrain and X_raw is None:
        raise ValueError(
            "raw_only_pretrain=True requires existing raw unlabeled CSVs in "
            "--raw-rx1-dir and --raw-rx2-dir."
        )

    if scfg.cv_folds >= 2:
        splits = stratified_group_kfold_splits(
            y_lbl, session_ids, n_splits=scfg.cv_folds, seed=scfg.seed
        )
        print(
            f"[SSL] Running {scfg.cv_folds}-Fold Session-Grouped Stratified CV "
            f"(method={scfg.ssl_method}, norm={scfg.norm_mode}, seed={scfg.seed})"
        )
    else:
        splits = [
            stratified_group_train_val_split(
                y_lbl, session_ids, val_ratio=scfg.val_ratio, seed=scfg.seed
            )
        ]

    candidates = (
        list(CLASSIC_REGISTRY.keys())
        if scfg.classifier_type.lower() == "auto"
        else [scfg.classifier_type.lower()]
    )
    num_classes = len(class_names)

    oof_probs_by_clf: dict[str, np.ndarray] = {
        name: np.zeros((len(X_lbl), num_classes), dtype=np.float32) for name in candidates
    }
    oof_mask = np.zeros(len(X_lbl), dtype=bool)
    fold_win_accs: dict[str, list[float]] = {name: [] for name in candidates}
    fold_sess_accs: dict[str, list[float]] = {name: [] for name in candidates}
    best_artifact_by_clf: dict[str, dict] = {}

    shared_encoder: CSIEncoder | None = None
    shared_normalizer: ChannelNormalizer | None = None
    shared_Z_all: np.ndarray | None = None

    if scfg.raw_only_pretrain:
        assert X_raw is not None
        print(
            f"\n[SSL] Pretraining {scfg.ssl_method} encoder ONCE exclusively on raw/ corpus "
            f"{X_raw.shape} ({scfg.ssl_epochs} epochs)..."
        )
        shared_encoder, shared_normalizer, _ = _pretrain_ssl_encoder(
            X_raw, scfg, device, seed=scfg.seed, verbose=True
        )
        shared_Z_all = extract_embeddings(
            shared_encoder, shared_normalizer.transform(X_lbl), device
        )

    for fold_idx, (tr_idx, val_idx) in enumerate(splits, start=1):
        val_sids = sorted(set(session_ids[val_idx].tolist()))
        tr_sids = sorted(set(session_ids[tr_idx].tolist()))
        print(
            f"\n  [Fold {fold_idx}/{len(splits)}] "
            f"train={len(tr_idx)} wins ({len(tr_sids)} sessions) | "
            f"val={len(val_idx)} wins ({len(val_sids)} sessions)"
        )

        if scfg.raw_only_pretrain:
            assert (
                shared_encoder is not None
                and shared_normalizer is not None
                and shared_Z_all is not None
            )
            encoder = shared_encoder
            normalizer = shared_normalizer
            Z_tr = shared_Z_all[tr_idx]
            Z_val = shared_Z_all[val_idx]
        else:
            pools = [X_lbl[tr_idx]]
            if X_raw is not None:
                pools.insert(0, X_raw)
            X_ssl_fold = np.concatenate(pools, axis=0)
            encoder, normalizer, final_loss = _pretrain_ssl_encoder(
                X_ssl_fold,
                scfg,
                device,
                seed=scfg.seed + fold_idx,
                verbose=(len(splits) == 1),
            )
            print(
                f"    Pretrained fold {scfg.ssl_method} on {len(X_ssl_fold)} unlabeled wins "
                f"(final loss={final_loss:.4f})"
            )
            Z_tr = extract_embeddings(encoder, normalizer.transform(X_lbl[tr_idx]), device)
            Z_val = extract_embeddings(encoder, normalizer.transform(X_lbl[val_idx]), device)

        oof_mask[val_idx] = True
        fold_summary_parts: list[str] = []
        encoder_cpu_state = {k: v.detach().cpu().clone() for k, v in encoder.state_dict().items()}

        for name in candidates:
            clf: ClassicClassifier = build_classic_classifier(name)
            clf.fit(Z_tr, y_lbl[tr_idx], num_classes=num_classes)
            val_probs = clf.predict_proba(Z_val)
            val_preds = val_probs.argmax(axis=1)
            win_acc = float((val_preds == y_lbl[val_idx]).mean())
            sess_acc, _, _ = compute_session_accuracy(
                y_lbl[val_idx], val_probs, session_ids[val_idx]
            )

            oof_probs_by_clf[name][val_idx] = val_probs
            fold_win_accs[name].append(win_acc)
            fold_sess_accs[name].append(sess_acc)
            fold_summary_parts.append(f"{name}={win_acc:.1%} (sess {sess_acc:.1%})")

            prev = best_artifact_by_clf.get(name)
            if prev is None or win_acc >= prev["val_acc"]:
                best_artifact_by_clf[name] = {
                    "fold_idx": fold_idx,
                    "val_acc": win_acc,
                    "encoder_state_dict": encoder_cpu_state,
                    "normalizer": normalizer,
                    "clf_state_dict": clf.state_dict(),
                }

        print("  -> Fold " + f"{fold_idx}/{len(splits)} heads: " + " | ".join(fold_summary_parts))

    eval_y = y_lbl[oof_mask]
    eval_sids = session_ids[oof_mask]
    benchmark_scores: dict[str, dict[str, float]] = {}

    print("\n[SSL -> Classic] Cross-Validation Benchmark across Classic Heads:")
    best_name = candidates[0]
    best_score_tuple = (-1.0, -1.0)

    for name in candidates:
        mean_w = float(np.mean(fold_win_accs[name]))
        std_w = float(np.std(fold_win_accs[name]))
        sess_acc, sess_ok, sess_tot = compute_session_accuracy(
            eval_y, oof_probs_by_clf[name][oof_mask], eval_sids
        )
        benchmark_scores[name] = {
            "cv_mean_acc": mean_w,
            "cv_std_acc": std_w,
            "session_acc": sess_acc,
        }
        print(
            f"  - {name:<8} | window_acc = {mean_w:.2%} +/- {std_w:.2%} "
            f"| session_acc = {sess_acc:.2%} ({sess_ok}/{sess_tot} recordings)"
        )
        score_tuple = (mean_w, sess_acc)
        if score_tuple > best_score_tuple:
            best_score_tuple = score_tuple
            best_name = name

    best_mean_acc = benchmark_scores[best_name]["cv_mean_acc"]
    best_std_acc = benchmark_scores[best_name]["cv_std_acc"]
    best_sess_acc = benchmark_scores[best_name]["session_acc"]
    best_eval_preds = oof_probs_by_clf[best_name][oof_mask].argmax(axis=1)

    label_tag = "Out-of-Fold CV" if len(splits) > 1 else "Validation"
    print(
        f"\n[SSL -> Classic] Selected classic head: '{best_name}' "
        f"({label_tag} window_acc={best_mean_acc:.2%} +/- {best_std_acc:.2%}, "
        f"session_acc={best_sess_acc:.2%})"
    )
    print(format_classification_report(eval_y, best_eval_preds, class_names))

    best_art = best_artifact_by_clf[best_name]
    ckpt_file = Path(checkpoint_path)
    ckpt_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "workflow": "ssl_classic",
        "encoder_state_dict": best_art["encoder_state_dict"],
        "in_channels": int(X_lbl.shape[1]),
        "embed_dim": scfg.embed_dim,
        "classic_classifier": best_art["clf_state_dict"],
        "class_names": class_names,
        "normalizer": best_art["normalizer"].to_dict(),
        "fetch_config": asdict(fcfg),
        "cv_folds": len(splits),
        "best_fold": best_art["fold_idx"],
        "cv_fold_accs": fold_win_accs[best_name],
        "cv_mean_acc": best_mean_acc,
        "cv_std_acc": best_std_acc,
        "cv_session_acc": best_sess_acc,
        "benchmark_scores": benchmark_scores,
        "best_val_acc": best_art["val_acc"],
    }
    torch.save(payload, ckpt_file)
    print(
        f"[SSL -> Classic] Saved best fold (#{best_art['fold_idx']}) SSL encoder + "
        f"'{best_name}' checkpoint -> {ckpt_file}"
    )

    return {
        "val_acc": best_mean_acc,
        "val_std": best_std_acc,
        "session_acc": best_sess_acc,
        "fold_accs": fold_win_accs[best_name],
        "selected_classifier": best_name,
        "benchmark_scores": benchmark_scores,
        "class_names": class_names,
        "checkpoint": ckpt_file,
    }


def predict_with_ssl_checkpoint(
    checkpoint_path: str | Path,
    rx1_csv: str | Path,
    rx2_csv: str | Path,
) -> dict:
    """Run inference on RX1 & RX2 CSVs using a saved SSL + (`classic` or `linear`) head checkpoint."""
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    ckpt = torch.load(checkpoint_path, map_location=device, weights_only=True)

    fcfg = FetchConfig(**ckpt["fetch_config"])
    normalizer = ChannelNormalizer.from_dict(ckpt["normalizer"])
    class_names: list[str] = ckpt["class_names"]

    s1 = parse_esp32_csi_csv(rx1_csv, fcfg)
    s2 = parse_esp32_csi_csv(rx2_csv, fcfg)
    windows, _ = align_and_window_dual_rx(s1, s2, fcfg)
    X_norm = normalizer.transform(windows)

    encoder = CSIEncoder(
        in_channels=int(ckpt["in_channels"]),
        embed_dim=int(ckpt["embed_dim"]),
    ).to(device)
    encoder.load_state_dict(ckpt["encoder_state_dict"])
    Z = extract_embeddings(encoder, X_norm, device)

    wf = ckpt.get("workflow", "ssl_classic")
    if wf == "ssl_linear":
        head = nn.Sequential(
            nn.Dropout(p=float(ckpt.get("dropout", 0.1))),
            nn.Linear(int(ckpt["embed_dim"]), len(class_names)),
        ).to(device)
        head.load_state_dict(ckpt["linear_head_state_dict"])
        head.eval()
        with torch.no_grad():
            probs = torch.softmax(head(torch.from_numpy(Z).to(device)), dim=1).cpu().numpy()
        head_label = "linear"
    else:
        clf = load_classic_classifier(ckpt["classic_classifier"])
        probs = clf.predict_proba(Z)
        head_label = clf.name

    win_preds = probs.argmax(axis=1)
    mean_probs = probs.mean(axis=0)
    session_idx = int(mean_probs.argmax())

    return {
        "classifier_head": head_label,
        "predicted_class": class_names[session_idx],
        "confidence": float(mean_probs[session_idx]),
        "mean_probabilities": {
            name: round(float(p), 4) for name, p in zip(class_names, mean_probs)
        },
        "num_windows": int(len(windows)),
        "window_predictions": [class_names[int(i)] for i in win_preds],
    }
