-- OpenCaseBySerial: visita aberta do motor, se houver (prévia do cadastro de NOK).
-- Parâmetros: engine_serial
SELECT
    c.id             AS CASE_ID,
    c.engine_serial  AS ENGINE_SERIAL,
    c.visit_number   AS VISIT_NUMBER,
    c.engine_type    AS ENGINE_TYPE,
    c.origin         AS ORIGIN,
    c.current_status AS CURRENT_STATUS,
    c.opened_at      AS OPENED_AT,
    c.row_version    AS ROW_VERSION
FROM repair_case c
WHERE c.engine_serial = %(engine_serial)s
  AND c.closed_at IS NULL
ORDER BY c.id DESC
LIMIT 1;
