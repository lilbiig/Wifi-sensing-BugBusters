#!/usr/bin/env bash
# Tworzy algorythmic/.venv z numpy/scipy/matplotlib.
# Systemowy Python bez ensurepip (Ubuntu bez python3-venv) -> pip jest doinstalowywany przez get-pip.py.
set -euo pipefail
cd "$(dirname "$0")"
if python3 -m venv .venv 2>/dev/null; then
  :
else
  rm -rf .venv
  python3 -m venv --without-pip .venv
  curl -sSL https://bootstrap.pypa.io/get-pip.py -o .venv/get-pip.py
  .venv/bin/python -I .venv/get-pip.py -q
fi
.venv/bin/python -m pip install -q -r requirements.txt
.venv/bin/python -c "import numpy, scipy, serial, sklearn; print('OK', numpy.__version__, scipy.__version__, serial.__version__, sklearn.__version__)"
