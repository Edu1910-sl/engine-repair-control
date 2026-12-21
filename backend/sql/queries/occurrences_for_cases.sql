-- OccurrencesForCases: desvios de várias visitas de uma vez (cards de uma página e histórico).
-- Parâmetros: case_ids (lista)
SELECT
    o.id          AS OCCURRENCE_ID,
    o.case_id     AS CASE_ID,
    o.origin      AS ORIGIN,
    o.description AS DESCRIPTION,
    o.created_at  AS CREATED_AT
FROM repair_occurrence o
WHERE o.case_id IN (%(case_ids)s)
ORDER BY o.case_id, o.created_at, o.id;
