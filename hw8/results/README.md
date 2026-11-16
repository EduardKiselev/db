# Результаты сценариев

Артефакты: `results.json` - статусы и числа сценариев; `tablestats.txt` /
`tablestats_plain.txt` - `bash ops.sh tablestats`; `repair.txt` - `bash ops.sh repair`.

Блоки ниже копируются в README и заполняются числами своего прогона.

## `bulk` - вставка 10 000

| Что вставлено                                                        | Сколько | Время |
| -------------------------------------------------------------------------------- | -------------- | ---------- |
| События пользователя 1001 (`login`, `purchase`, `view`) | 10 000         | 8.751      |

Время - из вывода `bulk` или `artifacts.bulk.seconds` (секунды); среднее за
запись = время / 10 000.

## `consistency` - ONE vs QUORUM

| Уровень | Запись, мс | Чтение, мс |
| -------------- | ------------------ | ------------------ |
| ONE            | 941                | 9                  |
| QUORUM         | 967                | 3                  |

Числа - `artifacts.consistency` (секунды); для таблицы перевести в миллисекунды.

## Сжатие - `tablestats`

| Таблица                              | Space used (total) | SSTable count | SSTable Compression Ratio |
| ------------------------------------------- | ------------------ | ------------- | ------------------------- |
| `user_actions` (LZ4)                      | 34295              | 1             | 0.39730                   |
| `user_actions_none` (без сжатия) | 78278              | 1             | -1.00000                  |

Источник - `tablestats.txt` и `tablestats_plain.txt`.

## Bloom-фильтр

| Показатель         | Значение |
| ---------------------------- | ---------------- |
| Bloom filter false positives | 0                |
| Bloom filter false ratio     | 0.00000          |

Источник - `tablestats.txt`, секция `hw3.user_actions`.

## `data` и `repair`

`data` - в README статус и краткий перечень проверенного (`scenarios.data`
в `results.json`); `repair` - финальные строки `repair.txt` и объяснения
раздела 7.

"checks": [
        "create_tables вернул две таблицы",
        "таблица user_actions готова",
        "таблица user_actions_none готова",
        "partition key: user_id",
        "clustering key event_time по убыванию",
        "есть колонки event_type и payload",
        "user_actions: сжатие LZ4",
        "user_actions_none: сжатие отключено",
        "вставлено 20 фикстур",
        "в партиции 1001 ровно 20 событий",
        "read_last вернул 5 строк",
        "порядок по убыванию времени",
        "первое - событие i=19",
        "последнее - событие i=15",
        "у i=19 тип purchase",
        "у i=19 payload отражает seq=19"
      ],

"checks": [
        "вставлено 10 000 событий",
        "в партиции 1001 ровно 10 000 событий",
        "чтение 5 последних непусто",
        "порядок по убыванию времени",
        "user_actions_none: ровно 10 000 событий"
      ],

"checks": [
        "ONE: чтение 20 строк",
        "QUORUM: чтение 20 строк",
        "ONE: порядок по убыванию",
        "QUORUM: порядок по убыванию"
      ],

repair -

[2026-11-16 19:39:12,513] Starting repair command #1 (664ff7f0-e1f5-11f1-9353-4fb304cb0476), repairing keyspace hw3 with repair options (parallelism: parallel, primary range: false, incremental: true, job threads: 1, ColumnFamilies: [], dataCenters: [], hosts: [], previewKind: NONE, # of ranges: 48, pull repair: false, force repair: false, optimise streams: false, ignore unreplicated keyspaces: false, repairPaxos: true, paxosOnly: false)
[2026-11-16 19:39:13,010] Repair session 666f3fc0-e1f5-11f1-9353-4fb304cb0476 for range [... 48 диапазонов токенов, полностью в repair.txt ...] finished (progress: 57%)
[2026-11-16 19:39:13,091] Repair completed successfully
[2026-11-16 19:39:13,092] Repair command #1 finished in 0 seconds
[2026-11-16 19:39:13,103] condition satisfied queried for parent session status and discovered repair completed.
[2026-11-16 19:39:13,103] Repair completed successfully


раздел 7:

- **что такое anti-entropy и зачем нужен nodetool repair - расхождения между репликами исправляются вне пути чтения;**

Anti -entropy — периодическая сверка копий, которая находит расхождения, накопившиеся без чтений; в Cassandra выполняется командой nodetool repair. То есть, если мы не запрашиваем какие то данные, то мы и не будем знать, что различные ноды хранят не консистентное состояние по ним, для поддрежания их констстентности используется nodetool repair

- **когда без repair не обойтись и что происходит при долгой работе без него: реплики расходятся, чтение может вернуть неактуальные данные, tombstones не подчищаются;**

без repair не обойтись если Hinted handoff уже не поможет, то есть нодо отсутвовала больше окна - max _hint_window_in_ms.

Так же важно его проводить регулятно, чаще чем gc_grace_seconds, иначе есть вероятность получить вокрешение tombstone.

Если repair пропущен Tombstone схлопывается по истечении gc_grace_seconds , и реплика с недоставленным удалением может вернуть удалённую строку.

- **чем repair отличается от read repair и hinted handoff: read repair чинит только ключи, затронутые чтением; hinted handoff компенсирует короткие простои узла хинтами.**

Read repair — исправление устаревших копий во время чтения: координатор видит расхождение версий на репликах и чинит отставшую. То есть Read repair затронет только те данные которые при чтении показали расхождение. 

Hinted handoff — механизм доставки: если реплика недоступна, координатор сохраняет недоставленную запись ( hint ) и позже доносит её вернувшемуся узлу. То есть Hinted handoff механизм доставки данных до узла пока узел был недоступен (не продолжтельное время).
