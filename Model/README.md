# 2-RX ESP32 Wi-Fi CSI Sensing App (`Model/`)

Python **3.14.7** + **PyTorch** pipeline for parsing 2-receiver (`RX1`, `RX2`) ESP32 CSI captures (both `ESP32-CSI-Tool` 26-column CSVs and `esp-csi` / **SHD-HAR** 25-column RAW CSVs) and training activity classifiers via **two workflows**:

1. **Workflow 1 — Supervised Small 2D CNN (`supervised`)**: End-to-end CNN classifier (`SupervisedCSICNN`) trained with Session-Grouped Stratified K-Fold CV.
2. **Workflow 2 — Self-Supervised + Classic Classifier (`ssl`)**: Contrastive SimCLR pretraining (`SimCLRCSIModel` + CSI domain augmentations) on **raw unlabeled** CSI windows, followed by fitting classic classifiers (`knn`, `logreg`, `ridge`, `gnb`) on top of the frozen `CSIEncoder` embeddings.

---

## Using Real Measured Data (`SHD-HAR-Dataset-main`)

When `Model/SHD-HAR-Dataset-main` is present, `shd_har_data.py` (`main.py prepare-shd`) adapts the **RAW** complex CSI measurements (`raw/front` -> `RX1`, `raw/side` -> `RX2`; `amplitude/` is ignored so full `[Imag, Real]` amplitude + phase are preserved):
- Pairs `<activity><N>.csv` captures across `front` and `side` across all **10 activities** (`clap`, `jump`, `nopeople`, `punching`, `pushpull`, `rubhand`, `squatting`, `standing`, `twist`, `waving`).
- Automatically filters `rx_state == 0`, `sig_mode == 1`, `len == 384` (extracting all **166 active 40 MHz HT subcarriers** with per-LTF-block CFO/SFO phase sanitization), and skips truncated captures shorter than one window.
- Splits selected recordings per class into **two strictly disjoint pools**:
  - `Model/data/labeled/{rx1,rx2}/<activity>/<stem>.csv` (labeled sessions for CV)
  - `Model/data/raw/{rx1,rx2}/raw_session_XXXX.csv` (unlabeled raw sessions for SSL pretraining)

---

## CLI Usage

Run from the repository root using your `.venv`:

```powershell
# 1a. Adapt real measured SHD-HAR RAW CSVs into Model/data/ (replaces synthetic data)
#     --mode convert : writes canonical 26-column ESP32-CSI-Tool CSVs
#     --mode link    : instant NTFS hardlinks of 25-col RAW CSVs (0 extra disk space!)
.\.venv\Scripts\python.exe Model\main.py prepare-shd --labeled-per-class 15 --raw-per-class 15 --mode convert

#     (Or pick specific classes / larger counts with zero disk overhead:)
.\.venv\Scripts\python.exe Model\main.py prepare-shd --classes clap jump squatting standing waving nopeople --labeled-per-class 50 --raw-per-class 50 --mode link

# 1b. (Alternative) Generate synthetic 1TX-2RX ESP32-CSI-Tool CSVs
.\.venv\Scripts\python.exe Model\main.py generate-demo

# 2. Fetch & inspect paired RX1/RX2 CSVs, session counts, and tensor shapes
.\.venv\Scripts\python.exe Model\main.py inspect

#    (You can also point inspect/supervised/ssl directly at SHD-HAR-Dataset-main/raw!)
.\.venv\Scripts\python.exe Model\main.py inspect `
  --rx1-dir Model\SHD-HAR-Dataset-main\raw\front `
  --rx2-dir Model\SHD-HAR-Dataset-main\raw\side `
  --max-sessions-per-class 10

# 3. Run Workflow 1 (Supervised Small CNN with 5-Fold Session-Grouped CV)
.\.venv\Scripts\python.exe Model\main.py supervised --cv-folds 5 --epochs 25

# 4. Run Workflow 2 (Self-Supervised on raw CSI + Classic Classifier with 5-Fold Session-Grouped CV)
.\.venv\Scripts\python.exe Model\main.py ssl --cv-folds 5 --ssl-raw-only --classifier auto

# 5. Run BOTH workflows on identical session-grouped folds and compare side-by-side
.\.venv\Scripts\python.exe Model\main.py both --cv-folds 5 --ssl-raw-only

# 6. Run inference on any RX1 + RX2 CSV pair (works with both 26-col converted AND 25-col RAW SHD-HAR CSVs!)
.\.venv\Scripts\python.exe Model\main.py predict `
  --checkpoint Model\checkpoints\supervised_cnn.pt `
  --rx1-csv Model\SHD-HAR-Dataset-main\raw\front\waving\waving500.csv `
  --rx2-csv Model\SHD-HAR-Dataset-main\raw\side\waving\waving500.csv
```
