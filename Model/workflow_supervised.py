"""
Workflow 1: End-to-End Supervised Small CNN Training & Inference on 1TX-2RX CSI Data.

Uses Session-Grouped Stratified K-Fold Cross-Validation so all sliding windows from
any single CSV recording session stay strictly in either train or validation (zero leakage).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader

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
from models import SupervisedCSICNN


@dataclass(slots=True)
class SupervisedConfig:
    epochs: int = 25
    batch_size: int = 32
    lr: float = 1e-3
    weight_decay: float = 1e-4
    embed_dim: int = 128
    dropout: float = 0.25
    cv_folds: int = 5               # >=2: Stratified Group K-Fold; 1: single session-grouped holdout
    val_ratio: float = 0.2          # Only used if cv_folds == 1
    seed: int = 42


def format_classification_report(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    class_names: list[str],
) -> str:
    """Compute per-class precision/recall/F1 and overall accuracy without extra deps."""
    K = len(class_names)
    cm = np.zeros((K, K), dtype=np.int64)
    for t, p in zip(y_true, y_pred):
        cm[int(t), int(p)] += 1

    lines = [
        f"{'Class':<15} {'Prec':>7} {'Recall':>7} {'F1':>7} {'Support':>9}",
        "-" * 49,
    ]
    for c, name in enumerate(class_names):
        tp = cm[c, c]
        fp = cm[:, c].sum() - tp
        fn = cm[c, :].sum() - tp
        support = cm[c, :].sum()
        prec = tp / max(tp + fp, 1)
        rec = tp / max(tp + fn, 1)
        f1 = 2 * prec * rec / max(prec + rec, 1e-8)
        lines.append(f"{name:<15} {prec:>7.3f} {rec:>7.3f} {f1:>7.3f} {support:>9d}")

    acc = float((y_true == y_pred).mean()) if len(y_true) else 0.0
    lines.append("-" * 49)
    lines.append(f"{'Overall Acc':<15} {acc:>23.3%} {len(y_true):>9d}")
    return "\n".join(lines)


def compute_session_accuracy(
    y_true: np.ndarray,
    probs: np.ndarray,
    session_ids: np.ndarray,
) -> tuple[float, int, int]:
    """
    Evaluate session-level accuracy by averaging predicted window probabilities
    per recording session (`session_id`) and comparing against each session's true label.
    """
    unique_sids = np.unique(session_ids)
    correct = 0
    for sid in unique_sids:
        mask = session_ids == sid
        true_vals, true_counts = np.unique(y_true[mask], return_counts=True)
        true_lbl = int(true_vals[np.argmax(true_counts)])
        pred_lbl = int(probs[mask].mean(axis=0).argmax())
        if pred_lbl == true_lbl:
            correct += 1
    total = len(unique_sids)
    return (correct / max(total, 1)), correct, total


def _train_single_supervised_fold(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_val: np.ndarray,
    y_val: np.ndarray,
    num_classes: int,
    tcfg: SupervisedConfig,
    device: torch.device,
    fold_seed: int,
    verbose: bool = True,
) -> tuple[dict[str, torch.Tensor], ChannelNormalizer, np.ndarray, float]:
    """Train one SupervisedCSICNN fold with fold-isolated normalization."""
    torch.manual_seed(fold_seed)
    np.random.seed(fold_seed)

    normalizer = ChannelNormalizer.fit(X_tr)
    X_tr_norm = normalizer.transform(X_tr)
    X_val_norm = normalizer.transform(X_val)

    train_loader = DataLoader(
        LabeledCSIDataset(X_tr_norm, y_tr),
        batch_size=tcfg.batch_size,
        shuffle=True,
    )
    val_loader = DataLoader(
        LabeledCSIDataset(X_val_norm, y_val),
        batch_size=tcfg.batch_size,
        shuffle=False,
    )

    model = SupervisedCSICNN(
        in_channels=int(X_tr.shape[1]),
        num_classes=num_classes,
        embed_dim=tcfg.embed_dim,
        dropout=tcfg.dropout,
    ).to(device)

    optimizer = torch.optim.AdamW(
        model.parameters(), lr=tcfg.lr, weight_decay=tcfg.weight_decay
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=tcfg.epochs)
    criterion = nn.CrossEntropyLoss()

    best_val_acc = -1.0
    best_state: dict[str, torch.Tensor] | None = None
    best_val_probs: np.ndarray | None = None

    for epoch in range(1, tcfg.epochs + 1):
        model.train()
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
        val_preds = val_probs.argmax(axis=1)
        val_acc = float((val_preds == y_val).mean())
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


def run_supervised_workflow(
    labeled_rx1_dir: str | Path,
    labeled_rx2_dir: str | Path,
    checkpoint_path: str | Path = "checkpoints/supervised_cnn.pt",
    fetch_cfg: FetchConfig | None = None,
    train_cfg: SupervisedConfig | None = None,
) -> dict:
    """
    Fetch labeled 1TX-2RX CSVs, run Session-Grouped Stratified K-Fold CV with
    `SupervisedCSICNN` (zero session leakage between train and val), print
    per-fold and out-of-fold metrics, and save the best-fold classifier checkpoint.
    """
    fcfg = fetch_cfg or FetchConfig()
    tcfg = train_cfg or SupervisedConfig()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    print(f"[Supervised] Loading labeled 2-RX CSI data on device={device}...")
    bundle = load_dual_rx_dataset(
        labeled_rx1_dir, labeled_rx2_dir, config=fcfg, require_labels=True
    )
    X, y, class_names, session_ids = bundle.X, bundle.y, bundle.class_names, bundle.session_ids
    assert y is not None and len(class_names) >= 2, (
        "Supervised training requires at least 2 classes of labeled CSI data."
    )

    n_sessions = len(bundle.session_names)
    print(
        f"[Supervised] Loaded X={X.shape} (N, C, T, S) from {n_sessions} recording sessions "
        f"across {len(class_names)} classes: {class_names}"
    )

    if tcfg.cv_folds >= 2:
        splits = stratified_group_kfold_splits(
            y, session_ids, n_splits=tcfg.cv_folds, seed=tcfg.seed
        )
        print(
            f"[Supervised] Running {tcfg.cv_folds}-Fold Session-Grouped Stratified CV "
            f"(seed={tcfg.seed}; zero recording overlap between train & val)"
        )
    else:
        splits = [
            stratified_group_train_val_split(
                y, session_ids, val_ratio=tcfg.val_ratio, seed=tcfg.seed
            )
        ]
        print(
            f"[Supervised] Running single Session-Grouped Stratified holdout "
            f"(val_ratio={tcfg.val_ratio}, seed={tcfg.seed})"
        )

    num_classes = len(class_names)
    oof_probs = np.zeros((len(X), num_classes), dtype=np.float32)
    oof_mask = np.zeros(len(X), dtype=bool)
    fold_win_accs: list[float] = []
    fold_sess_accs: list[float] = []

    best_fold_acc = -1.0
    best_fold_idx = 0
    best_state: dict[str, torch.Tensor] | None = None
    best_normalizer: ChannelNormalizer | None = None

    for fold_idx, (tr_idx, val_idx) in enumerate(splits, start=1):
        val_sids = sorted(set(session_ids[val_idx].tolist()))
        tr_sids = sorted(set(session_ids[tr_idx].tolist()))
        print(
            f"\n  [Fold {fold_idx}/{len(splits)}] "
            f"train={len(tr_idx)} wins ({len(tr_sids)} sessions) | "
            f"val={len(val_idx)} wins ({len(val_sids)} sessions)"
        )
        missing_cls = [class_names[c] for c in sorted(set(y[val_idx].tolist())) if c not in set(y[tr_idx].tolist())]
        if missing_cls:
            print(
                f"  ! Warning: val classes {missing_cls} have 0 training sessions in Fold {fold_idx} "
                f"(add more reps/sessions or use `--chunk-sec` in prepare-custom)."
            )

        state, normalizer, val_probs, val_acc = _train_single_supervised_fold(
            X_tr=X[tr_idx],
            y_tr=y[tr_idx],
            X_val=X[val_idx],
            y_val=y[val_idx],
            num_classes=num_classes,
            tcfg=tcfg,
            device=device,
            fold_seed=tcfg.seed + fold_idx,
            verbose=(len(splits) == 1),
        )

        sess_acc, sess_ok, sess_tot = compute_session_accuracy(
            y[val_idx], val_probs, session_ids[val_idx]
        )
        print(
            f"  -> Fold {fold_idx}/{len(splits)} result: "
            f"window_acc={val_acc:.2%} | session_acc={sess_acc:.2%} ({sess_ok}/{sess_tot} sessions)"
        )

        oof_probs[val_idx] = val_probs
        oof_mask[val_idx] = True
        fold_win_accs.append(val_acc)
        fold_sess_accs.append(sess_acc)

        if val_acc >= best_fold_acc:
            best_fold_acc = val_acc
            best_fold_idx = fold_idx
            best_state = state
            best_normalizer = normalizer

    mean_win_acc = float(np.mean(fold_win_accs))
    std_win_acc = float(np.std(fold_win_accs))
    mean_sess_acc = float(np.mean(fold_sess_accs))
    std_sess_acc = float(np.std(fold_sess_accs))

    eval_y = y[oof_mask]
    eval_probs = oof_probs[oof_mask]
    eval_preds = eval_probs.argmax(axis=1)
    eval_sids = session_ids[oof_mask]
    overall_sess_acc, overall_sess_ok, overall_sess_tot = compute_session_accuracy(
        eval_y, eval_probs, eval_sids
    )

    label_tag = "Out-of-Fold CV" if len(splits) > 1 else "Validation"
    print(f"\n[Supervised] {label_tag} Summary:")
    if len(splits) > 1:
        print(
            f"  Window Accuracy  : {mean_win_acc:.2%} +/- {std_win_acc:.2%} "
            f"(folds: {[round(a * 100, 1) for a in fold_win_accs]})"
        )
        print(
            f"  Session Accuracy : {mean_sess_acc:.2%} +/- {std_sess_acc:.2%} "
            f"({overall_sess_ok}/{overall_sess_tot} recordings correct)"
        )
    else:
        print(f"  Session Accuracy : {overall_sess_acc:.2%} ({overall_sess_ok}/{overall_sess_tot} recordings)")

    print(format_classification_report(eval_y, eval_preds, class_names))

    assert best_state is not None and best_normalizer is not None
    ckpt_file = Path(checkpoint_path)
    ckpt_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "workflow": "supervised",
        "model_state_dict": best_state,
        "in_channels": int(X.shape[1]),
        "embed_dim": tcfg.embed_dim,
        "dropout": tcfg.dropout,
        "class_names": class_names,
        "normalizer": best_normalizer.to_dict(),
        "fetch_config": asdict(fcfg),
        "cv_folds": len(splits),
        "best_fold": best_fold_idx,
        "cv_fold_accs": fold_win_accs,
        "cv_mean_acc": mean_win_acc,
        "cv_std_acc": std_win_acc,
        "cv_session_acc": overall_sess_acc,
        "best_val_acc": best_fold_acc,
    }
    torch.save(payload, ckpt_file)
    print(
        f"[Supervised] Saved best fold (#{best_fold_idx}, val_acc={best_fold_acc:.2%}) "
        f"checkpoint -> {ckpt_file}"
    )

    return {
        "val_acc": mean_win_acc,
        "val_std": std_win_acc,
        "session_acc": overall_sess_acc,
        "fold_accs": fold_win_accs,
        "class_names": class_names,
        "checkpoint": ckpt_file,
    }


def predict_with_supervised_checkpoint(
    checkpoint_path: str | Path,
    rx1_csv: str | Path,
    rx2_csv: str | Path,
) -> dict:
    """Run inference on a pair of RX1 & RX2 CSV files using a saved supervised checkpoint."""
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    ckpt = torch.load(checkpoint_path, map_location=device, weights_only=True)

    fcfg = FetchConfig(**ckpt["fetch_config"])
    normalizer = ChannelNormalizer.from_dict(ckpt["normalizer"])
    class_names: list[str] = ckpt["class_names"]

    s1 = parse_esp32_csi_csv(rx1_csv, fcfg)
    s2 = parse_esp32_csi_csv(rx2_csv, fcfg)
    windows, _ = align_and_window_dual_rx(s1, s2, fcfg)
    X_norm = normalizer.transform(windows)

    model = SupervisedCSICNN(
        in_channels=int(ckpt["in_channels"]),
        num_classes=len(class_names),
        embed_dim=int(ckpt["embed_dim"]),
        dropout=float(ckpt["dropout"]),
    ).to(device)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()

    with torch.no_grad():
        probs = torch.softmax(model(torch.from_numpy(X_norm).to(device)), dim=1).cpu().numpy()

    win_preds = probs.argmax(axis=1)
    mean_probs = probs.mean(axis=0)
    session_idx = int(mean_probs.argmax())

    return {
        "predicted_class": class_names[session_idx],
        "confidence": float(mean_probs[session_idx]),
        "mean_probabilities": {
            name: round(float(p), 4) for name, p in zip(class_names, mean_probs)
        },
        "num_windows": int(len(windows)),
        "window_predictions": [class_names[int(i)] for i in win_preds],
    }
