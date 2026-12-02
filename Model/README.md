# 2-RX ESP32 Wi-Fi CSI Experimental ML/DL Sandbox (`Model/`)

> **Status — Standalone Hackathon R&D Sandbox:**  
> This directory contains our **experimental machine-learning / deep-learning workflow** explored during the hackathon for 1TX–2RX ESP32 Wi-Fi CSI Human Activity Recognition (HAR).  
> For the final live system, we pivoted to an algorithmic sensing implementation that works without requiring large multi-session labeled training captures per room and activity. This `Model/` directory is **self-contained and decoupled** from the rest of the repository so it remains as a clean, reproducible experimentation log without interfering with production code.

---

## Overview & Workflows

Python **3.14** + **PyTorch** pipeline for parsing dual-receiver (`RX1`, `RX2`) ESP32 CSI captures (`ESP32-CSI-Tool` 26-column CSVs, `esp-csi` / **SHD-HAR** 25-column RAW CSVs, and custom workshop `*_rx1.csv` / `*_rx2.csv` captures) and benchmarking **four classification workflows**:

1. **Workflow 1 — Supervised Small 2D CNN (`supervised` / `supervised_cnn_BASIS.pt`)**  
   End-to-end lightweight spectrogram-style 2D CNN (`SupervisedCSICNN`, ~66k parameters) trained with Session-Grouped Stratified K-Fold CV on **SHD-HAR** (`Model/supervised_cnn_BASIS.pt` serves as our saved full-supervision reference checkpoint).
2. **Workflow 2 — 2-Part Self-Supervised Learning + Few-Shot Labeled Head (`ssl`)**  
   Implements **Algorithm 1 ("SSL with Few-Shot Fine-Tuning")** from *arXiv:2506.12052* inside **SHD-HAR**:
   - **Part 1 (`pretrain_ssl_on_shd_raw`)**: Pretrains `CSIEncoder` + Paper Eq. (56) MLP projector (`128 -> 512 -> 128`) on raw dual-RX `SHD-HAR-Dataset-main/raw` captures **with all labels discarded** (`vicreg`, `simclr`, or `barlow_twins`), backed by a parallelized `float16` `np.memmap` cache.
   - **Part 2 (`attach_fewshot_head_and_compare`)**: Discards the SSL projector (`RemoveProjectionHead`), freezes `CSIEncoder`, attaches a lightweight classifier head (`linear` per Algorithm 1, or `ridgecv`, `logreg`, `knn`, `gnb`, `auto`) trained on **fewer labeled SHD-HAR recordings/windows** (`--shots`), and evaluates on held-out `D_test` recordings alongside `supervised_cnn_BASIS.pt`, a BN-calibrated `Random-Init` frozen control, and a `Supervised CNN from scratch` control on the identical few-shot draws.
3. **Workflow 3 — MiniROCKET Multivariate (`minirocket`)**  
   Fast, almost-deterministic convolutional PPV transform (*Dempster, Schmidt, & Webb, ACM SIGKDD 2021* — 84 fixed length-9 `{-1, +2}` kernels, log-spaced dilations, multivariate channel combinations, quantile biases) + exact Leave-One-Out `RidgeCVClassifier`.
4. **Workflow 4 — Cross-Dataset Transfer Learning & Fine-Tuning (`transfer`)**  
   Adapts a pretrained `CSIEncoder` (`supervised_cnn_BASIS.pt` or `ssl_shd_encoder.pt`) onto small custom 2-RX captures via frozen feature extraction (`--mode frozen`) or layer unfreezing (`--mode partial` / `--mode finetune`).

---

## Module Reference

| File | Key Classes / Functions | Purpose |
|---|---|---|
| `main.py` | `cmd_prepare_custom`, `cmd_prepare_shd`, `cmd_generate_demo`, `cmd_inspect`, `cmd_supervised`, `cmd_ssl`, `cmd_minirocket`, `cmd_transfer`, `cmd_both`, `cmd_predict` | Unified CLI entry point for dataset preparation, inspection, all four ML/DL workflows, and dual-CSV inference. |
| `csi_fetcher.py` | `FetchConfig`, `parse_esp32_csi_csv`, `align_and_window_dual_rx`, `load_dual_rx_dataset`, `ChannelNormalizer`, `stratified_group_kfold_splits`, `sample_k_shot_recordings`, `sample_n_shot_windows` | Header-aware ESP32 CSI parser, 20 MHz (`S=52`) & 40 MHz (`S=166`) active subcarrier extraction, CFO/SFO linear phase sanitization, `50 Hz` dual-RX resampling, `global` & `window_demean` normalization, and leak-free session-grouped / few-shot splitters. |
| `custom_data.py` | `prepare_custom_dataset` | Adapts custom workshop captures (`<name>_rx1.csv` / `<name>_rx2.csv`), drops `role`, unifies TX MACs, aligns via `pc_time`, and optionally chunks long captures (`--chunk-sec`). |
| `shd_har_data.py` | `prepare_shd_har_dataset` | Adapts **SHD-HAR** (`Zenodo 11201414`) 25-column RAW complex CSI (`raw/front` -> `RX1`, `raw/side` -> `RX2`) into disjoint `data/labeled/` and `data/raw/` pools. |
| `demo_data.py` | `generate_demo_dataset` | Generates synthetic 1TX–2RX ESP32 CSI CSV streams for offline smoke-testing. |
| `models.py` | `ConvBlock`, `CSIEncoder`, `SupervisedCSICNN`, `SimCLRCSIModel`, `CSIAugmentor`, `nt_xent_loss`, `vicreg_loss`, `barlow_twins_loss`, `recalibrate_bn` | Shared 3-stage 2D CNN backbone (`4 -> 24 -> 48 -> 96 -> AdaptiveAvgPool2d(1,1) -> 128-dim`), supervised head, Paper Eq. (56) BN+ReLU SSL projector, per-sample CSI augmentations, SSL losses, and label-free BN recalibration. |
| `classic_classifiers.py` | `KNNClassifier`, `LogisticRegressionClassifier`, `RidgeClassifier`, `RidgeCVClassifier`, `GaussianNBClassifier` | Dependency-free NumPy/PyTorch classic ML heads with compact-SVD acceleration (`D > N`) and exact Leave-One-Out `RidgeCV` hat-matrix scoring. |
| `minirocket.py` | `MiniRocketMultivariate` | Vectorized PyTorch/NumPy implementation of Multivariate MiniROCKET (`9,996` PPV features, grouped `conv1d`). |
| `workflow_supervised.py` | `SupervisedConfig`, `run_supervised_workflow`, `predict_with_supervised_checkpoint`, `compute_session_accuracy`, `format_classification_report` | End-to-end supervised CNN training, window + session accuracy aggregation, and checkpoint inference. |
| `workflow_ssl.py` | `SHDSSLBenchmarkConfig`, `build_or_load_shd_cache`, `pretrain_ssl_on_shd_raw`, `attach_fewshot_head_and_compare`, `run_shd_ssl_fewshot_experiment`, `run_ssl_workflow`, `predict_with_ssl_checkpoint` | Two-part Algorithm 1 SHD-HAR SSL pretraining (`float16` streaming memmap cache) + few-shot labeled head benchmark vs `supervised_cnn_BASIS.pt` and controls. |
| `workflow_minirocket.py` | `MiniRocketConfig`, `run_minirocket_workflow`, `predict_with_minirocket_checkpoint` | Leakage-free MiniROCKET + `RidgeCV` CV pipeline and inference. |
| `workflow_transfer.py` | `TransferConfig`, `run_transfer_workflow`, `predict_with_transfer_checkpoint` | Frozen transfer learning & partial/full fine-tuning onto custom data, with chronological block CV when classes have single takes. |

---

## Architecture & Experimental Design Notes

- **Why a tiny 2D CNN (`CSIEncoder`, ~66k params)?**  
  Lightweight spectrogram-style 2D CNN inspired by compact Wi-Fi HAR backbones surveyed in *SenseFi* (Yang et al., *Patterns* 2023) and *arXiv:2506.12052*. Three `3x3` conv stages with `BatchNorm2d + GELU`, asymmetric initial subcarrier stride `(1, 2)`, and `AdaptiveAvgPool2d((1, 1))` allow the same encoder to process both 20 MHz (`S=52`) and 40 MHz (`S=166`) CSI tensors on CPU or GPU.
- **Why evaluate 2-part SSL + few-shot head inside SHD-HAR (`arXiv:2506.12052`, Algorithm 1)?**  
  Evaluating within **SHD-HAR** isolates label efficiency from cross-room / cross-hardware transfer mismatch (20 MHz vs. 40 MHz, different rooms and antenna layouts). Part 1 discards all labels during pretraining; Part 2 freezes `CSIEncoder` and trains a linear head on progressively smaller labeled subsets (`1, 5, 10, 25, ...` sessions/class) on the same unseen test split alongside a `Random-Init` frozen encoder and a `Supervised CNN from scratch` baseline.
- **Key Qualitative Takeaway:**  
  While supervised training on multi-session 40 MHz SHD-HAR recordings separates fine-grained activities cleanly, our SSL + frozen-linear-head experiment confirmed a clear accuracy vs. labeling-effort gap (and showed that on a tiny ~66k-parameter CNN, direct few-shot supervision matches or outperforms a frozen SSL linear probe at the same label budget). Combined with the data-collection cost of recording many independent takes per class in new rooms, this motivated pivoting to our algorithmic sensing pipeline for the live demo.
- **References:**
  - Radwan et al., *A Tutorial-cum-Survey on Self-Supervised Learning for Wi-Fi Sensing*, `arXiv:2506.12052` (2025).
  - Chen et al., *A Simple Framework for Contrastive Learning of Visual Representations (SimCLR)*, ICML 2020.
  - Bardes, Ponce, & LeCun, *VICReg: Variance-Invariance-Covariance Regularization for Self-Supervised Learning*, ICLR 2022.
  - Zbontar et al., *Barlow Twins: Self-Supervised Learning via Redundancy Reduction*, ICML 2021.
  - Dempster, Schmidt, & Webb, *MiniROCKET: A Very Fast (Almost) Deterministic Transform for Time Series Classification*, ACM SIGKDD 2021.
  - *SHD-HAR Dataset*, Zenodo (`10.5281/zenodo.11201414`).

---

## CLI Usage

Run from the repository root using `.venv`:

```powershell
# 1. Workflow 1: Train End-to-End Supervised Small CNN on SHD-HAR
.\.venv\Scripts\python.exe Model\main.py prepare-shd --labeled-per-class 150 --raw-per-class 0 --mode link
.\.venv\Scripts\python.exe Model\main.py supervised --cv-folds 5 --epochs 25

# 2. Workflow 2: 2-Part SHD-HAR SSL + Few-Shot Labeled Head (arXiv:2506.12052 Algorithm 1)
#    Part 1: Pretrain encoder on raw unlabeled SHD-HAR captures (0 = all non-test recordings)
.\.venv\Scripts\python.exe Model\main.py ssl `
  --part 1 `
  --ssl-sessions-per-class 150 `
  --test-sessions-per-class 30 `
  --ssl-method vicreg `
  --norm-mode global `
  --ssl-epochs 25 `
  --batch-size 32 `
  --lr 1e-3 `
  --seed 42

#    Part 2: Freeze encoder, fit linear head on few labeled shots/class, compare vs controls
.\.venv\Scripts\python.exe Model\main.py ssl `
  --part 2 `
  --ssl-sessions-per-class 150 `
  --test-sessions-per-class 30 `
  --norm-mode global `
  --classifier linear `
  --shots 1 5 10 25 150 `
  --repeats 5 `
  --fs-epochs 100 `
  --fs-lr 1e-3 `
  --seed 42

# 3. Workflow 3: MiniROCKET Multivariate + RidgeCV
.\.venv\Scripts\python.exe Model\main.py minirocket --cv-folds 3 --num-features 9996

# 4. Workflow 4: Transfer Learning onto Custom Captures (Model/data)
.\.venv\Scripts\python.exe Model\main.py prepare-custom --source-dir Model\20261201_1318
.\.venv\Scripts\python.exe Model\main.py transfer --basis Model\supervised_cnn_BASIS.pt --cv-folds 3

# 5. Run inference on any RX1 + RX2 CSV pair using any saved checkpoint
.\.venv\Scripts\python.exe Model\main.py predict `
  --checkpoint Model\checkpoints\ssl_classic.pt `
  --rx1-csv Model\SHD-HAR-Dataset-main\raw\front\clap\clap900.csv `
  --rx2-csv Model\SHD-HAR-Dataset-main\raw\side\clap\clap900.csv
```
