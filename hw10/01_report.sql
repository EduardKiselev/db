-- Задание 1. Аналитический отчёт по странам.
-- Период: 20 октября 2026 00:00 UTC включительно — 27 октября 2026 00:00 UTC исключительно.
-- Порог: played_seconds < 20 (ровно 20 секунд условию не соответствует).
-- Выполнять по одной команде.

-- 1.1. Отчёт по всем странам периода, 10 000 000 событий.
-- Ожидается 7 строк (BR, BY, DE, KZ, RU, TR, US), без LIMIT и без списка стран.
SELECT
    country,
    count() AS events_total,
    countIf(played_seconds < 20) AS events_under_20,
    round(100 * countIf(played_seconds < 20) / count(), 2) AS under_20_percent
FROM takt.listening_events
WHERE ended_at >= toDateTime('2026-10-20 00:00:00', 'UTC')
  AND ended_at <  toDateTime('2026-10-27 00:00:00', 'UTC')
GROUP BY country
ORDER BY country;

-- 1.2. Проверка на семи событиях: тот же запрос, вместо таблицы — фрагмент values(...).
-- Ручной расчёт до запуска:
--   RU: 20.10 00:00:00 (19 с) входит и короче 20, 22.10 (20 с) не короче 20, 26.10 (21 с) не короче 20,
--       19.10 23:59:59 и 27.10 00:00:00 вне периода
--       итого 3 события, из них 1 короткое, 33.33 %.
--   KZ: 5 с и 20 с, оба в периоде
--       итого 2 события, из них 1 короткое, 50.00 %.
SELECT
    country,
    count() AS events_total,
    countIf(played_seconds < 20) AS events_under_20,
    round(100 * countIf(played_seconds < 20) / count(), 2) AS under_20_percent
FROM values(
    'ended_at DateTime(\'UTC\'), country String, user_id UInt64, played_seconds UInt32',
    ('2026-10-19 23:59:59', 'RU', 101, 5),
    ('2026-10-20 00:00:00', 'RU', 101, 19),
    ('2026-10-22 12:00:00', 'RU', 101, 20),
    ('2026-10-26 23:59:59', 'RU', 102, 21),
    ('2026-10-27 00:00:00', 'RU', 103, 1),
    ('2026-10-21 10:00:00', 'KZ', 201, 5),
    ('2026-10-21 10:01:00', 'KZ', 201, 20)
)
WHERE ended_at >= toDateTime('2026-10-20 00:00:00', 'UTC')
  AND ended_at <  toDateTime('2026-10-27 00:00:00', 'UTC')
GROUP BY country
ORDER BY country;

-- 1.3. Ответы на вопросы шага 3 — в README, раздел «1. Аналитический отчёт».