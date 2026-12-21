-- OpenEngines: motores com visita aberta (consumido pelo simulador/chão de fábrica
-- para marcar na fila de sequenciamento quem está retido na mecânica).
SELECT
    c.id             AS CASE_ID,
    c.engine_serial  AS ENGINE_SERIAL,
    c.current_status AS CURRENT_STATUS
FROM repair_case c
WHERE c.closed_at IS NULL
ORDER BY c.opened_at, c.id;
