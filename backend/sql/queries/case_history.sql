-- CaseHistory: aba CASOS do histórico.
-- Data inicial filtra a ABERTURA (>=), data final filtra o ENCERRAMENTO (< dia seguinte).
-- Origem encontra a visita pela origem da visita OU de qualquer ocorrência.
-- Parâmetros: serial, date_from, date_to, status, direct_run (''/SIM/NAO),
--             origins (lista), engine_types (lista), max_rows
SELECT
    c.id             AS CASE_ID,
    c.engine_serial  AS ENGINE_SERIAL,
    c.visit_number   AS VISIT_NUMBER,
    c.engine_type    AS ENGINE_TYPE,
    c.origin         AS ORIGIN,
    c.entry_mode     AS ENTRY_MODE,
    c.current_status AS CURRENT_STATUS,
    c.direct_run     AS DIRECT_RUN,
    c.rework_count   AS REWORK_COUNT,
    (SELECT e.repair_description
       FROM repair_event e
      WHERE e.case_id = c.id
        AND e.repair_description IS NOT NULL
        AND TRIM(e.repair_description) <> ''
      ORDER BY e.sequence_number DESC
      LIMIT 1)       AS REPAIR_SUMMARY,
    c.opened_at      AS OPENED_AT,
    c.closed_at      AS CLOSED_AT
FROM repair_case c
WHERE (%(serial)s = '' OR c.engine_serial LIKE %(serial)s || '%%')
  AND (%(date_from)s IS NULL OR c.opened_at >= %(date_from)s)
  AND (%(date_to)s IS NULL OR c.closed_at < %(date_to)s)
  AND (%(status)s = '' OR c.current_status = %(status)s)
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
ORDER BY c.opened_at DESC, c.id DESC
LIMIT %(max_rows)s;
