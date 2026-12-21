-- DashboardSummary: contadores dos 4 KPIs do painel, respeitando os filtros da tela.
-- Parâmetros: search, engine_type, origin, today_start, tomorrow_start
SELECT
    COUNT(CASE WHEN c.closed_at IS NULL AND c.current_status = 'NOK' THEN 1 END)       AS NOK_COUNT,
    COUNT(CASE WHEN c.closed_at IS NULL AND c.current_status = 'IN_REPAIR' THEN 1 END) AS IN_REPAIR_COUNT,
    COUNT(CASE WHEN c.closed_at IS NULL AND c.current_status = 'REPAIRED' THEN 1 END)  AS REPAIRED_COUNT,
    COUNT(CASE WHEN c.current_status = 'OK'
                AND c.ok_at >= %(today_start)s
                AND c.ok_at <  %(tomorrow_start)s THEN 1 END)                          AS OK_TODAY_COUNT,
    MIN(CASE WHEN c.closed_at IS NULL THEN c.opened_at END)                             AS OLDEST_OPEN_AT
FROM repair_case c
WHERE (%(search)s = '' OR c.engine_serial LIKE '%%' || %(search)s || '%%')
  AND (%(engine_type)s = '' OR c.engine_type = %(engine_type)s)
  AND (%(origin)s = ''
       OR c.origin = %(origin)s
       OR EXISTS (SELECT 1
                    FROM repair_occurrence o
                   WHERE o.case_id = c.id
                     AND o.origin = %(origin)s));
