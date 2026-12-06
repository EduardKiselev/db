#!/usr/bin/env bash
# Запуск REST API на 0.0.0.0:8000 (S3 = MinIO на localhost:9000).
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x venv/bin/python ]; then
  python3 -m venv venv
fi
./venv/bin/pip -q install -r api/requirements.txt
exec ./venv/bin/python api/app.py