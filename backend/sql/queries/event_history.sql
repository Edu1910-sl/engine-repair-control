-- EventHistory: aba EVENTOS do histórico (uma linha por evento da linha do tempo).
-- O filtro de Direct Run usa o da visita (igual à aba CASOS); a coluna DIRECT_RUN
-- mostra o escolhido em cada conclusão de reparo.
-- Parâmetros: serial, date_from, date_to, status, direct_run (''/SIM/NAO),
--             origins (lista), engine_types (lista), max_rows
SELECT
    e.id                 AS EVENT_ID,
    e.case_id            AS CASE_ID,
    e.sequence_number    AS SEQUENCE_NUMBER,
    c.engine_serial      AS ENGINE_SERIAL,
    c.visit_number       AS VISIT_NUMBER,
    c.engine_type        AS ENGINE_TYPE,
    e.event_type         AS EVENT_TYPE,
    e.from_status        AS FROM_STATUS,
    e.to_status          AS TO_STATUS,
    e.occurred_at        AS OCCURRED_AT,
    e.actor_username     AS ACTOR_USERNAME,
    e.origin             AS ORIGIN,
    e.reason_code        AS REASON_CODE,
    e.comment            AS COMMENT,
    e.repair_description AS REPAIR_DESCRIPTION,
    e.repair_location    AS REPAIR_LOCATION,
    e.direct_run         AS DIRECT_RUN,
    e.source_system      AS SOURCE_SYSTEM
FROM repair_event e
JOIN repair_case c ON c.id = e.case_id
WHERE (%(serial)s = '' OR c.engine_serial LIKE %(serial)s || '%%')
  AND (%(date_from)s IS NULL OR e.occurred_at >= %(date_from)s)
  AND (%(date_to)s IS NULL OR e.occurred_at < %(date_to)s)
  AND (%(status)s = '' OR e.to_status = %(status)s)
  AND (%(direct_run)s = ''
       OR (%(direct_run)s = 'SIM' AND c.direct_run = TRUE)
       OR (%(direct_run)s = 'NAO' AND (c.direct_run = FALSE OR c.direct_run IS NULL)))
  AND (%(origins_count)s = 0
       OR c.origin IN (%(origins)s)
       OR EXISTS (SELECT 1
                    FROM repair_occurrence o
                   WHERE o.case_id = c.id
                     AND o.origin IN (%(origins)s)))
  AND (%(engine_types_count)s = 0 OR c.engine_type IN (%(engine_types)s))
ORDER BY e.occurred_at DESC, e.id DESC
LIMIT %(max_rows)s;
