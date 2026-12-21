-- HistoryOrigins: opções do filtro de origem (da visita e de qualquer ocorrência).
SELECT x.origin AS OPTION_VALUE
FROM (
    SELECT c.origin AS origin FROM repair_case c
    UNION
    SELECT o.origin AS origin FROM repair_occurrence o
) x
WHERE x.origin IS NOT NULL
  AND x.origin <> ''
ORDER BY 1;
