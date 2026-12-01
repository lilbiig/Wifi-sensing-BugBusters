# Inspect paired RX1 & RX2 CSV captures and tensor dimensions
.\.venv\Scripts\python.exe Model\main.py inspect

# Workflow 1: Supervised Small 2D CNN
.\.venv\Scripts\python.exe Model\main.py supervised --rx1-dir Model\data\labeled\rx1 --rx2-dir Model\data\labeled\rx2

# Workflow 2: Self-Supervised Pretraining on Raw CSI + Classic Classifier ('auto', 'knn', 'logreg', 'ridge', 'gnb')
.\.venv\Scripts\python.exe Model\main.py ssl --raw-rx1-dir Model\data\raw\rx1 --raw-rx2-dir Model\data\raw\rx2 --classifier auto

# Run both workflows side-by-side
.\.venv\Scripts\python.exe Model\main.py both

# Classify new RX1 & RX2 CSV files with either checkpoint
.\.venv\Scripts\python.exe Model\main.py predict `
  --checkpoint Model\checkpoints\ssl_classic.pt `
  --rx1-csv Model\data\labeled\rx1\wave\session_02.csv `
  --rx2-csv Model\data\labeled\rx2\wave\session_02.csv

# Run 5-fold session-grouped CV across both workflows (identical folds)
.\.venv\Scripts\python.exe Model\main.py both --cv-folds 5

# Faster SSL CV when you have separate raw/ unlabeled sessions
.\.venv\Scripts\python.exe Model\main.py ssl --cv-folds 5 --ssl-raw-only --classifier auto

# Single session-grouped 80/20 holdout (still keeps windows per recording together)
.\.venv\Scripts\python.exe Model\main.py supervised --cv-folds 1


.\.venv\Scripts\python.exe Model\main.py prepare-shd --classes clap standing nopeople --labeled-per-class 4 --raw-per-class 4


.\.venv\Scripts\python.exe Model\main.py supervised --cv-folds 2 --epochs 2 --lltf52-only


.\.venv\Scripts\python.exe Model\main.py ssl --cv-folds 2 --ssl-epochs 2 --ssl-raw-only --classifier knn --lltf52-only


.\.venv\Scripts\python.exe Model\main.py predict --checkpoint Model\checkpoints\supervised_cnn.pt --rx1-csv Model\SHD-HAR-Dataset-main\raw\front\clap\clap500.csv --rx2-csv Model\SHD-HAR-Dataset-main\raw\side\clap\clap500.csv