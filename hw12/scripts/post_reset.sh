#!/usr/bin/env bash
# Донастройка после `helper reset`.
# helper reset очищает диски вместе с .minio.sys и сразу после рестарта делает
# `mc admin config set notify_webhook` / `mc event add`, не проверяя код возврата:
# сервер ещё не готов, и оба шага молча теряются. Здесь они выполняются заново,
# с ожиданием готовности и повторами. Затем регистрируется COLD-тир.
set -euo pipefail
cd "$(dirname "$0")/.."

wait_ready() {
  for _ in $(seq 1 60); do
    # alias set и записывает конфиг, и проверяет связь: в свежем контейнере
    # предустановленный local смотрит на localhost:9000, то есть на сам worker.
    if docker compose exec -T worker mc alias set local http://minio:9000 \
        minioadmin minioadmin >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  echo "MinIO не поднялся" >&2
  return 1
}

wait_ready

if ! docker compose exec -T worker mc admin config get local notify_webhook \
    | grep -q 'notify_webhook:primary'; then
  docker compose exec -T worker mc admin config set local notify_webhook:primary \
    endpoint=http://worker:8090 queue_limit=10000 >/dev/null
  # --json отключает интерактивный TUI, которому нужен /dev/tty
  docker compose exec -T worker mc admin service restart local --json >/dev/null
  wait_ready
fi

if ! docker compose exec -T worker mc event list local/docvault 2>/dev/null | grep -q 'arn:minio:sqs'; then
  # После restart цель webhook регистрируется не мгновенно.
  for _ in $(seq 1 15); do
    if docker compose exec -T worker mc event add local/docvault \
        arn:minio:sqs::primary:webhook --event put --prefix docs/ --suffix .pdf >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
fi
docker compose exec -T worker mc event list local/docvault

./scripts/setup_cold_tier.sh