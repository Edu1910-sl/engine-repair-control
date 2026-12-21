-- Esquema do Engine Repair Control para SQLite (desenvolvimento e testes).
-- GERADO a partir das migrações do Django: python manage.py sqlmigrate repair 0001
-- A fonte da verdade são as migrações (repair/migrations); este arquivo é referência.

BEGIN;

--
-- Create model LineSnapshot
--
CREATE TABLE "line_snapshot" (
    "id" integer NOT NULL PRIMARY KEY AUTOINCREMENT,
    "source" varchar(60) NOT NULL,
    "read_at" datetime NOT NULL,
    "received_at" datetime NOT NULL,
    "payload" text NOT NULL CHECK ((JSON_VALID("payload") OR "payload" IS NULL))
);

--
-- Create model RepairCase
--
CREATE TABLE "repair_case" (
    "id" integer NOT NULL PRIMARY KEY AUTOINCREMENT,
    "engine_serial" varchar(15) NOT NULL,
    "visit_number" integer unsigned NOT NULL CHECK ("visit_number" >= 0),
    "entry_mode" varchar(30) NOT NULL,
    "current_status" varchar(20) NOT NULL,
    "current_status_at" datetime NOT NULL,
    "engine_type" varchar(50) NULL,
    "origin" varchar(50) NOT NULL,
    "opened_at" datetime NOT NULL,
    "closed_at" datetime NULL,
    "first_repaired_at" datetime NULL,
    "last_repaired_at" datetime NULL,
    "ok_at" datetime NULL,
    "rework_count" integer unsigned NOT NULL CHECK ("rework_count" >= 0),
    "direct_run" bool NULL,
    "line_exit_due_at" datetime NULL,
    "line_time_left_seconds" integer unsigned NULL CHECK ("line_time_left_seconds" >= 0),
    "created_by" varchar(100) NOT NULL,
    "created_at" datetime NOT NULL,
    "updated_by" varchar(100) NOT NULL,
    "updated_at" datetime NOT NULL,
    "row_version" bigint unsigned NOT NULL CHECK ("row_version" >= 0),
    CONSTRAINT "ux_repair_case_engine_visit" UNIQUE ("engine_serial", "visit_number"),
    CONSTRAINT "ck_repair_case_status" CHECK ("current_status" IN ('NOK', 'IN_REPAIR', 'REPAIRED', 'OK')),
    CONSTRAINT "ck_repair_case_entry_mode" CHECK ("entry_mode" IN ('LOCAL_NOK', 'AFTER_SALES', 'EXTERNAL_REPAIRED')),
    CONSTRAINT "ck_repair_case_closed_state" CHECK ((("closed_at" IS NULL AND "current_status" IN ('NOK', 'IN_REPAIR', 'REPAIRED') AND "ok_at" IS NULL) OR ("closed_at" IS NOT NULL AND "current_status" = 'OK' AND "ok_at" IS NOT NULL))),
    CONSTRAINT "ck_repair_case_serial_length" CHECK ((LENGTH("engine_serial") >= 6 AND LENGTH("engine_serial") <= 15)),
    CONSTRAINT "ck_repair_case_visit_number" CHECK ("visit_number" >= 1)
);

--
-- Create model IntegrationMessage
--
CREATE TABLE "integration_message" (
    "id" integer NOT NULL PRIMARY KEY AUTOINCREMENT,
    "source_system" varchar(60) NOT NULL,
    "source_record_id" varchar(100) NOT NULL,
    "received_at" datetime NOT NULL,
    "last_attempt_at" datetime NOT NULL,
    "attempts" integer unsigned NOT NULL CHECK ("attempts" >= 0),
    "action" varchar(30) NOT NULL,
    "result_code" varchar(40) NOT NULL,
    "message" varchar(400) NULL,
    "payload" text NOT NULL CHECK ((JSON_VALID("payload") OR "payload" IS NULL)),
    "case_id" bigint NULL REFERENCES "repair_case" ("id") DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT "ux_integration_message_source" UNIQUE ("source_system", "source_record_id")
);

--
-- Create model RepairEvent
--
CREATE TABLE "repair_event" (
    "id" integer NOT NULL PRIMARY KEY AUTOINCREMENT,
    "sequence_number" integer unsigned NOT NULL CHECK ("sequence_number" >= 0),
    "event_type" varchar(60) NOT NULL,
    "from_status" varchar(20) NULL,
    "to_status" varchar(20) NULL,
    "occurred_at" datetime NOT NULL,
    "actor_username" varchar(100) NOT NULL,
    "origin" varchar(50) NULL,
    "reason_code" varchar(60) NULL,
    "comment" text NULL,
    "repair_description" text NULL,
    "repair_location" varchar(50) NULL,
    "direct_run" bool NULL,
    "source_system" varchar(60) NOT NULL,
    "source_record_id" varchar(100) NULL,
    "idempotency_key" char(32) NOT NULL UNIQUE,
    "created_at" datetime NOT NULL,
    "case_id" bigint NOT NULL REFERENCES "repair_case" ("id") DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT "ux_repair_event_case_seq" UNIQUE ("case_id", "sequence_number")
);

--
-- Create model RepairOccurrence
--
CREATE TABLE "repair_occurrence" (
    "id" integer NOT NULL PRIMARY KEY AUTOINCREMENT,
    "origin" varchar(50) NOT NULL,
    "description" text NOT NULL,
    "source_system" varchar(60) NOT NULL,
    "source_record_id" varchar(100) NULL,
    "created_by" varchar(100) NOT NULL,
    "created_at" datetime NOT NULL,
    "idempotency_key" char(32) NOT NULL UNIQUE,
    "case_id" bigint NOT NULL REFERENCES "repair_case" ("id") DEFERRABLE INITIALLY DEFERRED
);

CREATE UNIQUE INDEX "ux_repair_case_open_engine" ON "repair_case" ("engine_serial") WHERE "closed_at" IS NULL;

CREATE INDEX "ix_repair_case_queue" ON "repair_case" ("current_status", "current_status_at");

CREATE INDEX "ix_repair_case_ok_at" ON "repair_case" ("ok_at");

CREATE INDEX "ix_repair_case_opened_at" ON "repair_case" ("opened_at");

CREATE INDEX "integration_message_case_id_400de0a6" ON "integration_message" ("case_id");

CREATE INDEX "repair_event_case_id_77eeec5b" ON "repair_event" ("case_id");

CREATE INDEX "ix_repair_event_occurred_at" ON "repair_event" ("occurred_at");

CREATE INDEX "ix_repair_event_type_at" ON "repair_event" ("event_type", "occurred_at");

CREATE INDEX "repair_occurrence_case_id_0b31132f" ON "repair_occurrence" ("case_id");

CREATE INDEX "ix_repair_occurrence_case" ON "repair_occurrence" ("case_id", "created_at");
COMMIT;
