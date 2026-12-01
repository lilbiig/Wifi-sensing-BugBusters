# 2-RX ESP32 Wi-Fi CSI Sensing App (`Model/`)

Python **3.14.7** + **PyTorch** pipeline for parsing 2-receiver (`RX1`, `RX2`) ESP32 CSI captures (both `ESP32-CSI-Tool` 26-column CSVs and `esp-csi` / **SHD-HAR** 25-column RAW CSVs) and training activity classifiers via **three workflows**:

1. **Workflow 1 — Supervised Small 2D CNN (`supervised`)**: End-to-end CNN classifier (`SupervisedCSICNN`) trained with Session-Grouped Stratified K-Fold CV.
2. **Workflow 2 — Self-Supervised + Classic Classifier (`ssl`)**: Contrastive SimCLR pretraining (`SimCLRCSIModel` + CSI domain augmentations) on **raw unlabeled** CSI windows, followed by fitting classic classifiers (`knn`, `logreg`, `ridge`, `ridgecv`, `gnb`) on top of the frozen `CSIEncoder` embeddings.
3. **Workflow 3 — MiniROCKET Multivariate (`minirocket`)**: Very fast, almost-deterministic convolutional PPV transform (Dempster, Schmidt, & Webb, KDD 2021 — 84 fixed length-9 `{-1, +2}` kernels, log-spaced dilations, multivariate channel combinations, golden-ratio quantile biases) + exact-LOO `RidgeCVClassifier`.
4. **Workflow 4 — Transfer Learning & Fine-Tuning (`transfer`)**: Reuses a pretrained `CSIEncoder` (e.g. `Model/supervised_cnn_BASIS.pt` trained on SHD-HAR) on custom `Model/data` recordings with a frozen backbone (`--mode frozen`, default — fast on CPU) or optional unfreezing (`--mode partial` / `--mode finetune`).

---

## Using Real Measured Data (`SHD-HAR-Dataset-main`)

When `Model/SHD-HAR-Dataset-main` (from https://zenodo.org/records/11201414) is present, `shd_har_data.py` (`main.py prepare-shd`) adapts the **RAW** complex CSI measurements (`raw/front` -> `RX1`, `raw/side` -> `RX2`; `amplitude/` is ignored so full `[Imag, Real]` amplitude + phase are preserved):
- Pairs `<activity><N>.csv` captures across `front` and `side` across all **10 activities** (`clap`, `jump`, `nopeople`, `punching`, `pushpull`, `rubhand`, `squatting`, `standing`, `twist`, `waving`).
- Automatically filters `rx_state == 0`, `sig_mode == 1`, `len == 384` (extracting all **166 active 40 MHz HT subcarriers** with per-LTF-block CFO/SFO phase sanitization), and skips truncated captures shorter than one window.
- Splits selected recordings per class into **two strictly disjoint pools**:
  - `Model/data/labeled/{rx1,rx2}/<activity>/<stem>.csv` (labeled sessions for CV)
  - `Model/data/raw/{rx1,rx2}/raw_session_XXXX.csv` (unlabeled raw sessions for SSL pretraining)

### Custom Workshop Captures (`*_rx1.csv` / `*_rx2.csv`, e.g. `Model/20261201_1318`)

`custom_data.py` (`main.py prepare-custom`) adapts custom paired captures (`<name>_rx1.csv` + `<name>_rx2.csv`) into normalized CSI CSVs under `Model/data/`:
- Dynamically skips the `role` column (reads inputs with or without `role`, writes `type,mac,rssi,...,len,CSI_DATA`).
- Keeps **all** valid packets without MAC filtering by default (`--tx-mac all`), and assigns packets to one unified TX MAC (`--unify-mac auto`, e.g. `20:50:0D:8C:24:B8`, or `--unify-mac none`).
- Syncs `rx1` + `rx2` via host `pc_time`, fixes `len` mismatches (e.g. `decl=384` / `actual=128`), and auto-detects per-RX 20 MHz vs centered subcarrier layouts.
- Reads class names from the CSV `label` column (`--label-source csv`, default) or folder names (`--label-source folder`).

---

## CLI Usage

Run from the repository root using your `.venv`:

```powershell
# 1a. Adapt custom ESP32 workshop captures (e.g. Model/20261201_1318 -> Model/data)
.\.venv\Scripts\python.exe Model\main.py prepare-custom --source-dir Model\20261201_1318

#     (For single-rep 10s recordings, split into 2s clips + 1 disjoint raw clip/class for 3-fold CV + SSL:)
.\.venv\Scripts\python.exe Model\main.py prepare-custom --source-dir Model\20261201_1318 --chunk-sec 2.0 --raw-per-class 1

#     (Or combine multiple custom session directories as separate recordings:)
.\.venv\Scripts\python.exe Model\main.py prepare-custom --source-dir Model\20261201_1318 esp_workshop\data\20261201_1305 --raw-per-class 0

# 1b. (Alternative) Adapt real measured SHD-HAR RAW CSVs into Model/data/
#     --mode convert : writes canonical 26-column ESP32-CSI-Tool CSVs
#     --mode link    : instant NTFS hardlinks of 25-col RAW CSVs (0 extra disk space!)
.\.venv\Scripts\python.exe Model\main.py prepare-shd --labeled-per-class 15 --raw-per-class 15 --mode convert

# 1c. (Alternative) Generate synthetic 1TX-2RX ESP32-CSI-Tool CSVs
.\.venv\Scripts\python.exe Model\main.py generate-demo

# 2. Fetch & inspect paired RX1/RX2 CSVs, session counts, and tensor shapes
.\.venv\Scripts\python.exe Model\main.py inspect

# 3. Run Workflow 1 (Supervised Small CNN with Session-Grouped CV)
.\.venv\Scripts\python.exe Model\main.py supervised --cv-folds 3 --epochs 15

# 4. Run Workflow 2 (Self-Supervised SimCLR on raw CSI + Classic Classifier CV)
.\.venv\Scripts\python.exe Model\main.py ssl --cv-folds 3 --ssl-epochs 15 --ssl-raw-only --classifier auto

# 5. Run Workflow 3 (MiniROCKET Multivariate + RidgeCV — very fast on CPU!)
.\.venv\Scripts\python.exe Model\main.py minirocket --cv-folds 3 --num-features 9996

# 6. Run Workflow 4 (Transfer Learning from pretrained SHD-HAR basis onto current Model/data)
#    Frozen encoder (default, <2s on CPU, benchmarks linear + classic heads automatically):
.\.venv\Scripts\python.exe Model\main.py transfer --basis Model\supervised_cnn_BASIS.pt --cv-folds 3

#    Optional: resize 52 subcarriers -> 166 to match 40 MHz SHD-HAR receptive field, or fine-tune later:
.\.venv\Scripts\python.exe Model\main.py transfer --basis Model\supervised_cnn_BASIS.pt --resize-subcarriers 166 --cv-folds 3
.\.venv\Scripts\python.exe Model\main.py transfer --basis Model\supervised_cnn_BASIS.pt --mode partial --epochs 30 --cv-folds 3

# 7. Run Supervised & SSL workflows side-by-side on identical session-grouped folds
.\.venv\Scripts\python.exe Model\main.py both --cv-folds 3 --epochs 15 --ssl-epochs 15 --ssl-raw-only

# 8. Run inference on any RX1 + RX2 CSV pair (works with prepared data/ AND raw custom or SHD-HAR CSVs)
.\.venv\Scripts\python.exe Model\main.py predict `
  --checkpoint Model\checkpoints\transfer_cnn.pt `
  --rx1-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx1.csv `
  --rx2-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx2.csv

.\.venv\Scripts\python.exe Model\main.py predict `
  --checkpoint Model\checkpoints\minirocket.pt `
  --rx1-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx1.csv `
  --rx2-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx2.csv

.\.venv\Scripts\python.exe Model\main.py predict `
  --checkpoint Model\checkpoints\supervised_cnn.pt `
  --rx1-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx1.csv `
  --rx2-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx2.csv

.\.venv\Scripts\python.exe Model\main.py predict `
  --checkpoint Model\checkpoints\ssl_classic.pt `
  --rx1-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx1.csv `
  --rx2-csv Model\20261201_1318\pusty\pusty_osoba1_01_rx2.csv
```
