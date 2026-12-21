-- HistoryEngineTypes: opções do filtro de tipo de motor.
SELECT DISTINCT c.engine_type AS OPTION_VALUE
FROM repair_case c
WHERE c.engine_type IS NOT NULL
  AND c.engine_type <> ''
ORDER BY 1;
