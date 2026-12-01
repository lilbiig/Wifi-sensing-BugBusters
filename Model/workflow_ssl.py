"""
Workflow 2: Self-Supervised Learning (SimCLR Contrastive Pretraining) on Raw 1TX-2RX CSI Data
            + Downstream Classic ML Classifier (`knn`, `logreg`, `ridge`, `gnb`).

Uses Session-Grouped Stratified K-Fold Cross-Validation so windows from the same CSV
recording never cross between train and validation folds.
Supports two leakage-free pretraining modes:
  - Default (`raw_only_pretrain=False`): strict per-fold SSL pretraining on
    `raw_unlabeled + train_fold_sessions` (validation sessions are strictly excluded).
  - Fast raw-only (`raw_only_pretrain=True`): pretrain SSL once exclusively on separate
    `raw_unlabeled` captures, then evaluate classic classifiers with K-fold CV on `labeled`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import numpy as np
import torch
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
    UnlabeledCSIDataset,
    align_and_window_dual_rx,
    load_dual_rx_dataset,
    parse_esp32_csi_csv,
    stratified_group_kfold_splits,
    stratified_group_train_val_split,
)
from models import CSIAugmentor, CSIEncoder, SimCLRCSIModel, nt_xent_loss
from workflow_supervised import compute_session_accuracy, format_classification_report


@dataclass(slots=True)
class SSLConfig:
    ssl_epochs: int = 25
    batch_size: int = 32
    lr: float = 1.5e-3
    weight_decay: float = 1e-4
    temperature: float = 0.2
    embed_dim: int = 128
    proj_dim: int = 64
    classifier_type: str = "auto"   # "auto" benchmarks all & picks best CV mean, or "knn"/"logreg"/"ridge"/"gnb"
    cv_folds: int = 5               # >=2: Stratified Group K-Fold; 1: single session-grouped holdout
    val_ratio: float = 0.2          # Only used if cv_folds == 1
    raw_only_pretrain: bool = False # If True, pretrain once on raw/ only (zero overlap with labeled/)
    seed: int = 42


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
        xb = torch.from_numpy(X_norm[start : start + batch_size]).to(device)
        emb = encoder(xb).cpu().numpy()
        chunks.append(emb)
    return np.concatenate(chunks, axis=0)


def _pretrain_ssl_encoder(
    X_ssl_raw: np.ndarray,
    scfg: SSLConfig,
    device: torch.device,
    seed: int,
    verbose: bool = True,
) -> tuple[CSIEncoder, ChannelNormalizer, float]:
    """Fit normalizer and pretrain a frozen `CSIEncoder` via SimCLR on `X_ssl_raw`."""
    torch.manual_seed(seed)
    np.random.seed(seed)

    normalizer = ChannelNormalizer.fit(X_ssl_raw)
    X_ssl_norm = normalizer.transform(X_ssl_raw)

    ssl_loader = DataLoader(
        UnlabeledCSIDataset(X_ssl_norm),
        batch_size=min(scfg.batch_size, len(X_ssl_norm)),
        shuffle=True,
        drop_last=len(X_ssl_norm) > scfg.batch_size,
    )

    ssl_model = SimCLRCSIModel(
        in_channels=int(X_ssl_norm.shape[1]),
        embed_dim=scfg.embed_dim,
        proj_dim=scfg.proj_dim,
    ).to(device)
    augmentor = CSIAugmentor()

    optimizer = torch.optim.AdamW(
        ssl_model.parameters(), lr=scfg.lr, weight_decay=scfg.weight_decay
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=scfg.ssl_epochs)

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
            loss = nt_xent_loss(z1, z2, temperature=scfg.temperature)
            loss.backward()
            optimizer.step()

            running_loss += float(loss.item()) * xb.size(0)
            seen += xb.size(0)

        scheduler.step()
        final_loss = running_loss / max(seen, 1)
        if verbose and (epoch == 1 or epoch % 5 == 0 or epoch == scfg.ssl_epochs):
            print(f"    SSL Epoch {epoch:02d}/{scfg.ssl_epochs:02d} | nt_xent_loss={final_loss:.4f}")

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
    """
    Run Session-Grouped Stratified K-Fold CV for Self-Supervised CSI pretraining
    + downstream classic ML classifier evaluation.
    """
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

    # Optionally load separate raw unlabeled sessions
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
            f"(seed={scfg.seed}; mode={'raw_only' if scfg.raw_only_pretrain else 'strict_per_fold'})"
        )
    else:
        splits = [
            stratified_group_train_val_split(
                y_lbl, session_ids, val_ratio=scfg.val_ratio, seed=scfg.seed
            )
        ]
        print(
            f"[SSL] Running single Session-Grouped Stratified holdout "
            f"(val_ratio={scfg.val_ratio}, seed={scfg.seed})"
        )

    candidates = (
        list(CLASSIC_REGISTRY.keys())
        if scfg.classifier_type.lower() == "auto"
        else [scfg.classifier_type.lower()]
    )
    num_classes = len(class_names)

    # Track per-classifier OOF probabilities, per-fold window/session accuracies, and best fold artifacts
    oof_probs_by_clf: dict[str, np.ndarray] = {
        name: np.zeros((len(X_lbl), num_classes), dtype=np.float32) for name in candidates
    }
    oof_mask = np.zeros(len(X_lbl), dtype=bool)
    fold_win_accs: dict[str, list[float]] = {name: [] for name in candidates}
    fold_sess_accs: dict[str, list[float]] = {name: [] for name in candidates}
    best_artifact_by_clf: dict[str, dict] = {}

    # If raw_only_pretrain=True, pretrain encoder once on completely disjoint raw/ corpus
    shared_encoder: CSIEncoder | None = None
    shared_normalizer: ChannelNormalizer | None = None
    shared_Z_all: np.ndarray | None = None

    if scfg.raw_only_pretrain:
        assert X_raw is not None
        print(
            f"\n[SSL] Pretraining SimCLR encoder ONCE exclusively on raw/ corpus "
            f"{X_raw.shape} ({scfg.ssl_epochs} epochs)..."
        )
        shared_encoder, shared_normalizer, final_loss = _pretrain_ssl_encoder(
            X_raw, scfg, device, seed=scfg.seed, verbose=True
        )
        shared_Z_all = extract_embeddings(
            shared_encoder, shared_normalizer.transform(X_lbl), device
        )
        print(f"[SSL] Extracted frozen embeddings for all labeled windows: {shared_Z_all.shape}")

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
            # Strict per-fold SSL corpus: raw/ + train-fold sessions ONLY (never val_idx!)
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
                f"    Pretrained fold SimCLR on {len(X_ssl_fold)} unlabeled wins "
                f"(final nt_xent_loss={final_loss:.4f})"
            )
            Z_tr = extract_embeddings(encoder, normalizer.transform(X_lbl[tr_idx]), device)
            Z_val = extract_embeddings(encoder, normalizer.transform(X_lbl[val_idx]), device)

        oof_mask[val_idx] = True
        fold_summary_parts: list[str] = []
        encoder_cpu_state = {k: v.detach().cpu().clone() for k, v in encoder.state_dict().items()}

        for name in candidates:
            clf: ClassicClassifier = build_classic_classifier(name)
            clf.fit(Z_tr, y_lbl[tr_idx])
            val_probs = clf.predict_proba(Z_val)
            val_preds = val_probs.argmax(axis=1)
            win_acc = float((val_preds == y_lbl[val_idx]).mean())
            sess_acc, _, _ = compute_session_accuracy(y_lbl[val_idx], val_probs, session_ids[val_idx])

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

    # Select winning classic classifier by mean CV window accuracy (tie-break: session acc)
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
    """Run inference on RX1 & RX2 CSVs using the frozen SSL encoder + classic classifier."""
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

    clf = load_classic_classifier(ckpt["classic_classifier"])
    probs = clf.predict_proba(Z)
    win_preds = probs.argmax(axis=1)
    mean_probs = probs.mean(axis=0)
    session_idx = int(mean_probs.argmax())

    return {
        "classifier_head": clf.name,
        "predicted_class": class_names[session_idx],
        "confidence": float(mean_probs[session_idx]),
        "mean_probabilities": {
            name: round(float(p), 4) for name, p in zip(class_names, mean_probs)
        },
        "num_windows": int(len(windows)),
        "window_predictions": [class_names[int(i)] for i in win_preds],
    }
