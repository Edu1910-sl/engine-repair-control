-- CaseOccurrences: todos os desvios da visita (o dock mostra todos).
-- Parâmetros: case_id
SELECT
    o.id               AS OCCURRENCE_ID,
    o.case_id          AS CASE_ID,
    o.origin           AS ORIGIN,
    o.description      AS DESCRIPTION,
    o.source_system    AS SOURCE_SYSTEM,
    o.source_record_id AS SOURCE_RECORD_ID,
    o.created_by       AS CREATED_BY,
    o.created_at       AS CREATED_AT
FROM repair_occurrence o
WHERE o.case_id = %(case_id)s
ORDER BY o.created_at, o.id;
