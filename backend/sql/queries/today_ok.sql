-- TodayOk: visitas encerradas como OK hoje (popup "OK do dia").
-- Parâmetros: search, engine_type, origin, today_start, tomorrow_start, page_size, offset
SELECT
    c.id            AS CASE_ID,
    c.engine_serial AS ENGINE_SERIAL,
    c.visit_number  AS VISIT_NUMBER,
    c.engine_type   AS ENGINE_TYPE,
    c.origin        AS ORIGIN,
    c.entry_mode    AS ENTRY_MODE,
    c.rework_count  AS REWORK_COUNT,
    c.direct_run    AS DIRECT_RUN,
    c.ok_at         AS OK_AT,
    c.updated_by    AS OK_BY
FROM repair_case c
WHERE c.current_status = 'OK'
  AND c.ok_at >= %(today_start)s
  AND c.ok_at <  %(tomorrow_start)s
  AND (%(search)s = '' OR c.engine_serial LIKE '%%' || %(search)s || '%%')
  AND (%(engine_type)s = '' OR c.engine_type = %(engine_type)s)
  AND (%(origin)s = ''
       OR c.origin = %(origin)s
       OR EXISTS (SELECT 1
                    FROM repair_occurrence o
                   WHERE o.case_id = c.id
                     AND o.origin = %(origin)s))
ORDER BY c.ok_at DESC, c.id DESC
LIMIT %(page_size)s OFFSET %(offset)s;
