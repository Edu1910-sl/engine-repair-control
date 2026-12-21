-- CaseEvents: linha do tempo da visita.
-- Parâmetros: case_id
SELECT
    e.id                 AS EVENT_ID,
    e.case_id            AS CASE_ID,
    e.sequence_number    AS SEQUENCE_NUMBER,
    e.event_type         AS EVENT_TYPE,
    e.from_status        AS FROM_STATUS,
    e.to_status          AS TO_STATUS,
    e.occurred_at        AS OCCURRED_AT,
    e.actor_username     AS ACTOR_USERNAME,
    e.origin             AS ORIGIN,
    e.reason_code        AS REASON_CODE,
    e.comment            AS COMMENT,
    e.repair_description AS REPAIR_DESCRIPTION,
    e.repair_location    AS REPAIR_LOCATION,
    e.direct_run         AS DIRECT_RUN,
    e.source_system      AS SOURCE_SYSTEM,
    e.source_record_id   AS SOURCE_RECORD_ID
FROM repair_event e
WHERE e.case_id = %(case_id)s
ORDER BY e.sequence_number;
