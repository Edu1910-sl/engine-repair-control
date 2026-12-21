-- EngineNdr: última conclusão de reparo marcada como NDR (Direct Run = Não) em qualquer visita do motor.
-- Um NDR explícito vale para sempre: o popup de conclusão trava o Direct Run em "Não".
-- Parâmetros: engine_serial
SELECT
    e.occurred_at  AS OCCURRED_AT,
    c.visit_number AS VISIT_NUMBER,
    c.id           AS CASE_ID
FROM repair_event e
JOIN repair_case c ON c.id = e.case_id
WHERE c.engine_serial = %(engine_serial)s
  AND e.event_type = 'REPAIR_COMPLETED'
  AND e.direct_run = FALSE
ORDER BY e.occurred_at DESC, e.id DESC
LIMIT 1;
