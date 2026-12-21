-- CaseById: a visita completa (dock de detalhes).
-- Parâmetros: case_id
SELECT
    c.id                     AS CASE_ID,
    c.engine_serial          AS ENGINE_SERIAL,
    c.visit_number           AS VISIT_NUMBER,
    c.entry_mode             AS ENTRY_MODE,
    c.current_status         AS CURRENT_STATUS,
    c.current_status_at      AS STATUS_AT,
    c.engine_type            AS ENGINE_TYPE,
    c.origin                 AS ORIGIN,
    c.opened_at              AS OPENED_AT,
    c.closed_at              AS CLOSED_AT,
    c.first_repaired_at      AS FIRST_REPAIRED_AT,
    c.last_repaired_at       AS LAST_REPAIRED_AT,
    c.ok_at                  AS OK_AT,
    c.rework_count           AS REWORK_COUNT,
    c.direct_run             AS DIRECT_RUN,
    c.line_exit_due_at       AS LINE_EXIT_DUE_AT,
    c.line_time_left_seconds AS LINE_TIME_LEFT_SECONDS,
    c.created_by             AS CREATED_BY,
    c.created_at             AS CREATED_AT,
    c.updated_by             AS UPDATED_BY,
    c.updated_at             AS UPDATED_AT,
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
WHERE c.id = %(case_id)s;
