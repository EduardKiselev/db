#!/usr/bin/env bash
# Генерация фикстур: contract.pdf (3 страницы) и big.pdf (~50 МБ) из lorem ipsum.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=./venv/bin/python
mkdir -p fixtures
"$PY" scripts/gen_pdf.py --out fixtures/contract.pdf --pages 3 --title "Supply contract"
"$PY" scripts/gen_pdf.py --out fixtures/big.pdf --size-mb 50
ls -lh fixtures/