-- OpenQueue: uma página de visitas abertas de um status (cards de uma coluna do painel).
-- Ordem: há mais tempo no status primeiro.
-- Parâmetros: status, search, engine_type, origin, page_size, offset
SELECT
    c.id                     AS CASE_ID,
    c.engine_serial          AS ENGINE_SERIAL,
    c.visit_number           AS VISIT_NUMBER,
    c.entry_mode             AS ENTRY_MODE,
    c.current_status         AS CURRENT_STATUS,
    c.rework_count           AS REWORK_COUNT,
    c.engine_type            AS ENGINE_TYPE,
    c.origin                 AS ORIGIN,
    c.opened_at              AS OPENED_AT,
    c.current_status_at      AS STATUS_AT,
    c.line_exit_due_at       AS LINE_EXIT_DUE_AT,
    c.line_time_left_seconds AS LINE_TIME_LEFT_SECONDS,
    c.row_version            AS ROW_VERSION,
    (SELECT o.description
       FROM repair_occurrence o
      WHERE o.case_id = c.id
      ORDER BY o.created_at DESC, o.id DESC
      LIMIT 1)               AS OCCURRENCE_SUMMARY,
    (SELECT e.repair_description
       FROM repair_event e
      WHERE e.case_id = c.id
        AND e.repair_description IS NOT NULL
        AND TRIM(e.repair_description) <> ''
      ORDER BY e.sequence_number DESC
      LIMIT 1)               AS REPAIR_SUMMARY,
    (SELECT MAX(e.occurred_at)
       FROM repair_event e
      WHERE e.case_id = c.id
        AND e.event_type = 'REPAIR_COMPLETED') AS LAST_REPAIR_COMPLETED_AT
FROM repair_case c
WHERE c.closed_at IS NULL
  AND c.current_status = %(status)s
  AND (%(search)s = '' OR c.engine_serial LIKE '%%' || %(search)s || '%%')
  AND (%(engine_type)s = '' OR c.engine_type = %(engine_type)s)
  AND (%(origin)s = ''
       OR c.origin = %(origin)s
       OR EXISTS (SELECT 1
                    FROM repair_occurrence o
                   WHERE o.case_id = c.id
                     AND o.origin = %(origin)s))
ORDER BY c.current_status_at ASC, c.id ASC
LIMIT %(page_size)s OFFSET %(offset)s;
