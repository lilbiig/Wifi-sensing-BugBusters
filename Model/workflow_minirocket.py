"""
Workflow 3: MiniROCKET Multivariate (Dempster, Schmidt, & Webb, KDD 2021)
            + Linear / Classic Classifier (`ridgecv` by default).

Uses the exact same Session-Grouped Stratified K-Fold Cross-Validation as Workflows 1 & 2:
all sliding windows from any CSV recording stay strictly in either train or validation, and
ChannelNormalizer + MiniROCKET quantile biases + classifier are fit strictly inside each
training fold (zero leakage).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import time
import numpy as np
import torch

from classic_classifiers import (
    build_classic_classifier,
    load_classic_classifier,
)
from csi_fetcher import (
    ChannelNormalizer,
    FetchConfig,
    align_and_window_dual_rx,
    load_dual_rx_dataset,
    parse_esp32_csi_csv,
    stratified_group_kfold_splits,
    stratified_group_train_val_split,
)
from minirocket import MiniRocketMultivariate
from workflow_supervised import compute_session_accuracy, format_classification_report


@dataclass(slots=True)
class MiniRocketConfig:
    num_features: int = 9996          # Multiple of 84 (~10,000 PPV features per Dempster et al. 2021)
    max_dilations_per_kernel: int = 32
    classifier_type: str = "ridgecv"  # "ridgecv" (paper default), "ridge", "logreg", "knn", "gnb"
    cv_folds: int = 5                 # >=2: Stratified Group K-Fold; 1: single session-grouped holdout
    val_ratio: float = 0.2            # Only used if cv_folds == 1
    batch_size: int = 256
    seed: int = 42


def run_minirocket_workflow(
    labeled_rx1_dir: str | Path,
    labeled_rx2_dir: str | Path,
    checkpoint_path: str | Path = "checkpoints/minirocket.pt",
    fetch_cfg: FetchConfig | None = None,
    mr_cfg: MiniRocketConfig | None = None,
) -> dict:
    """
    Fetch labeled 2-RX CSI CSVs, run Session-Grouped Stratified K-Fold CV with
    MiniROCKET Multivariate + classic classifier (default `ridgecv`), report
    window & session accuracies, and save the best fold checkpoint.
    """
    fcfg = fetch_cfg or FetchConfig()
    mcfg = mr_cfg or MiniRocketConfig()

    print("[MiniROCKET] Loading labeled 2-RX CSI data...")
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
        "MiniROCKET training requires at least 2 classes of labeled CSI data."
    )

    n_sessions = len(bundle.session_names)
    C, T, S = X.shape[1], X.shape[2], X.shape[3]
    print(
        f"[MiniROCKET] Loaded X={X.shape} (N, C, T, S) -> M={C * S} multivariate channels of length T={T} "
        f"from {n_sessions} sessions across {len(class_names)} classes: {class_names}"
    )

    if mcfg.cv_folds >= 2:
        splits = stratified_group_kfold_splits(
            y, session_ids, n_splits=mcfg.cv_folds, seed=mcfg.seed
        )
        print(
            f"[MiniROCKET] Running {mcfg.cv_folds}-Fold Session-Grouped Stratified CV "
            f"(num_features~={mcfg.num_features}, head={mcfg.classifier_type}, seed={mcfg.seed})"
        )
    else:
        splits = [
            stratified_group_train_val_split(
                y, session_ids, val_ratio=mcfg.val_ratio, seed=mcfg.seed
            )
        ]
        print(
            f"[MiniROCKET] Running single Session-Grouped Stratified holdout "
            f"(val_ratio={mcfg.val_ratio}, head={mcfg.classifier_type}, seed={mcfg.seed})"
        )

    num_classes = len(class_names)
    oof_probs = np.zeros((len(X), num_classes), dtype=np.float32)
    oof_mask = np.zeros(len(X), dtype=bool)
    fold_win_accs: list[float] = []
    fold_sess_accs: list[float] = []

    best_fold_acc = -1.0
    best_fold_idx = 0
    best_artifact: dict | None = None
    t_total = time.perf_counter()

    for fold_idx, (tr_idx, val_idx) in enumerate(splits, start=1):
        t_fold = time.perf_counter()
        val_sids = sorted(set(session_ids[val_idx].tolist()))
        tr_sids = sorted(set(session_ids[tr_idx].tolist()))
        print(
            f"\n  [Fold {fold_idx}/{len(splits)}] "
            f"train={len(tr_idx)} wins ({len(tr_sids)} sessions) | "
            f"val={len(val_idx)} wins ({len(val_sids)} sessions)"
        )
        missing_cls = [
            class_names[c]
            for c in sorted(set(y[val_idx].tolist()))
            if c not in set(y[tr_idx].tolist())
        ]
        if missing_cls:
            print(
                f"  ! Warning: val classes {missing_cls} have 0 training sessions in Fold {fold_idx}."
            )

        # Fit normalizer, MiniROCKET biases, and classifier strictly on train fold
        normalizer = ChannelNormalizer.fit(X[tr_idx])
        X_tr_norm = normalizer.transform(X[tr_idx])
        X_val_norm = normalizer.transform(X[val_idx])

        transformer = MiniRocketMultivariate(
            num_features=mcfg.num_features,
            max_dilations_per_kernel=mcfg.max_dilations_per_kernel,
            seed=mcfg.seed + fold_idx - 1,
            batch_size=mcfg.batch_size,
        )
        F_tr = transformer.fit_transform(X_tr_norm)
        F_val = transformer.transform(X_val_norm)

        clf = build_classic_classifier(mcfg.classifier_type)
        clf.fit(F_tr, y[tr_idx])
        val_probs = clf.predict_proba(F_val)
        val_preds = val_probs.argmax(axis=1)

        win_acc = float((val_preds == y[val_idx]).mean())
        sess_acc, sess_ok, sess_tot = compute_session_accuracy(
            y[val_idx], val_probs, session_ids[val_idx]
        )
        elapsed = time.perf_counter() - t_fold

        extra = f" | alpha={getattr(clf, 'alpha', None):.3g}" if hasattr(clf, "alpha") else ""
        print(
            f"  -> Fold {fold_idx}/{len(splits)} result: "
            f"window_acc={win_acc:.2%} | session_acc={sess_acc:.2%} ({sess_ok}/{sess_tot} sessions) "
            f"| feats={F_tr.shape[1]}{extra} | {elapsed:.2f}s"
        )

        oof_probs[val_idx] = val_probs
        oof_mask[val_idx] = True
        fold_win_accs.append(win_acc)
        fold_sess_accs.append(sess_acc)

        if win_acc >= best_fold_acc:
            best_fold_acc = win_acc
            best_fold_idx = fold_idx
            best_artifact = {
                "normalizer": normalizer.to_dict(),
                "minirocket": transformer.state_dict(),
                "classifier_state": clf.state_dict(),
                "classifier_type": mcfg.classifier_type,
            }

    mean_win_acc = float(np.mean(fold_win_accs))
    std_win_acc = float(np.std(fold_win_accs))
    mean_sess_acc = float(np.mean(fold_sess_accs))
    std_sess_acc = float(np.std(fold_sess_accs))

    eval_y = y[oof_mask]
    eval_probs = oof_probs[oof_mask]
    eval_preds = eval_probs.argmax(axis=1)
    overall_sess_acc, total_sess_ok, total_sess_n = compute_session_accuracy(
        eval_y, eval_probs, session_ids[oof_mask]
    )

    total_time = time.perf_counter() - t_total
    print(f"\n[MiniROCKET] Out-of-Fold CV Summary (total={total_time:.2f}s):")
    print(
        f"  Window Accuracy  : {mean_win_acc:.2%} +/- {std_win_acc:.2%} "
        f"(folds: {[round(a * 100, 1) for a in fold_win_accs]})"
    )
    print(
        f"  Session Accuracy : {mean_sess_acc:.2%} +/- {std_sess_acc:.2%} "
        f"({total_sess_ok}/{total_sess_n} recordings correct)"
    )
    print(format_classification_report(eval_y, eval_preds, class_names))

    assert best_artifact is not None
    ckpt_file = Path(checkpoint_path)
    ckpt_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "workflow": "minirocket",
        "class_names": class_names,
        "fetch_config": asdict(fcfg),
        "cv_folds": len(splits),
        "best_fold": best_fold_idx,
        "cv_fold_accs": fold_win_accs,
        "cv_mean_acc": mean_win_acc,
        "cv_std_acc": std_win_acc,
        "cv_session_acc": overall_sess_acc,
        **best_artifact,
    }
    torch.save(payload, ckpt_file)
    print(
        f"[MiniROCKET] Saved best fold (#{best_fold_idx}, val_acc={best_fold_acc:.2%}) "
        f"checkpoint -> {ckpt_file}"
    )

    return {
        "val_acc": mean_win_acc,
        "val_std": std_win_acc,
        "session_acc": overall_sess_acc,
        "fold_accs": fold_win_accs,
        "classifier_type": mcfg.classifier_type,
        "class_names": class_names,
        "checkpoint": ckpt_file,
    }


def predict_with_minirocket_checkpoint(
    checkpoint_path: str | Path,
    rx1_csv: str | Path,
    rx2_csv: str | Path,
) -> dict:
    """Run inference on an RX1 & RX2 CSV pair using a saved MiniROCKET checkpoint."""
    ckpt = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    fcfg = FetchConfig(**ckpt["fetch_config"])
    normalizer = ChannelNormalizer.from_dict(ckpt["normalizer"])
    transformer = MiniRocketMultivariate.from_state_dict(ckpt["minirocket"])
    clf = load_classic_classifier(ckpt["classifier_state"])
    class_names: list[str] = ckpt["class_names"]

    s1 = parse_esp32_csi_csv(rx1_csv, fcfg)
    s2 = parse_esp32_csi_csv(rx2_csv, fcfg)
    windows, _ = align_and_window_dual_rx(s1, s2, fcfg)
    X_norm = normalizer.transform(windows)

    feats = transformer.transform(X_norm)
    probs = clf.predict_proba(feats)
    win_preds = probs.argmax(axis=1)
    mean_probs = probs.mean(axis=0)
    session_idx = int(mean_probs.argmax())

    return {
        "classifier_head": ckpt["classifier_type"],
        "predicted_class": class_names[session_idx],
        "confidence": float(mean_probs[session_idx]),
        "mean_probabilities": {
            name: round(float(p), 4) for name, p in zip(class_names, mean_probs)
        },
        "num_windows": int(len(windows)),
        "window_predictions": [class_names[int(i)] for i in win_preds],
    }
