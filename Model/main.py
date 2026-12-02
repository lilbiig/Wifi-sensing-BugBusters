"""
Main CLI Application (Python 3.14.7) for 2-RX ESP32 Wi-Fi CSI Sensing.

Provides:
  - `prepare-custom`: Adapt custom workshop CSVs (`*_rx1.csv` / `*_rx2.csv`) into `Model/data`
  - `prepare-shd`   : Adapt real measured SHD-HAR RAW CSVs (`front` + `side`) into `Model/data`
  - `generate-demo` : Generate realistic synthetic 1TX-2RX ESP32-CSI-Tool CSV datasets
  - `inspect`       : Parse & inspect paired RX1/RX2 CSV streams and window shapes
  - `supervised`    : Workflow 1 — Train End-to-End Small 2D CNN Classifier
  - `ssl`           : Workflow 2 — Self-Supervised Pretraining on Raw CSI + Classic Classifier
  - `minirocket`    : Workflow 3 — MiniROCKET Multivariate + RidgeCV Classifier
  - `transfer`      : Workflow 4 — Transfer Learning / Fine-Tuning from a pretrained basis checkpoint
  - `both`          : Run Supervised & SSL workflows back-to-back and compare validation accuracy
  - `predict`       : Classify a pair of RX1 & RX2 CSV files using any saved checkpoint
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import torch

MODEL_DIR = Path(__file__).resolve().parent
if str(MODEL_DIR) not in sys.path:
    sys.path.insert(0, str(MODEL_DIR))

from csi_fetcher import (  # noqa: E402
    FetchConfig,
    discover_dual_rx_pairs,
    load_dual_rx_dataset,
    parse_esp32_csi_csv,
)
from custom_data import prepare_custom_dataset  # noqa: E402
from demo_data import generate_demo_dataset  # noqa: E402
from shd_har_data import prepare_shd_har_dataset  # noqa: E402
from workflow_minirocket import (  # noqa: E402
    MiniRocketConfig,
    predict_with_minirocket_checkpoint,
    run_minirocket_workflow,
)
from workflow_ssl import (  # noqa: E402
    SHDSSLBenchmarkConfig,
    SSLConfig,
    predict_with_ssl_checkpoint,
    run_shd_ssl_fewshot_experiment,
    run_ssl_workflow,
)
from workflow_supervised import (  # noqa: E402
    SupervisedConfig,
    predict_with_supervised_checkpoint,
    run_supervised_workflow,
)
from workflow_transfer import (  # noqa: E402
    TransferConfig,
    predict_with_transfer_checkpoint,
    run_transfer_workflow,
)


def _add_fetch_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tx-mac", type=str, default=None, help="Optional TX ESP32 MAC filter")
    p.add_argument("--resample-hz", type=float, default=50.0, help="Uniform sync grid rate (Hz)")
    p.add_argument("--window-size", type=int, default=64, help="Packets/steps per CSI window")
    p.add_argument("--window-stride", type=int, default=32, help="Sliding window step size")
    p.add_argument(
        "--amp-only",
        action="store_true",
        help="Use amplitude only (2 channels: RX1+RX2) instead of amplitude+sanitized phase (4 channels)",
    )
    p.add_argument(
        "--lltf52-only",
        action="store_true",
        help="Extract only the 52 LLTF subcarriers even from 384-byte 40MHz HT captures",
    )
    p.add_argument(
        "--max-sessions-per-class",
        type=int,
        default=None,
        help="Optional cap on loaded sessions per class (useful when pointing directly at 12,000+ raw CSVs)",
    )


def _build_fetch_cfg(args: argparse.Namespace) -> FetchConfig:
    return FetchConfig(
        tx_mac=args.tx_mac,
        resample_hz=args.resample_hz,
        window_size=args.window_size,
        window_stride=args.window_stride,
        include_phase=not args.amp_only,
        lltf52_only=args.lltf52_only,
        max_sessions_per_class=args.max_sessions_per_class,
    )


def cmd_prepare_custom(args: argparse.Namespace) -> None:
    prepare_custom_dataset(
        source_dirs=args.source_dir,
        out_dir=args.data_dir,
        classes=args.classes,
        label_source=args.label_source,
        tx_mac=args.tx_mac,
        unify_mac=args.unify_mac,
        raw_per_class=args.raw_per_class,
        min_duration_sec=args.min_duration_sec,
        chunk_sec=args.chunk_sec,
        seed=args.seed,
    )


def cmd_prepare_shd(args: argparse.Namespace) -> None:
    prepare_shd_har_dataset(
        shd_root=args.shd_root,
        out_dir=args.data_dir,
        classes=args.classes,
        labeled_per_class=args.labeled_per_class,
        raw_per_class=args.raw_per_class,
        min_duration_sec=args.min_duration_sec,
        mode=args.mode,
        seed=args.seed,
    )


def cmd_generate_demo(args: argparse.Namespace) -> None:
    generate_demo_dataset(
        base_dir=args.data_dir,
        sessions_per_class=args.sessions_per_class,
        raw_sessions=args.raw_sessions,
        duration_sec=args.duration_sec,
    )


def cmd_inspect(args: argparse.Namespace) -> None:
    fcfg = _build_fetch_cfg(args)
    pairs = discover_dual_rx_pairs(args.rx1_dir, args.rx2_dir)
    print(f"Found {len(pairs)} matched (RX1, RX2) CSV session pairs:")

    shown = 0
    for p1, p2, lbl in pairs:
        if shown >= 8:
            break
        try:
            s1 = parse_esp32_csi_csv(p1, fcfg)
            s2 = parse_esp32_csi_csv(p2, fcfg)
        except ValueError:
            continue
        dur1 = float(s1.timestamps_sec.max() - s1.timestamps_sec.min())
        dur2 = float(s2.timestamps_sec.max() - s2.timestamps_sec.min())
        sync_mode = "real_timestamp" if (s1.real_time_valid and s2.real_time_valid) else "relative_local"
        print(
            f"  - [{lbl or 'unlabeled':<10}] "
            f"RX1={p1.name} ({len(s1.rssi)} pkts, {dur1:.1f}s) | "
            f"RX2={p2.name} ({len(s2.rssi)} pkts, {dur2:.1f}s) | "
            f"subcarriers={s1.amplitude.shape[1]} | sync={sync_mode} | TX={sorted(s1.macs)}/{sorted(s2.macs)}"
        )
        shown += 1
    if len(pairs) > shown:
        print(f"  ... ({len(pairs) - shown} more pairs)")

    bundle = load_dual_rx_dataset(args.rx1_dir, args.rx2_dir, config=fcfg, require_labels=False)
    print(
        f"\nWindowed Tensor Shape: X={bundle.X.shape} "
        f"(N_windows, Channels, Time, Subcarriers) across {len(bundle.session_names)} sessions"
    )
    if bundle.y is not None and bundle.class_names:
        win_counts = {cls: int((bundle.y == i).sum()) for i, cls in enumerate(bundle.class_names)}
        sess_counts = {
            cls: len(set(bundle.session_ids[bundle.y == i].tolist()))
            for i, cls in enumerate(bundle.class_names)
        }
        print(f"Window Distribution:   {win_counts}")
        print(f"Session Distribution:  {sess_counts}")
    else:
        print("Labels:                Unlabeled / Raw dataset")


def cmd_supervised(args: argparse.Namespace) -> None:
    fcfg = _build_fetch_cfg(args)
    tcfg = SupervisedConfig(
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        embed_dim=args.embed_dim,
        cv_folds=args.cv_folds,
        seed=args.seed,
    )
    run_supervised_workflow(
        labeled_rx1_dir=args.rx1_dir,
        labeled_rx2_dir=args.rx2_dir,
        checkpoint_path=args.checkpoint,
        fetch_cfg=fcfg,
        train_cfg=tcfg,
    )


def cmd_ssl(args: argparse.Namespace) -> None:
    fcfg = _build_fetch_cfg(args)
    if args.folder_cv:
        scfg = SSLConfig(
            ssl_method=args.ssl_method,
            norm_mode=args.norm_mode,
            ssl_epochs=args.ssl_epochs,
            batch_size=args.batch_size,
            lr=args.lr,
            embed_dim=args.embed_dim,
            classifier_type=args.classifier if args.classifier != "linear" else "logreg",
            cv_folds=args.cv_folds,
            raw_only_pretrain=args.ssl_raw_only,
            seed=args.seed,
        )
        run_ssl_workflow(
            labeled_rx1_dir=args.rx1_dir,
            labeled_rx2_dir=args.rx2_dir,
            raw_rx1_dir=args.raw_rx1_dir,
            raw_rx2_dir=args.raw_rx2_dir,
            checkpoint_path=args.checkpoint,
            fetch_cfg=fcfg,
            ssl_cfg=scfg,
        )
        return

    bcfg = SHDSSLBenchmarkConfig(
        part=args.part,
        ssl_method=args.ssl_method,
        norm_mode=args.norm_mode,
        ssl_sessions_per_class=args.ssl_sessions_per_class,
        test_sessions_per_class=args.test_sessions_per_class,
        ssl_epochs=args.ssl_epochs,
        ssl_batch_size=args.batch_size,
        ssl_lr=args.lr,
        embed_dim=args.embed_dim,
        head_type=args.classifier,
        shots_list=list(args.shots),
        shot_unit=args.shot_unit,
        repeats=args.repeats,
        fs_epochs=args.fs_epochs,
        fs_lr=args.fs_lr,
        include_scratch_cnn=not args.no_scratch_cnn,
        num_workers=args.num_workers,
        seed=args.seed,
    )
    run_shd_ssl_fewshot_experiment(
        shd_root=args.shd_root,
        basis_ckpt_path=args.basis,
        ssl_encoder_ckpt=args.ssl_encoder_ckpt,
        out_checkpoint_path=args.checkpoint,
        out_report_path=args.out_json,
        cache_root=args.cache_dir,
        fetch_cfg=fcfg,
        bench_cfg=bcfg,
    )


def cmd_both(args: argparse.Namespace) -> None:
    data_root = Path(args.data_dir)
    labeled_rx1 = data_root / "labeled" / "rx1"
    labeled_rx2 = data_root / "labeled" / "rx2"
    raw_rx1 = data_root / "raw" / "rx1"
    raw_rx2 = data_root / "raw" / "rx2"
    default_shd = MODEL_DIR / "SHD-HAR-Dataset-main"

    if not labeled_rx1.exists() or not labeled_rx2.exists():
        if (default_shd / "raw" / "front").exists():
            print(f"[Setup] Preparing real measured SHD-HAR dataset into '{data_root}'...\n")
            prepare_shd_har_dataset(shd_root=default_shd, out_dir=data_root, seed=args.seed)
        else:
            print(f"[Setup] No dataset found at '{data_root}'; generating synthetic 1TX-2RX demo CSVs...\n")
            generate_demo_dataset(base_dir=data_root)
        print()

    fcfg = _build_fetch_cfg(args)
    ckpt_dir = Path(args.checkpoint_dir)

    print("=" * 72)
    print(f"WORKFLOW 1: Supervised End-to-End Small 2D CNN ({args.cv_folds}-Fold Session CV)")
    print("=" * 72)
    sup_res = run_supervised_workflow(
        labeled_rx1_dir=labeled_rx1,
        labeled_rx2_dir=labeled_rx2,
        checkpoint_path=ckpt_dir / "supervised_cnn.pt",
        fetch_cfg=fcfg,
        train_cfg=SupervisedConfig(
            epochs=args.epochs,
            cv_folds=args.cv_folds,
            seed=args.seed,
        ),
    )

    print("\n" + "=" * 72)
    print(f"WORKFLOW 2: Self-Supervised SimCLR + Classic Classifier ({args.cv_folds}-Fold Session CV)")
    print("=" * 72)
    ssl_res = run_ssl_workflow(
        labeled_rx1_dir=labeled_rx1,
        labeled_rx2_dir=labeled_rx2,
        raw_rx1_dir=raw_rx1,
        raw_rx2_dir=raw_rx2,
        checkpoint_path=ckpt_dir / "ssl_classic.pt",
        fetch_cfg=fcfg,
        ssl_cfg=SSLConfig(
            ssl_epochs=args.ssl_epochs,
            classifier_type=args.classifier,
            cv_folds=args.cv_folds,
            raw_only_pretrain=args.ssl_raw_only,
            seed=args.seed,
        ),
    )

    print("\n" + "=" * 72)
    print(f"SUMMARY COMPARISON ({args.cv_folds}-Fold Session-Grouped Stratified CV)")
    print("=" * 72)
    print(
        f"  1. Supervised Small CNN               : "
        f"win_acc = {sup_res['val_acc']:.2%} +/- {sup_res['val_std']:.2%} | "
        f"session_acc = {sup_res['session_acc']:.2%}"
    )
    print(
        f"  2. Self-Supervised + Classic ({ssl_res['selected_classifier']:<6}) : "
        f"win_acc = {ssl_res['val_acc']:.2%} +/- {ssl_res['val_std']:.2%} | "
        f"session_acc = {ssl_res['session_acc']:.2%}"
    )


def cmd_minirocket(args: argparse.Namespace) -> None:
    fcfg = _build_fetch_cfg(args)
    mcfg = MiniRocketConfig(
        num_features=args.num_features,
        max_dilations_per_kernel=args.max_dilations,
        classifier_type=args.classifier,
        cv_folds=args.cv_folds,
        batch_size=args.batch_size,
        seed=args.seed,
    )
    run_minirocket_workflow(
        labeled_rx1_dir=args.rx1_dir,
        labeled_rx2_dir=args.rx2_dir,
        checkpoint_path=args.checkpoint,
        fetch_cfg=fcfg,
        mr_cfg=mcfg,
    )


def cmd_transfer(args: argparse.Namespace) -> None:
    basis_path: Path = args.basis
    if not basis_path.exists():
        # Convenience fallback: check Model/supervised_cnn_BASIS.pt and Model/checkpoints/supervised_cnn_BASIS.pt
        for candidate in [
            MODEL_DIR / basis_path.name,
            MODEL_DIR / "checkpoints" / basis_path.name,
        ]:
            if candidate.exists():
                basis_path = candidate
                break

    fcfg = _build_fetch_cfg(args)
    tcfg = TransferConfig(
        mode=args.mode,
        head=args.head,
        norm_mode=args.norm_mode,
        resize_subcarriers=args.resize_subcarriers,
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        backbone_lr_scale=args.backbone_lr_scale,
        cv_folds=args.cv_folds,
        seed=args.seed,
    )
    run_transfer_workflow(
        basis_checkpoint=basis_path,
        labeled_rx1_dir=args.rx1_dir,
        labeled_rx2_dir=args.rx2_dir,
        checkpoint_path=args.checkpoint,
        fetch_cfg=fcfg,
        transfer_cfg=tcfg,
    )


def cmd_predict(args: argparse.Namespace) -> None:
    ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    wf = ckpt.get("workflow", "supervised")
    if wf == "supervised":
        result = predict_with_supervised_checkpoint(args.checkpoint, args.rx1_csv, args.rx2_csv)
    elif wf in {"ssl_classic", "ssl_linear"}:
        result = predict_with_ssl_checkpoint(args.checkpoint, args.rx1_csv, args.rx2_csv)
    elif wf == "minirocket":
        result = predict_with_minirocket_checkpoint(args.checkpoint, args.rx1_csv, args.rx2_csv)
    elif wf in {"transfer_cnn", "transfer_classic"}:
        result = predict_with_transfer_checkpoint(args.checkpoint, args.rx1_csv, args.rx2_csv)
    else:
        raise ValueError(f"Unknown checkpoint workflow type: {wf}")

    print(f"Prediction ({wf}):")
    print(json.dumps(result, indent=2))


def build_parser() -> argparse.ArgumentParser:
    default_data = MODEL_DIR / "data"
    default_ckpts = MODEL_DIR / "checkpoints"
    default_shd = MODEL_DIR / "SHD-HAR-Dataset-main"
    default_custom = MODEL_DIR / "20261201_1318"
    default_basis = (
        MODEL_DIR / "supervised_cnn_BASIS.pt"
        if (MODEL_DIR / "supervised_cnn_BASIS.pt").exists()
        else default_ckpts / "supervised_cnn_BASIS.pt"
    )

    parser = argparse.ArgumentParser(
        description="2-RX ESP32 Wi-Fi CSI Fetcher & Multi-Workflow Trainer"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 0a. prepare-custom
    p_cust = sub.add_parser(
        "prepare-custom",
        help="Adapt custom workshop CSVs (e.g. Model/20261201_1318 with *_rx1.csv / *_rx2.csv) into Model/data",
    )
    p_cust.add_argument(
        "--source-dir",
        type=Path,
        nargs="+",
        default=[default_custom],
        help="One or more custom capture folders containing *_rx1.csv / *_rx2.csv pairs",
    )
    p_cust.add_argument("--data-dir", type=Path, default=default_data)
    p_cust.add_argument("--classes", nargs="+", default=None, help="Optional subset of classes")
    p_cust.add_argument(
        "--label-source",
        choices=["csv", "folder"],
        default="csv",
        help="Read class names from CSV `label` column (default) or parent folder name",
    )
    p_cust.add_argument(
        "--tx-mac",
        type=str,
        default="all",
        help="'all' (default) keeps all MAC packets; 'auto' filters to shared MAC; or pass explicit MAC",
    )
    p_cust.add_argument(
        "--unify-mac",
        type=str,
        default="auto",
        help="Assign all packets to one MAC ('auto' uses primary shared MAC; 'none' keeps originals)",
    )
    p_cust.add_argument("--raw-per-class", type=int, default=0)
    p_cust.add_argument("--min-duration-sec", type=float, default=1.35)
    p_cust.add_argument(
        "--chunk-sec",
        type=float,
        default=0.0,
        help="Optional >0 duration (s) to split long recordings into contiguous sub-clips for CV tests",
    )
    p_cust.add_argument("--seed", type=int, default=42)
    p_cust.set_defaults(func=cmd_prepare_custom)

    # 0b. prepare-shd
    p_shd = sub.add_parser(
        "prepare-shd",
        help="Adapt real measured SHD-HAR RAW CSVs (front=RX1, side=RX2) into Model/data",
    )
    p_shd.add_argument("--shd-root", type=Path, default=default_shd)
    p_shd.add_argument("--data-dir", type=Path, default=default_data)
    p_shd.add_argument(
        "--classes",
        nargs="+",
        default=None,
        help="Optional subset of SHD-HAR activities (default: all 10 activities)",
    )
    p_shd.add_argument(
        "--labeled-per-class",
        type=int,
        default=15,
        help="Number of paired sessions per class for data/labeled/ (<=0 uses all remaining)",
    )
    p_shd.add_argument(
        "--raw-per-class",
        type=int,
        default=15,
        help="Number of disjoint paired sessions per class for unlabeled data/raw/ SSL pool",
    )
    p_shd.add_argument("--min-duration-sec", type=float, default=1.5)
    p_shd.add_argument(
        "--mode",
        choices=["convert", "link"],
        default="convert",
        help="'convert' writes canonical 26-col ESP32-CSI-Tool CSVs; 'link' hardlinks 25-col RAW CSVs (0 extra disk)",
    )
    p_shd.add_argument("--seed", type=int, default=42)
    p_shd.set_defaults(func=cmd_prepare_shd)

    # 1. generate-demo
    p_demo = sub.add_parser("generate-demo", help="Generate synthetic 1TX-2RX ESP32-CSI-Tool CSVs")
    p_demo.add_argument("--data-dir", type=Path, default=default_data)
    p_demo.add_argument("--sessions-per-class", type=int, default=5)
    p_demo.add_argument("--raw-sessions", type=int, default=8)
    p_demo.add_argument("--duration-sec", type=float, default=6.0)
    p_demo.set_defaults(func=cmd_generate_demo)

    # 2. inspect
    p_insp = sub.add_parser("inspect", help="Fetch & inspect paired RX1/RX2 CSV files")
    p_insp.add_argument("--rx1-dir", type=Path, default=default_data / "labeled" / "rx1")
    p_insp.add_argument("--rx2-dir", type=Path, default=default_data / "labeled" / "rx2")
    _add_fetch_args(p_insp)
    p_insp.set_defaults(func=cmd_inspect)

    # 3. supervised
    p_sup = sub.add_parser("supervised", help="Workflow 1: Train Supervised Small CNN (Session-Grouped CV)")
    p_sup.add_argument("--rx1-dir", type=Path, default=default_data / "labeled" / "rx1")
    p_sup.add_argument("--rx2-dir", type=Path, default=default_data / "labeled" / "rx2")
    p_sup.add_argument("--checkpoint", type=Path, default=default_ckpts / "supervised_cnn.pt")
    p_sup.add_argument("--epochs", type=int, default=25)
    p_sup.add_argument("--batch-size", type=int, default=32)
    p_sup.add_argument("--lr", type=float, default=1e-3)
    p_sup.add_argument("--embed-dim", type=int, default=128)
    p_sup.add_argument(
        "--cv-folds",
        type=int,
        default=5,
        help="Session-grouped stratified K-fold CV splits (set 1 for single session-grouped holdout)",
    )
    p_sup.add_argument("--seed", type=int, default=42)
    _add_fetch_args(p_sup)
    p_sup.set_defaults(func=cmd_supervised)

    # 4. ssl (2-part SHD-HAR SSL + Few-Shot Labeled Head vs supervised_cnn_BASIS.pt, arXiv:2506.12052 Alg. 1)
    p_ssl = sub.add_parser(
        "ssl",
        help="Workflow 2: Part 1 Unlabeled SSL on raw SHD-HAR + Part 2 Few-Shot Labeled Head vs supervised_cnn_BASIS.pt",
    )
    p_ssl.add_argument("--shd-root", type=Path, default=default_shd, help="Path to SHD-HAR-Dataset-main")
    p_ssl.add_argument("--basis", type=Path, default=default_basis, help="Main supervised reference checkpoint")
    p_ssl.add_argument(
        "--part",
        type=str,
        default="both",
        choices=["both", "1", "2"],
        help="'1': Part 1 unlabeled SSL pretraining only; '2': Part 2 few-shot head & eval only; 'both': run 1 then 2",
    )
    p_ssl.add_argument(
        "--ssl-method",
        type=str,
        default="vicreg",
        choices=["simclr", "vicreg", "barlow_twins"],
        help="Self-supervised objective from arXiv:2506.12052 Algorithm 1 (default: vicreg)",
    )
    p_ssl.add_argument(
        "--norm-mode",
        type=str,
        default="window_demean",
        choices=["window_demean", "global"],
        help="'window_demean' (default: removes static session DC offset) or 'global'",
    )
    p_ssl.add_argument(
        "--ssl-sessions-per-class",
        type=int,
        default=0,
        help="<=0 (default): use ENTIRE non-test raw SHD-HAR dataset (~11,790 pairs); >0: cap sessions/class",
    )
    p_ssl.add_argument(
        "--test-sessions-per-class",
        type=int,
        default=30,
        help="Held-out unseen test recordings/class (default: 30 -> 300 recordings, disjoint from BASIS & SSL)",
    )
    p_ssl.add_argument("--ssl-epochs", type=int, default=30, help="Part 1 SSL pretraining epochs (E_ssl)")
    p_ssl.add_argument("--batch-size", type=int, default=64, help="Part 1 SSL mini-batch size")
    p_ssl.add_argument("--lr", type=float, default=1e-3, help="Part 1 SSL learning rate (alpha_ssl)")
    p_ssl.add_argument("--embed-dim", type=int, default=128)
    p_ssl.add_argument(
        "--classifier",
        type=str,
        default="linear",
        choices=["linear", "auto", "ridgecv", "logreg", "knn", "ridge", "gnb"],
        help="Part 2 classifier head ('linear' = Alg. 1 default; 'auto' benchmarks linear+ridgecv+logreg+knn)",
    )
    p_ssl.add_argument(
        "--shots",
        type=int,
        nargs="+",
        default=[1, 5, 10, 25],
        help="Part 2 few-shot labeled budgets per class to evaluate (e.g. --shots 1 5 10 25)",
    )
    p_ssl.add_argument(
        "--shot-unit",
        type=str,
        default="session",
        choices=["session", "window"],
        help="'session' (default: k labeled recordings/class) or 'window' (n windows/class, Alg. 1 line 29)",
    )
    p_ssl.add_argument("--repeats", type=int, default=5, help="Random few-shot draws per budget for mean +/- std")
    p_ssl.add_argument("--fs-epochs", type=int, default=100, help="Part 2 linear head epochs (Alg. 1 E_fs=100)")
    p_ssl.add_argument("--fs-lr", type=float, default=1e-3, help="Part 2 linear head learning rate (alpha_fs)")
    p_ssl.add_argument(
        "--no-scratch-cnn",
        action="store_true",
        help="Skip the small-data Supervised CNN from-scratch control during Part 2",
    )
    p_ssl.add_argument("--num-workers", type=int, default=4, help="Parallel CSV parser processes for SHD-HAR cache")
    p_ssl.add_argument("--cache-dir", type=Path, default=default_ckpts, help="Directory for float16 SHD-HAR memmap cache")
    p_ssl.add_argument(
        "--ssl-encoder-ckpt",
        type=Path,
        default=default_ckpts / "ssl_shd_encoder.pt",
        help="Checkpoint path for Part 1 headless SSL encoder",
    )
    p_ssl.add_argument("--checkpoint", type=Path, default=default_ckpts / "ssl_classic.pt")
    p_ssl.add_argument("--out-json", type=Path, default=default_ckpts / "ssl_shd_benchmark.json")
    # Legacy folder-CV flags preserved under --folder-cv
    p_ssl.add_argument(
        "--folder-cv",
        action="store_true",
        help="Run legacy folder-based Session-Grouped K-Fold CV on --rx1-dir / --rx2-dir instead of SHD-HAR benchmark",
    )
    p_ssl.add_argument("--rx1-dir", type=Path, default=default_data / "labeled" / "rx1")
    p_ssl.add_argument("--rx2-dir", type=Path, default=default_data / "labeled" / "rx2")
    p_ssl.add_argument("--raw-rx1-dir", type=Path, default=default_data / "raw" / "rx1")
    p_ssl.add_argument("--raw-rx2-dir", type=Path, default=default_data / "raw" / "rx2")
    p_ssl.add_argument("--cv-folds", type=int, default=5)
    p_ssl.add_argument("--ssl-raw-only", action="store_true")
    p_ssl.add_argument("--seed", type=int, default=42)
    _add_fetch_args(p_ssl)
    p_ssl.set_defaults(func=cmd_ssl)

    # 5. minirocket
    p_mr = sub.add_parser(
        "minirocket",
        help="Workflow 3: MiniROCKET Multivariate (Dempster et al., KDD 2021) + RidgeCV Classifier",
    )
    p_mr.add_argument("--rx1-dir", type=Path, default=default_data / "labeled" / "rx1")
    p_mr.add_argument("--rx2-dir", type=Path, default=default_data / "labeled" / "rx2")
    p_mr.add_argument("--checkpoint", type=Path, default=default_ckpts / "minirocket.pt")
    p_mr.add_argument(
        "--num-features",
        type=int,
        default=9996,
        help="Number of MiniROCKET PPV features (rounded down to multiple of 84; default 9996)",
    )
    p_mr.add_argument("--max-dilations", type=int, default=32, help="Max dilations per kernel (default 32)")
    p_mr.add_argument(
        "--classifier",
        type=str,
        default="ridgecv",
        choices=["ridgecv", "ridge", "logreg", "knn", "gnb"],
        help="Linear/classic classifier head on top of MiniROCKET features (default: ridgecv)",
    )
    p_mr.add_argument("--batch-size", type=int, default=256)
    p_mr.add_argument(
        "--cv-folds",
        type=int,
        default=5,
        help="Session-grouped stratified K-fold CV splits (set 1 for single session-grouped holdout)",
    )
    p_mr.add_argument("--seed", type=int, default=42)
    _add_fetch_args(p_mr)
    p_mr.set_defaults(func=cmd_minirocket)

    # 6. transfer
    p_tr = sub.add_parser(
        "transfer",
        help="Workflow 4: Transfer learning (or fine-tuning) from a pretrained basis checkpoint onto current Model/data",
    )
    p_tr.add_argument(
        "--basis",
        type=Path,
        default=default_basis,
        help="Path to pretrained basis checkpoint (default: Model/supervised_cnn_BASIS.pt)",
    )
    p_tr.add_argument("--rx1-dir", type=Path, default=default_data / "labeled" / "rx1")
    p_tr.add_argument("--rx2-dir", type=Path, default=default_data / "labeled" / "rx2")
    p_tr.add_argument("--checkpoint", type=Path, default=default_ckpts / "transfer_cnn.pt")
    p_tr.add_argument(
        "--mode",
        type=str,
        default="frozen",
        choices=["frozen", "partial", "finetune"],
        help="'frozen' (default: pure transfer learning on CPU), 'partial' (last conv+proj), or 'finetune' (all layers)",
    )
    p_tr.add_argument(
        "--head",
        type=str,
        default="auto",
        choices=["auto", "linear", "ridgecv", "ridge", "logreg", "knn", "gnb"],
        help="Classifier head when --mode frozen ('auto' benchmarks all heads + linear and picks best CV)",
    )
    p_tr.add_argument(
        "--norm-mode",
        type=str,
        default="target",
        choices=["target", "basis"],
        help="'target' (default: fit channel normalizer on target data) or 'basis' (reuse basis stats)",
    )
    p_tr.add_argument(
        "--resize-subcarriers",
        type=int,
        default=0,
        help="Optional subcarrier interpolation width before encoder (0 = native S; e.g. 166 to match 40MHz SHD basis)",
    )
    p_tr.add_argument("--epochs", type=int, default=40)
    p_tr.add_argument("--batch-size", type=int, default=32)
    p_tr.add_argument("--lr", type=float, default=3e-3)
    p_tr.add_argument(
        "--backbone-lr-scale",
        type=float,
        default=0.1,
        help="Backbone LR multiplier when --mode is 'partial' or 'finetune' (default: 0.1)",
    )
    p_tr.add_argument(
        "--cv-folds",
        type=int,
        default=3,
        help="CV folds (uses session-grouped CV if >=2 sessions/class, else leak-free temporal-block CV)",
    )
    p_tr.add_argument("--seed", type=int, default=42)
    _add_fetch_args(p_tr)
    p_tr.set_defaults(func=cmd_transfer)

    # 7. both
    p_both = sub.add_parser("both", help="Run both Supervised & SSL+Classic workflows with Session-Grouped CV")
    p_both.add_argument("--data-dir", type=Path, default=default_data)
    p_both.add_argument("--checkpoint-dir", type=Path, default=default_ckpts)
    p_both.add_argument("--epochs", type=int, default=25)
    p_both.add_argument("--ssl-epochs", type=int, default=25)
    p_both.add_argument(
        "--classifier",
        type=str,
        default="auto",
        choices=["auto", "knn", "logreg", "ridge", "ridgecv", "gnb"],
    )
    p_both.add_argument(
        "--cv-folds",
        type=int,
        default=5,
        help="Session-grouped stratified K-fold CV splits (set 1 for single session-grouped holdout)",
    )
    p_both.add_argument(
        "--ssl-raw-only",
        action="store_true",
        help="Pretrain SSL once exclusively on raw/ sessions (disjoint from labeled/) for fast CV",
    )
    p_both.add_argument("--seed", type=int, default=42)
    _add_fetch_args(p_both)
    p_both.set_defaults(func=cmd_both)

    # 8. predict
    p_pred = sub.add_parser("predict", help="Run inference on an RX1/RX2 CSV pair using a checkpoint")
    p_pred.add_argument("--checkpoint", type=Path, required=True)
    p_pred.add_argument("--rx1-csv", type=Path, required=True)
    p_pred.add_argument("--rx2-csv", type=Path, required=True)
    p_pred.set_defaults(func=cmd_predict)

    return parser


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    if not torch.cuda.is_available():
        import os

        torch.set_num_threads(min(4, max(1, os.cpu_count() or 4)))
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
