# ДЗ №5 (неделя 12). DocVault — объектное хранилище на MinIO

Сервис принимает PDF, хранит оригиналы в S3, конвертирует их в TXT по событию,
даёт владельцу presigned-ссылки и строит CSV-отчёт, который читается через S3 Select.

```
            POST /documents                      ObjectCreated:Put
клиент ───────────────────▶ REST API :8000 ──────────────────────▶ MinIO :9000
                              │  boto3 (S3 API)                   │  4 диска, EC:2
                              │                                   │
                              │                       webhook ────▼
                              └── presigned URL                worker :8090
                                    (TTL 3600)                 pdftotext → .txt
                                                                    │
                          analytics/{date}/audit_report.csv ◀───────┘
                             (читается S3 Select)
```

COLD-тир для lifecycle — отдельный MinIO-инстанс `minio-cold` (см. раздел «Отличия от каркаса»).

## Состав репозитория

```
hw12/
├── api/app.py                 REST API (Flask + boto3), 4 эндпоинта
├── api/requirements.txt
├── compose.yaml               из каркаса (не менялся)
├── compose.override.yaml      minio-cold + volume mc-config (каркас не меняет)
├── Dockerfile.tools           из каркаса (не менялся)
├── worker/worker.py           из каркаса (не менялся)
├── helper.py                  из каркаса (не менялся)
├── check.py                   каркас + 2 правки совместимости (PATCHES.md)
├── PATCHES.md                 что и почему изменено в check.py
├── scripts/gen_pdf.py         генератор lorem-ipsum PDF (без зависимостей)
├── scripts/gen_fixtures.sh    contract.pdf + big.pdf ~50 МБ
├── scripts/prepare_scenarios.py  этапы 2–6 через boto3
├── scripts/setup_cold_tier.sh    COLD-тир на minio-cold
├── scripts/post_reset.sh         донастройка после helper reset
├── scripts/run_api.sh            запуск API на 0.0.0.0:8000
└── results/                   логи проверок по этапам
```

## Быстрый старт с нуля

```bash
cd CU/db/hw12
python3 -m venv venv && ./venv/bin/pip install -r api/requirements.txt
./scripts/gen_fixtures.sh                     # PDF-фикстуры из lorem ipsum

docker compose build --no-cache
docker compose up -d
docker compose run --rm helper reset          # чистит диски, создаёт бакеты и webhook
./scripts/post_reset.sh                       # COLD-тир + event rule

./scripts/run_api.sh                          # отдельный терминал, слушает 0.0.0.0:8000
./venv/bin/python scripts/prepare_scenarios.py structure versioning multipart access lifecycle
```

`prepare_scenarios.py` в конце создаёт delete marker (этап 3). Его снимает
`helper check versioning` — поэтому сначала прогоните проверки по этапам,
а потом `check all`.

```bash
for s in infrastructure structure versioning multipart access lifecycle events resilience select api; do
  docker compose run --rm helper check "$s"
done
docker compose run --rm helper erasure
docker compose run --rm helper check resilience
docker compose run --rm helper check all      # ожидание: FAIL=0
```

## Этапы

### 0. Стенд

```bash
docker compose build --no-cache
docker compose up -d
docker compose run --rm helper reset
./scripts/post_reset.sh
```

- `helper reset` останавливает `s3-minio`, вычищает `drive1..4`, запускает снова,
  создаёт `docvault` и `docvault-cold`, настраивает `notify_webhook:primary → worker:8090`
  и правило `put` по `docs/*.pdf`.
- `post_reset.sh` доводит то, что reset делает ненадёжно: регистрирует tier `COLD`
  на `minio-cold` и проверяет event rule (после очистки `.minio.sys` оба пропадают).
- Проверка: `helper check infrastructure` → бакет доступен, 4 диска online.
  Лог: `results/01_infrastructure.txt`.

### 1. REST API

`api/app.py`, Flask на `0.0.0.0:8000`, клиент S3 — boto3 с `s3v4` и path-style
(MinIO не умеет virtual-host по `localhost`).

| Метод | Путь | Что делает |
|---|---|---|
| POST | `/api/v1/documents` | multipart `file`; не PDF или не `application/pdf` → 415 `UNSUPPORTED_FORMAT`; иначе `put_object` в `docs/{X-API-Key}/originals/{uuid}.pdf` с метаданными `owner`,`filename`, `Content-Type: application/pdf`, тегами `type=original&visibility=private` |
| GET | `/api/v1/documents` | `list_objects_v2` по префиксу владельца, `head_object` за `filename` |
| GET | `/api/v1/documents/{doc_id}/url` | `head_object`; нет объекта → 404, чужой `owner` → 403; `generate_presigned_url(ExpiresIn=3600)` |
| POST | `/api/v1/analytics/rebuild` | обход всего бакета, `owner` из метаданных/префикса, `type` из тега, `size` из `ContentLength`; CSV в `analytics/{UTC-дата}/audit_report.csv` |

`X-API-Key` обязателен везде: `^[A-Za-z0-9_-]+$`, иначе 401.

```bash
curl -s -X POST -H 'X-API-Key: user-12345' \
  -F 'file=@fixtures/contract.pdf;type=application/pdf' \
  http://localhost:8000/api/v1/documents

curl -s -H 'X-API-Key: user-12345' http://localhost:8000/api/v1/documents

curl -s -H 'X-API-Key: user-12345' \
  http://localhost:8000/api/v1/documents/<doc_id>/url

curl -s -X POST -H 'X-API-Key: user-12345' \
  http://localhost:8000/api/v1/analytics/rebuild
```

Проверка: `helper check api` (8 проверок, включая 415 и чужой ключ).
Лог: `results/10_api.txt`.

### 2. Структура и метаданные

```bash
./venv/bin/python scripts/prepare_scenarios.py structure
```

`put_object` кладёт `docs/user-12345/originals/contract.pdf` с `owner`, `filename`,
`Content-Type` и тегами, плюс `public/example.txt`. Метаданные — это
`x-amz-meta-*` заголовки объекта, теги лежат отдельно (`get_object_tagging`).

Проверка: `helper check structure` → `results/02_structure.txt`.

### 3. Версионирование

```bash
./venv/bin/python scripts/prepare_scenarios.py versioning
docker compose run --rm helper check versioning
```

`put_bucket_versioning Enabled`, три версии `contract.pdf`, затем `delete_object`.
Удаление в версионируемом бакете не стирает данные, а ставит delete marker;
проверка удаляет marker по `VersionId` и убеждается, что объект снова читается.
Лог: `results/03_versioning.txt` (5/5).

### 4. Multipart

```bash
./venv/bin/python scripts/prepare_scenarios.py multipart
```

10 частей по 5 МиБ (`create_multipart_upload` → `upload_part` → `complete_multipart_upload`).
ETag получает суффикс `-10`: сервер считает MD5 каждой части и от последней.
Лог: `results/04_multipart.txt`.

### 5. Presigned URL + policy

```bash
./venv/bin/python scripts/prepare_scenarios.py access
```

Bucket policy разрешает анонимный `s3:GetObject` только для `arn:aws:s3:::docvault/public/*`.
Presigned URL подписан `SigV4`, `X-Amz-Expires=3600` — подпись считается локально,
запрос к S3 при генерации не идёт.
Лог: `results/05_access.txt` (public → 200, originals → 403, TTL 3600).

### 6. Lifecycle

```bash
./venv/bin/python scripts/prepare_scenarios.py lifecycle
```

| ID | Действие | Параметр |
|---|---|---|
| ExpireOldVersions | NoncurrentVersionExpiration, prefix `docs/` | 7 дней |
| TransitionConverted | Transition в `COLD`, filter `And(prefix=docs/, tag type=converted)` | 1 день |
| ExpireAnalytics | Expiration, prefix `analytics/` | 30 дней |

Третье правило — expiration отчётов: `AbortIncompleteMultipartUpload` эта сборка
MinIO в lifecycle не принимает.
Лог: `results/06_lifecycle.txt`.

### 7. События + конвертация

Правило `arn:minio:sqs::primary:webhook` на `put` с префиксом `docs/` и суффиксом `.pdf`
шлёт webhook в `worker:8090`; worker качает PDF, гоняет `pdftotext` и кладёт
`docs/{key}/converted/text/{doc_id}.txt` с тегом `type=converted`.

```bash
docker compose exec worker mc event list local/docvault
docker compose run --rm helper check events      # E2E: грузит свежий PDF и ждёт .txt
```

Лог: `results/07_events.txt`.

### 8. Отказоустойчивость (EC)

```bash
docker compose run --rm helper erasure
docker compose run --rm helper check resilience
```

Тест кладёт файл, считает md5, останавливает MinIO, удаляет `drive3/*`, запускает
MinIO, снова считает md5 (совпадает, данные собираются с трёх оставшихся дисков
при EC:2) и запускает `mc admin heal`. Логи: `results/08_resilience.txt`.

### 9. Analytics + S3 Select

```bash
curl -X POST -H 'X-API-Key: user-12345' http://localhost:8000/api/v1/analytics/rebuild
docker compose run --rm helper check select
```

CSV: заголовок `owner,type,size_bytes`, дальше строка на объект.
Ограничение: S3 Select (и в MinIO, и в AWS) поддерживает только `SELECT/FROM/WHERE/LIMIT`
и скалярные `COUNT/SUM/...` по всему объекту — **`GROUP BY` не поддерживается**.
`check.py` поэтому берёт колонки через S3 Select и агрегирует их локально,
помечая это в выводе. Запросы из задания дословно выполнимы на Athena/Trino/DuckDB.
Лог: `results/09_select.txt`.

### 10. Финальная проверка

```bash
docker compose run --rm helper check all
```

Ожидание: `FAIL=0`. В одиночном прогоне `versioning` даёт `SKIP`: delete marker
уже снят отдельной проверкой этапа 3. Лог: `results/11_check_all.txt`
(`PASS=34 FAIL=0 SKIP=1`).

## Фикстуры

`scripts/gen_pdf.py` — минимальный генератор PDF без зависимостей: корректный
xref, страницы с lorem ipsum. `contract.pdf` — 3 страницы. `big.pdf` — те же
страницы плюс padding-поток из lorem ipsum до 50 МиБ (в страницы не подключён,
поэтому `pdftotext` читает короткий текст, а размер файла соответствует условию).

## Отличия от каркаса и почему

`compose.yaml`, `Dockerfile.tools`, `worker/worker.py` и `helper.py` — байт-в-байт
как в архиве (1284 / 397 / 4103 / 4502 байта). Изменён только `check.py`
(две правки совместимости, полные диффы — в `PATCHES.md`). Новый
`compose.override.yaml` каркасный файл не редактирует, а дополняет.

1. **`compose.override.yaml`: `minio-cold`.** `mc ilm tier add ... --endpoint http://minio:9000`
   для бакета на том же сервере зависает: в `mc admin trace` видно, как `AddTier`
   держит блокировку конфигурации и пишет probe-объект в собственный процесс
   (`PutObject` ~11.9 с, отмена). Отдельный MinIO делает tier честно удалённым.
2. **`compose.override.yaml`: volume `mc-config` на `/root/.mc` у helper.**
   `docker compose run --rm helper` — новый контейнер с пустым конфигом mc;
   без алиаса `helper erasure` молча сравнивает два md5 пустой строки
   (`d41d8cd9…`), а объект не создаётся. Volume сохраняет алиас, который пишет
   `helper reset`, между запусками — `helper.py` при этом не меняется.
3. **`check.py`, lifecycle:** botocore парсит одиночный `<Transition>` из MinIO
   в список `Transitions`; добавлено чтение `Transitions[0]`. Поля `Transition`
   нет даже в модели botocore 1.14 — проверка иначе не проходит никогда.
4. **`check.py`, select:** fallback на локальную агрегацию при `ParseSelectFailure`:
   `GROUP BY` отсутствует в S3 Select и в MinIO, и в AWS (см. этап 9).

Порядок важен: `helper reset` должен идти до `helper erasure` — именно он
кладёт алиас в volume.

## Что снять на видео

1. `docker compose ps` + `helper check infrastructure`.
2. `curl` все четыре эндпоинта (загрузка, список, presigned, rebuild) + 415 на `.txt`.
3. `mc ls --recursive local/docvault` — видны `originals/`, `converted/text/`, `public/`, `analytics/`.
4. `mc stat --json` contract.pdf — метаданные и теги; `mc tag list`.
5. `mc version list` + удаление/восстановление объекта.
6. `mc stat big.pdf` — ETag `-10`.
7. Браузер: presigned URL открывается, `public/example.txt` открывается, `originals/` — 403.
8. `mc ilm rule list` / `mc ilm tier ls` — три правила и COLD.
9. `mc event list` + загрузка PDF → через ~10 с `converted/text/*.txt`.
10. `helper erasure` (MATCH) и `helper check resilience`.
11. `mc sql` по CSV: `select count(*)`, `sum(...)`, и пояснение про отсутствие `GROUP BY`.
12. `helper check all` с `FAIL=0`.

## Сдача

Ветка `hw12` этого репозитория: код API, каркас (compose.yaml, Dockerfile.tools,
worker/worker.py, helper.py, check.py), скрипты и логи `results/`.
Видео/скриншоты по списку выше.