#!/usr/bin/env bash
# COLD-тир: отдельный MinIO-инстанс + регистрация remote tier.
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose up -d minio-cold

for _ in $(seq 1 30); do
  if docker compose exec -T worker mc alias set cold http://minio-cold:9000 minioadmin minioadmin >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

docker compose exec -T worker mc mb --ignore-existing cold/docvault-cold
docker compose exec -T worker mc version enable cold/docvault-cold

if ! docker compose exec -T worker mc ilm tier ls local 2>/dev/null | grep -q COLD; then
  docker compose exec -T worker mc ilm tier add minio local COLD \
    --endpoint http://minio-cold:9000 \
    --access-key minioadmin --secret-key minioadmin \
    --bucket docvault-cold
fi

docker compose exec -T worker mc ilm tier ls local