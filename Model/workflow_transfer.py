"""
Workflow 4: Transfer Learning & Optional Fine-Tuning from a Pretrained Basis Checkpoint
            (e.g. `Model/supervised_cnn_BASIS.pt` trained on SHD-HAR) onto Custom 2-RX CSI Data.

Supports:
  - `--mode frozen` (default): Freezes the pretrained `CSIEncoder` weights & BatchNorm stats,
    extracts 128-dim CSI embeddings in one fast CPU pass, and trains a new classifier head
    (`auto`, `linear`, `ridgecv`, `ridge`, `logreg`, `knn`, `gnb`) for the target classes.
  - `--mode partial`: Freezes early conv blocks (`features.0`, `features.1`), adapts the last
    conv block (`features.2`) + `proj` + new linear head.
  - `--mode finetune`: Unfreezes the full `CSIEncoder` with a smaller backbone learning rate
    (`backbone_lr = lr * 0.1`) + new linear head.

Split policy:
  - Uses Session-Grouped Stratified K-Fold CV when every class has >= 2 recording sessions.
  - If any class currently has only 1 long recording session (e.g. single-rep captures in
    `Model/data/labeled`), automatically switches to leak-free chronological temporal block
    splitting with a boundary guard gap so zero samples overlap between train and val while
    keeping all classes represented in every fold.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
import time
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader

from classic_classifiers import (
    REGISTRY as CLASSIC_REGISTRY,
    build_classic_classifier,
    load_classic_classifier,
)
from csi_fetcher import (
    ChannelNormalizer,
    FetchConfig,
    LabeledCSIDataset,
    align_and_window_dual_rx,
    load_dual_rx_dataset,
    parse_esp32_csi_csv,
    stratified_group_kfold_splits,
    stratified_group_train_val_split,
)
from models import CSIEncoder, SupervisedCSICNN
from workflow_ssl import extract_embeddings
from workflow_supervised import compute_session_accuracy, format_classification_report


@dataclass(slots=True)
class TransferConfig:
    mode: str = "frozen"              # "frozen" | "partial" | "finetune"
    head: str = "auto"                # "auto" | "linear" | "ridgecv" | "ridge" | "logreg" | "knn" | "gnb"
    norm_mode: str = "target"         # "target" (fit per-fold on custom data) | "basis" (reuse basis stats)
    resize_subcarriers: int = 0       # 0 = keep native S; >0 (e.g. 166) = interpolate S before encoder
    epochs: int = 40                  # Training epochs for PyTorch linear/finetune head
    batch_size: int = 32
    lr: float = 3e-3
    backbone_lr_scale: float = 0.1    # Backbone LR multiplier when mode in {"partial", "finetune"}
    weight_decay: float = 1e-3
    dropout: float = 0.25
    cv_folds: int = 5                 # >=2: K-Fold CV; 1: single holdout
    val_ratio: float = 0.2            # Only used if cv_folds == 1
    seed: int = 42


def _resize_subcarriers_np(X: np.ndarray, target_s: int) -> np.ndarray:
    """Optionally interpolate subcarrier axis `(N, C, T, S)` -> `(N, C, T, target_s)`."""
    if target_s <= 0 or X.shape[3] == target_s:
        return X
    xt = torch.from_numpy(X.astype(np.float32, copy=False))
    # F.interpolate on 4D tensor interpolates (H, W) = (T, S)
    out = F.interpolate(xt, size=(xt.shape[2], target_s), mode="bilinear", align_corners=False)
    return out.numpy()


def _load_basis_encoder(
    basis_checkpoint: str | Path,
    device: torch.device,
) -> tuple[CSIEncoder, dict, ChannelNormalizer | None]:
    """
    Load pretrained `CSIEncoder` weights from a saved `supervised` or `ssl_classic` checkpoint.
    Returns `(encoder, basis_meta, basis_normalizer)`.
    """
    basis_path = Path(basis_checkpoint)
    if not basis_path.exists():
        raise FileNotFoundError(
            f"Basis checkpoint not found: {basis_path}. "
            f"Pass `--basis path/to/supervised_cnn_BASIS.pt`."
        )

    ckpt = torch.load(basis_path, map_location=device, weights_only=True)
    wf = ckpt.get("workflow", "supervised")
    in_channels = int(ckpt["in_channels"])
    embed_dim = int(ckpt["embed_dim"])

    encoder = CSIEncoder(in_channels=in_channels, embed_dim=embed_dim).to(device)

    if "encoder_state_dict" in ckpt:
        encoder.load_state_dict(ckpt["encoder_state_dict"])
    elif "model_state_dict" in ckpt:
        full_sd = ckpt["model_state_dict"]
        enc_sd = {
            k[len("encoder.") :]: v
            for k, v in full_sd.items()
            if k.startswith("encoder.")
        }
        if not enc_sd:
            raise ValueError(
                f"Basis checkpoint '{basis_path}' has no 'encoder.*' weights in model_state_dict."
            )
        encoder.load_state_dict(enc_sd)
    else:
        raise ValueError(
            f"Unsupported basis checkpoint format in '{basis_path}' (workflow={wf})."
        )

    basis_norm = (
        ChannelNormalizer.from_dict(ckpt["normalizer"]) if "normalizer" in ckpt else None
    )
    meta = {
        "basis_path": str(basis_path),
        "basis_workflow": wf,
        "in_channels": in_channels,
        "embed_dim": embed_dim,
        "basis_classes": ckpt.get("class_names", []),
        "basis_val_acc": ckpt.get("best_val_acc", ckpt.get("cv_mean_acc")),
        "basis_session_acc": ckpt.get("cv_session_acc"),
        "basis_fetch_config": ckpt.get("fetch_config", {}),
    }
    return encoder, meta, basis_norm


def _temporal_block_splits(
    y: np.ndarray,
    session_ids: np.ndarray,
    n_splits: int,
    guard_windows: int,
    val_ratio: float = 0.2,
) -> tuple[list[tuple[np.ndarray, np.ndarray]], np.ndarray]:
    """
    Leak-free chronological block splitter used when a class has only 1 recording session.

    Within each session, windows are ordered chronologically and partitioned into `K`
    contiguous blocks (creating synthetic block IDs for clip-level reporting). For each fold,
    adjacent boundary windows within `guard_windows` of the validation block are dropped from
    the training fold so ZERO raw packets overlap between train and validation.
    """
    unique_sids = np.unique(session_ids)
    min_session_wins = min(int((session_ids == sid).sum()) for sid in unique_sids)

    if n_splits >= 2:
        k = min(n_splits, max(2, min_session_wins // max(guard_windows + 1, 2)))
        folds_to_build = list(range(k))
    else:
        k = max(2, int(round(1.0 / max(val_ratio, 1e-6))))
        k = min(k, max(2, min_session_wins // max(guard_windows + 1, 2)))
        folds_to_build = [k - 1]  # hold out final chronological segment of each recording

    block_ids = np.zeros_like(session_ids)
    # Pre-assign contiguous block index [0..k-1] for each window inside each session
    win_block = np.zeros(len(y), dtype=np.int64)
    session_local_pos = np.zeros(len(y), dtype=np.int64)
    for sid in unique_sids:
        idxs = np.nonzero(session_ids == sid)[0]
        n = len(idxs)
        edges = np.linspace(0, n, k + 1, dtype=int)
        for b in range(k):
            lo, hi = int(edges[b]), int(edges[b + 1])
            win_block[idxs[lo:hi]] = b
            block_ids[idxs[lo:hi]] = int(sid) * k + b
        session_local_pos[idxs] = np.arange(n, dtype=np.int64)

    splits: list[tuple[np.ndarray, np.ndarray]] = []
    for f in folds_to_build:
        tr_list: list[int] = []
        val_list: list[int] = []
        for sid in unique_sids:
            idxs = np.nonzero(session_ids == sid)[0]
            b_arr = win_block[idxs]
            val_pos = np.nonzero(b_arr == f)[0]
            if len(val_pos) == 0:
                continue
            v_lo, v_hi = int(val_pos.min()), int(val_pos.max())
            for local_i, global_i in enumerate(idxs.tolist()):
                if v_lo <= local_i <= v_hi:
                    val_list.append(global_i)
                elif local_i < v_lo - guard_windows or local_i > v_hi + guard_windows:
                    tr_list.append(global_i)
        if not tr_list or not val_list:
            raise ValueError(
                f"Temporal block fold {f + 1}/{k} had empty train/val "
                f"(train={len(tr_list)}, val={len(val_list)}). Try lowering --cv-folds."
            )
        splits.append((np.array(tr_list, dtype=np.int64), np.array(val_list, dtype=np.int64)))

    return splits, block_ids


def _train_linear_head_on_embeddings(
    Z_tr: np.ndarray,
    y_tr: np.ndarray,
    Z_val: np.ndarray,
    num_classes: int,
    tcfg: TransferConfig,
    device: torch.device,
    seed: int,
) -> tuple[dict[str, torch.Tensor], np.ndarray]:
    """Train a lightweight PyTorch `Dropout -> Linear` head on frozen `(N, D)` embeddings."""
    torch.manual_seed(seed)
    np.random.seed(seed)

    embed_dim = int(Z_tr.shape[1])
    head = nn.Sequential(
        nn.Dropout(p=tcfg.dropout),
        nn.Linear(embed_dim, num_classes),
    ).to(device)

    X_tr_t = torch.from_numpy(Z_tr.astype(np.float32)).to(device)
    y_tr_t = torch.from_numpy(y_tr.astype(np.int64)).to(device)
    X_val_t = torch.from_numpy(Z_val.astype(np.float32)).to(device)

    optimizer = torch.optim.AdamW(head.parameters(), lr=tcfg.lr, weight_decay=tcfg.weight_decay)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(tcfg.epochs, 1))
    criterion = nn.CrossEntropyLoss()

    n = len(Z_tr)
    bs = min(tcfg.batch_size, n)

    for _ in range(tcfg.epochs):
        head.train()
        perm = torch.randperm(n, device=device)
        for start in range(0, n, bs):
            idx = perm[start : start + bs]
            optimizer.zero_grad(set_to_none=True)
            logits = head(X_tr_t[idx])
            loss = criterion(logits, y_tr_t[idx])
            loss.backward()
            optimizer.step()
        scheduler.step()

    head.eval()
    with torch.no_grad():
        val_probs = torch.softmax(head(X_val_t), dim=1).cpu().numpy()

    head_state = {k: v.detach().cpu().clone() for k, v in head.state_dict().items()}
    return head_state, val_probs


def _finetune_single_fold(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    num_classes: int,
    basis_encoder_state: dict[str, torch.Tensor],
    in_channels: int,
    embed_dim: int,
    tcfg: TransferConfig,
    device: torch.device,
    fold_seed: int,
    basis_normalizer: ChannelNormalizer | None = None,
    verbose: bool = False,
) -> tuple[dict[str, torch.Tensor], ChannelNormalizer, np.ndarray, float]:
    """Fine-tune (`partial` or `finetune`) a `SupervisedCSICNN` initialized from basis encoder."""
    torch.manual_seed(fold_seed)
    np.random.seed(fold_seed)

    if tcfg.norm_mode == "basis" and basis_normalizer is not None:
        normalizer = basis_normalizer
    else:
        normalizer = ChannelNormalizer.fit(X_tr)

    X_tr_norm = _resize_subcarriers_np(normalizer.transform(X_tr), tcfg.resize_subcarriers)
    X_val_norm = _resize_subcarriers_np(normalizer.transform(X_val), tcfg.resize_subcarriers)

    train_loader = DataLoader(
        LabeledCSIDataset(X_tr_norm, y_tr),
        batch_size=min(tcfg.batch_size, len(X_tr_norm)),
        shuffle=True,
    )
    val_loader = DataLoader(
        LabeledCSIDataset(X_val_norm, y_val),
        batch_size=tcfg.batch_size,
        shuffle=False,
    )

    model = SupervisedCSICNN(
        in_channels=in_channels,
        num_classes=num_classes,
        embed_dim=embed_dim,
        dropout=tcfg.dropout,
    ).to(device)
    model.encoder.load_state_dict(basis_encoder_state)

    if tcfg.mode == "partial":
        # Freeze early conv blocks (features.0, features.1); adapt features.2 + proj + classifier
        for name, param in model.encoder.named_parameters():
            if name.startswith("features.0.") or name.startswith("features.1."):
                param.requires_grad = False
            else:
                param.requires_grad = True
    elif tcfg.mode == "finetune":
        for param in model.encoder.parameters():
            param.requires_grad = True
    else:
        raise ValueError(f"Unexpected fine-tune mode: {tcfg.mode}")

    backbone_params = [p for p in model.encoder.parameters() if p.requires_grad]
    head_params = list(model.classifier.parameters())
    optimizer = torch.optim.AdamW(
        [
            {"params": backbone_params, "lr": tcfg.lr * tcfg.backbone_lr_scale},
            {"params": head_params, "lr": tcfg.lr},
        ],
        weight_decay=tcfg.weight_decay,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(tcfg.epochs, 1))
    criterion = nn.CrossEntropyLoss()

    best_val_acc = -1.0
    best_state: dict[str, torch.Tensor] | None = None
    best_val_probs: np.ndarray | None = None

    for epoch in range(1, tcfg.epochs + 1):
        model.train()
        if tcfg.mode == "partial":
            # Keep frozen early BatchNorm layers in eval mode so SHD running stats stay intact
            model.encoder.features[0].eval()
            model.encoder.features[1].eval()

        total_loss = 0.0
        correct_tr = 0
        count_tr = 0
        for xb, yb in train_loader:
            if xb.size(0) < 2:
                continue
            xb, yb = xb.to(device), yb.to(device)
            optimizer.zero_grad(set_to_none=True)
            logits = model(xb)
            loss = criterion(logits, yb)
            loss.backward()
            optimizer.step()

            total_loss += float(loss.item()) * xb.size(0)
            correct_tr += int((logits.argmax(dim=1) == yb).sum().item())
            count_tr += xb.size(0)

        scheduler.step()

        model.eval()
        prob_chunks: list[np.ndarray] = []
        with torch.no_grad():
            for xb, _ in val_loader:
                probs = torch.softmax(model(xb.to(device)), dim=1).cpu().numpy()
                prob_chunks.append(probs)

        val_probs = np.concatenate(prob_chunks, axis=0)
        val_acc = float((val_probs.argmax(axis=1) == y_val).mean())
        tr_acc = correct_tr / max(count_tr, 1)
        avg_loss = total_loss / max(count_tr, 1)

        if val_acc >= best_val_acc:
            best_val_acc = val_acc
            best_val_probs = val_probs
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}

        if verbose and (epoch == 1 or epoch % 5 == 0 or epoch == tcfg.epochs):
            print(
                f"    Epoch {epoch:02d}/{tcfg.epochs:02d} | "
                f"loss={avg_loss:.4f} | train_acc={tr_acc:.2%} | val_acc={val_acc:.2%}"
            )

    assert best_state is not None and best_val_probs is not None
    return best_state, normalizer, best_val_probs, best_val_acc


def run_transfer_workflow(
    basis_checkpoint: str | Path,
    labeled_rx1_dir: str | Path,
    labeled_rx2_dir: str | Path,
    checkpoint_path: str | Path = "checkpoints/transfer_cnn.pt",
    fetch_cfg: FetchConfig | None = None,
    transfer_cfg: TransferConfig | None = None,
) -> dict:
    """
    Transfer learn (default: frozen pretrained `CSIEncoder`) or fine-tune (`partial` / `finetune`)
    from `basis_checkpoint` onto labeled 2-RX CSI recordings in `labeled_rx1_dir` & `labeled_rx2_dir`.
    """
    fcfg = fetch_cfg or FetchConfig()
    tcfg = transfer_cfg or TransferConfig()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    t_total = time.perf_counter()
    print(f"[Transfer] Loading pretrained basis encoder from '{basis_checkpoint}' on device={device}...")
    basis_encoder, basis_meta, basis_norm = _load_basis_encoder(basis_checkpoint, device=device)
    basis_encoder_sd = {
        k: v.detach().cpu().clone() for k, v in basis_encoder.state_dict().items()
    }
    print(
        f"[Transfer] Basis loaded: workflow={basis_meta['basis_workflow']}, "
        f"in_channels={basis_meta['in_channels']}, embed_dim={basis_meta['embed_dim']}, "
        f"source_classes={len(basis_meta['basis_classes'])} "
        f"(val_acc={basis_meta['basis_val_acc']:.2%}, session_acc={basis_meta['basis_session_acc']:.2%})"
        if isinstance(basis_meta["basis_val_acc"], float)
        and isinstance(basis_meta["basis_session_acc"], float)
        else f"[Transfer] Basis loaded: workflow={basis_meta['basis_workflow']}, "
        f"in_channels={basis_meta['in_channels']}, embed_dim={basis_meta['embed_dim']}"
    )

    print("[Transfer] Loading target labeled 2-RX CSI data...")
    bundle = load_dual_rx_dataset(
        labeled_rx1_dir, labeled_rx2_dir, config=fcfg, require_labels=True
    )
    X, y, class_names, session_ids = (
        bundle.X,
        bundle.y,
        bundle.class_names,
        bundle.session_ids,
    )
    assert y is not None and len(class_names) >= 2, (
        "Transfer learning requires at least 2 classes of labeled CSI data."
    )
    if int(X.shape[1]) != int(basis_meta["in_channels"]):
        raise ValueError(
            f"Channel count mismatch: target data has C={X.shape[1]} channels, "
            f"but basis checkpoint expects C={basis_meta['in_channels']} "
            f"(check --amp-only flag)."
        )

    n_sessions = len(bundle.session_names)
    num_classes = len(class_names)
    sessions_per_class = {
        cls: len(set(session_ids[y == i].tolist())) for i, cls in enumerate(class_names)
    }
    min_sess_per_cls = min(sessions_per_class.values())
    print(
        f"[Transfer] Loaded target X={X.shape} (N, C, T, S) from {n_sessions} sessions "
        f"across {num_classes} classes: {class_names}"
    )
    if tcfg.resize_subcarriers > 0 and tcfg.resize_subcarriers != X.shape[3]:
        print(
            f"[Transfer] Subcarrier resize enabled: S={X.shape[3]} -> {tcfg.resize_subcarriers} "
            f"(bilinear interpolation before encoder)"
        )

    # Choose leak-free CV split strategy
    eval_group_ids = session_ids
    group_unit = "sessions"
    if min_sess_per_cls < 2:
        guard = max(1, math.ceil(fcfg.window_size / max(fcfg.window_stride, 1)) - 1)
        splits, eval_group_ids = _temporal_block_splits(
            y=y,
            session_ids=session_ids,
            n_splits=tcfg.cv_folds,
            guard_windows=guard,
            val_ratio=tcfg.val_ratio,
        )
        group_unit = "temporal blocks"
        print(
            f"[Transfer] Note: target classes have as few as {min_sess_per_cls} session/class "
            f"({sessions_per_class}). Using {len(splits)}-Fold leak-free chronological temporal-block CV "
            f"(guard={guard} window(s) dropped between train & val so zero packets overlap)."
        )
    elif tcfg.cv_folds >= 2:
        splits = stratified_group_kfold_splits(
            y, session_ids, n_splits=tcfg.cv_folds, seed=tcfg.seed
        )
        print(
            f"[Transfer] Running {tcfg.cv_folds}-Fold Session-Grouped Stratified CV "
            f"(mode={tcfg.mode}, head={tcfg.head}, norm={tcfg.norm_mode}, seed={tcfg.seed})"
        )
    else:
        splits = [
            stratified_group_train_val_split(
                y, session_ids, val_ratio=tcfg.val_ratio, seed=tcfg.seed
            )
        ]
        print(
            f"[Transfer] Running single Session-Grouped Stratified holdout "
            f"(mode={tcfg.mode}, head={tcfg.head}, val_ratio={tcfg.val_ratio}, seed={tcfg.seed})"
        )

    # ------------------------------------------------------------------
    # MODE A: Frozen Pretrained Encoder (Fast CPU Transfer Learning)
    # ------------------------------------------------------------------
    if tcfg.mode == "frozen":
        basis_encoder.eval()
        for p in basis_encoder.parameters():
            p.requires_grad = False

        all_heads = list(CLASSIC_REGISTRY.keys()) + ["linear"]
        candidate_heads = all_heads if tcfg.head == "auto" else [tcfg.head]

        oof_probs_by_head = {
            name: np.zeros((len(X), num_classes), dtype=np.float32) for name in candidate_heads
        }
        oof_mask = np.zeros(len(X), dtype=bool)
        fold_accs_by_head: dict[str, list[float]] = {name: [] for name in candidate_heads}
        fold_sess_by_head: dict[str, list[float]] = {name: [] for name in candidate_heads}
        best_artifact_by_head: dict[str, tuple[float, int, dict]] = {}

        for fold_idx, (tr_idx, val_idx) in enumerate(splits, start=1):
            t_fold = time.perf_counter()
            if tcfg.norm_mode == "basis" and basis_norm is not None:
                normalizer = basis_norm
            else:
                normalizer = ChannelNormalizer.fit(X[tr_idx])

            X_tr_in = _resize_subcarriers_np(normalizer.transform(X[tr_idx]), tcfg.resize_subcarriers)
            X_val_in = _resize_subcarriers_np(normalizer.transform(X[val_idx]), tcfg.resize_subcarriers)

            Z_tr = extract_embeddings(basis_encoder, X_tr_in, device=device)
            Z_val = extract_embeddings(basis_encoder, X_val_in, device=device)

            tr_groups = len(set(eval_group_ids[tr_idx].tolist()))
            val_groups = len(set(eval_group_ids[val_idx].tolist()))
            print(
                f"\n  [Fold {fold_idx}/{len(splits)}] "
                f"train={len(tr_idx)} wins ({tr_groups} {group_unit}) | "
                f"val={len(val_idx)} wins ({val_groups} {group_unit})"
            )

            fold_summaries: list[str] = []
            for name in candidate_heads:
                if name == "linear":
                    head_state, val_probs = _train_linear_head_on_embeddings(
                        Z_tr=Z_tr,
                        y_tr=y[tr_idx],
                        Z_val=Z_val,
                        num_classes=num_classes,
                        tcfg=tcfg,
                        device=device,
                        seed=tcfg.seed + fold_idx,
                    )
                    artifact = {
                        "workflow": "transfer_cnn",
                        "head_type": "linear",
                        "head_state": head_state,
                        "normalizer": normalizer.to_dict(),
                    }
                else:
                    clf = build_classic_classifier(name)
                    clf.fit(Z_tr, y[tr_idx], num_classes=num_classes)
                    val_probs = clf.predict_proba(Z_val)
                    artifact = {
                        "workflow": "transfer_classic",
                        "head_type": name,
                        "classifier_state": clf.state_dict(),
                        "normalizer": normalizer.to_dict(),
                    }

                win_acc = float((val_probs.argmax(axis=1) == y[val_idx]).mean())
                grp_acc, _, _ = compute_session_accuracy(
                    y[val_idx], val_probs, eval_group_ids[val_idx]
                )
                oof_probs_by_head[name][val_idx] = val_probs
                fold_accs_by_head[name].append(win_acc)
                fold_sess_by_head[name].append(grp_acc)
                fold_summaries.append(f"{name}={win_acc:.1%} (clip {grp_acc:.1%})")

                prev = best_artifact_by_head.get(name)
                if prev is None or win_acc >= prev[0]:
                    best_artifact_by_head[name] = (win_acc, fold_idx, artifact)

            oof_mask[val_idx] = True
            elapsed = time.perf_counter() - t_fold
            print(f"  -> Fold {fold_idx}/{len(splits)} heads ({elapsed:.2f}s): " + " | ".join(fold_summaries))

        # Benchmark summary across heads
        total_time = time.perf_counter() - t_total
        print(f"\n[Transfer (frozen)] Cross-Validation Benchmark (total={total_time:.2f}s):")
        head_ranking: list[tuple[float, float, str]] = []
        eval_y = y[oof_mask]
        eval_gids = eval_group_ids[oof_mask]

        for name in candidate_heads:
            mean_w = float(np.mean(fold_accs_by_head[name]))
            std_w = float(np.std(fold_accs_by_head[name]))
            grp_acc, grp_ok, grp_tot = compute_session_accuracy(
                eval_y, oof_probs_by_head[name][oof_mask], eval_gids
            )
            print(
                f"  - {name:<8} | window_acc = {mean_w:.2%} +/- {std_w:.2%} | "
                f"clip_acc = {grp_acc:.2%} ({grp_ok}/{grp_tot} {group_unit})"
            )
            head_ranking.append((mean_w, grp_acc, name))

        head_ranking.sort(key=lambda t: (t[0], t[1]), reverse=True)
        selected_head = head_ranking[0][2]
        mean_win_acc = float(np.mean(fold_accs_by_head[selected_head]))
        std_win_acc = float(np.std(fold_accs_by_head[selected_head]))
        sel_probs = oof_probs_by_head[selected_head][oof_mask]
        sel_preds = sel_probs.argmax(axis=1)
        overall_grp_acc, grp_ok, grp_tot = compute_session_accuracy(eval_y, sel_probs, eval_gids)

        print(
            f"\n[Transfer (frozen)] Selected head: '{selected_head}' "
            f"(window_acc={mean_win_acc:.2%} +/- {std_win_acc:.2%}, "
            f"clip_acc={overall_grp_acc:.2%} [{grp_ok}/{grp_tot}])"
        )
        print(format_classification_report(eval_y, sel_preds, class_names))

        best_fold_acc, best_fold_idx, best_art = best_artifact_by_head[selected_head]

        # Refit final production head on ALL target data? Keep best-fold artifact for strict
        # consistency, AND optionally fit on all target windows? Wait: saving the final head
        # trained on all available target windows (while reporting strict OOF CV metrics) is
        # even stronger when you have only 1 recording per class! Let's train the saved head
        # on 100% of target windows when `len(splits) > 1` so deployment uses all data while
        # CV metrics remain 100% honest out-of-fold!
        final_norm = (
            basis_norm
            if (tcfg.norm_mode == "basis" and basis_norm is not None)
            else ChannelNormalizer.fit(X)
        )
        X_all_in = _resize_subcarriers_np(final_norm.transform(X), tcfg.resize_subcarriers)
        Z_all = extract_embeddings(basis_encoder, X_all_in, device=device)

        ckpt_file = Path(checkpoint_path)
        ckpt_file.parent.mkdir(parents=True, exist_ok=True)

        if selected_head == "linear":
            full_model = SupervisedCSICNN(
                in_channels=int(basis_meta["in_channels"]),
                num_classes=num_classes,
                embed_dim=int(basis_meta["embed_dim"]),
                dropout=tcfg.dropout,
            ).to(device)
            full_model.encoder.load_state_dict(basis_encoder_sd)
            head_sd, _ = _train_linear_head_on_embeddings(
                Z_tr=Z_all,
                y_tr=y,
                Z_val=Z_all[:1],
                num_classes=num_classes,
                tcfg=tcfg,
                device=device,
                seed=tcfg.seed,
            )
            full_model.classifier.load_state_dict(head_sd)
            payload = {
                "workflow": "transfer_cnn",
                "transfer_mode": "frozen",
                "head_type": "linear",
                "model_state_dict": {k: v.detach().cpu() for k, v in full_model.state_dict().items()},
                "in_channels": int(basis_meta["in_channels"]),
                "embed_dim": int(basis_meta["embed_dim"]),
                "dropout": tcfg.dropout,
                "resize_subcarriers": tcfg.resize_subcarriers,
                "class_names": class_names,
                "normalizer": final_norm.to_dict(),
                "fetch_config": asdict(fcfg),
                "basis_meta": basis_meta,
                "cv_folds": len(splits),
                "best_fold": best_fold_idx,
                "cv_fold_accs": fold_accs_by_head[selected_head],
                "cv_mean_acc": mean_win_acc,
                "cv_std_acc": std_win_acc,
                "cv_session_acc": overall_grp_acc,
                "best_val_acc": best_fold_acc,
            }
        else:
            final_clf = build_classic_classifier(selected_head)
            final_clf.fit(Z_all, y)
            payload = {
                "workflow": "transfer_classic",
                "transfer_mode": "frozen",
                "head_type": selected_head,
                "encoder_state_dict": basis_encoder_sd,
                "classifier_type": selected_head,
                "classifier_state": final_clf.state_dict(),
                "in_channels": int(basis_meta["in_channels"]),
                "embed_dim": int(basis_meta["embed_dim"]),
                "resize_subcarriers": tcfg.resize_subcarriers,
                "class_names": class_names,
                "normalizer": final_norm.to_dict(),
                "fetch_config": asdict(fcfg),
                "basis_meta": basis_meta,
                "cv_folds": len(splits),
                "best_fold": best_fold_idx,
                "cv_fold_accs": fold_accs_by_head[selected_head],
                "cv_mean_acc": mean_win_acc,
                "cv_std_acc": std_win_acc,
                "cv_session_acc": overall_grp_acc,
                "best_val_acc": best_fold_acc,
            }

        torch.save(payload, ckpt_file)
        print(
            f"[Transfer (frozen)] Saved pretrained encoder + '{selected_head}' head "
            f"(refit on all {len(X)} target windows; OOF CV={mean_win_acc:.2%}) -> {ckpt_file}"
        )
        return {
            "mode": "frozen",
            "selected_head": selected_head,
            "val_acc": mean_win_acc,
            "val_std": std_win_acc,
            "session_acc": overall_grp_acc,
            "fold_accs": fold_accs_by_head[selected_head],
            "class_names": class_names,
            "checkpoint": ckpt_file,
        }

    # ------------------------------------------------------------------
    # MODE B: Partial / Full Fine-Tuning
    # ------------------------------------------------------------------
    oof_probs = np.zeros((len(X), num_classes), dtype=np.float32)
    oof_mask = np.zeros(len(X), dtype=bool)
    fold_win_accs: list[float] = []
    fold_grp_accs: list[float] = []
    best_fold_acc = -1.0
    best_fold_idx = 0
    best_state: dict[str, torch.Tensor] | None = None
    best_normalizer: ChannelNormalizer | None = None

    for fold_idx, (tr_idx, val_idx) in enumerate(splits, start=1):
        t_fold = time.perf_counter()
        tr_groups = len(set(eval_group_ids[tr_idx].tolist()))
        val_groups = len(set(eval_group_ids[val_idx].tolist()))
        print(
            f"\n  [Fold {fold_idx}/{len(splits)}] "
            f"train={len(tr_idx)} wins ({tr_groups} {group_unit}) | "
            f"val={len(val_idx)} wins ({val_groups} {group_unit})"
        )
        state, normalizer, val_probs, val_acc = _finetune_single_fold(
            X_tr=X[tr_idx],
            y_tr=y[tr_idx],
            X_val=X[val_idx],
            y_val=y[val_idx],
            num_classes=num_classes,
            basis_encoder_state=basis_encoder_sd,
            in_channels=int(basis_meta["in_channels"]),
            embed_dim=int(basis_meta["embed_dim"]),
            tcfg=tcfg,
            device=device,
            fold_seed=tcfg.seed + fold_idx,
            basis_normalizer=basis_norm,
            verbose=(len(splits) == 1),
        )
        grp_acc, grp_ok, grp_tot = compute_session_accuracy(
            y[val_idx], val_probs, eval_group_ids[val_idx]
        )
        elapsed = time.perf_counter() - t_fold
        print(
            f"  -> Fold {fold_idx}/{len(splits)} result ({elapsed:.2f}s): "
            f"window_acc={val_acc:.2%} | clip_acc={grp_acc:.2%} ({grp_ok}/{grp_tot} {group_unit})"
        )

        oof_probs[val_idx] = val_probs
        oof_mask[val_idx] = True
        fold_win_accs.append(val_acc)
        fold_grp_accs.append(grp_acc)

        if val_acc >= best_fold_acc:
            best_fold_acc = val_acc
            best_fold_idx = fold_idx
            best_state = state
            best_normalizer = normalizer

    mean_win_acc = float(np.mean(fold_win_accs))
    std_win_acc = float(np.std(fold_win_accs))
    eval_y = y[oof_mask]
    eval_probs = oof_probs[oof_mask]
    eval_preds = eval_probs.argmax(axis=1)
    overall_grp_acc, grp_ok, grp_tot = compute_session_accuracy(
        eval_y, eval_probs, eval_group_ids[oof_mask]
    )
    total_time = time.perf_counter() - t_total

    print(f"\n[Transfer ({tcfg.mode})] Out-of-Fold CV Summary (total={total_time:.2f}s):")
    print(
        f"  Window Accuracy  : {mean_win_acc:.2%} +/- {std_win_acc:.2%} "
        f"(folds: {[round(a * 100, 1) for a in fold_win_accs]})"
    )
    print(
        f"  Clip Accuracy    : {overall_grp_acc:.2%} ({grp_ok}/{grp_tot} {group_unit} correct)"
    )
    print(format_classification_report(eval_y, eval_preds, class_names))

    assert best_state is not None and best_normalizer is not None
    ckpt_file = Path(checkpoint_path)
    ckpt_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "workflow": "transfer_cnn",
        "transfer_mode": tcfg.mode,
        "head_type": "linear",
        "model_state_dict": best_state,
        "in_channels": int(basis_meta["in_channels"]),
        "embed_dim": int(basis_meta["embed_dim"]),
        "dropout": tcfg.dropout,
        "resize_subcarriers": tcfg.resize_subcarriers,
        "class_names": class_names,
        "normalizer": best_normalizer.to_dict(),
        "fetch_config": asdict(fcfg),
        "basis_meta": basis_meta,
        "cv_folds": len(splits),
        "best_fold": best_fold_idx,
        "cv_fold_accs": fold_win_accs,
        "cv_mean_acc": mean_win_acc,
        "cv_std_acc": std_win_acc,
        "cv_session_acc": overall_grp_acc,
        "best_val_acc": best_fold_acc,
    }
    torch.save(payload, ckpt_file)
    print(
        f"[Transfer ({tcfg.mode})] Saved best fold (#{best_fold_idx}, val_acc={best_fold_acc:.2%}) "
        f"checkpoint -> {ckpt_file}"
    )
    return {
        "mode": tcfg.mode,
        "selected_head": "linear",
        "val_acc": mean_win_acc,
        "val_std": std_win_acc,
        "session_acc": overall_grp_acc,
        "fold_accs": fold_win_accs,
        "class_names": class_names,
        "checkpoint": ckpt_file,
    }


def predict_with_transfer_checkpoint(
    checkpoint_path: str | Path,
    rx1_csv: str | Path,
    rx2_csv: str | Path,
) -> dict:
    """Run inference on an RX1 & RX2 CSV pair using a saved transfer-learned checkpoint."""
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    ckpt = torch.load(checkpoint_path, map_location=device, weights_only=True)

    fcfg = FetchConfig(**ckpt["fetch_config"])
    normalizer = ChannelNormalizer.from_dict(ckpt["normalizer"])
    class_names: list[str] = ckpt["class_names"]
    resize_s = int(ckpt.get("resize_subcarriers", 0))

    s1 = parse_esp32_csi_csv(rx1_csv, fcfg)
    s2 = parse_esp32_csi_csv(rx2_csv, fcfg)
    windows, _ = align_and_window_dual_rx(s1, s2, fcfg)
    X_in = _resize_subcarriers_np(normalizer.transform(windows), resize_s)

    wf = ckpt.get("workflow", "transfer_cnn")
    if wf == "transfer_cnn":
        model = SupervisedCSICNN(
            in_channels=int(ckpt["in_channels"]),
            num_classes=len(class_names),
            embed_dim=int(ckpt["embed_dim"]),
            dropout=float(ckpt["dropout"]),
        ).to(device)
        model.load_state_dict(ckpt["model_state_dict"])
        model.eval()
        with torch.no_grad():
            probs = torch.softmax(model(torch.from_numpy(X_in).to(device)), dim=1).cpu().numpy()
    elif wf == "transfer_classic":
        encoder = CSIEncoder(
            in_channels=int(ckpt["in_channels"]),
            embed_dim=int(ckpt["embed_dim"]),
        ).to(device)
        encoder.load_state_dict(ckpt["encoder_state_dict"])
        encoder.eval()
        clf = load_classic_classifier(ckpt["classifier_state"])
        Z = extract_embeddings(encoder, X_in, device=device)
        probs = clf.predict_proba(Z)
    else:
        raise ValueError(f"Unsupported transfer checkpoint workflow: {wf}")

    win_preds = probs.argmax(axis=1)
    mean_probs = probs.mean(axis=0)
    session_idx = int(mean_probs.argmax())

    return {
        "transfer_mode": ckpt.get("transfer_mode", "frozen"),
        "head_type": ckpt.get("head_type", ckpt.get("classifier_type", "linear")),
        "predicted_class": class_names[session_idx],
        "confidence": float(mean_probs[session_idx]),
        "mean_probabilities": {
            name: round(float(p), 4) for name, p in zip(class_names, mean_probs)
        },
        "num_windows": int(len(windows)),
        "window_predictions": [class_names[int(i)] for i in win_preds],
    }
