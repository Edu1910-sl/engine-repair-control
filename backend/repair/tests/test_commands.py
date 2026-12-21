"""Regras de negócio dos comandos: máquina de estados, idempotência, concorrência e NDR."""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase

from repair import constants as C
from repair.models import LineSnapshot, RepairCase, RepairEvent, RepairOccurrence
from repair.services import commands, telemetry

from .factories import (
    ACTOR,
    NOW,
    approve,
    at,
    closed_case,
    complete,
    fail_test,
    ok,
    open_nok,
    start,
)


def events(case_id: int) -> list[str]:
    return list(
        RepairEvent.objects.filter(case_id=case_id).order_by("sequence_number").values_list("event_type", flat=True)
    )


class OpenCaseTests(TestCase):
    def test_opens_nok_visit_with_event_and_occurrence(self):
        result = open_nok("tst000001 ", origin="QG1")
        case = RepairCase.objects.get(pk=result.case_id)
        self.assertEqual(result.result_code, C.RESULT_OK)
        self.assertEqual(result.action, C.ACTION_OPENED)
        self.assertEqual(result.row_version, "0000000000000001")
        self.assertEqual(case.engine_serial, "TST000001")
        self.assertEqual((case.current_status, case.visit_number, case.rework_count), (C.NOK, 1, 0))
        self.assertEqual(case.entry_mode, C.ENTRY_LOCAL_NOK)
        self.assertIsNone(case.closed_at)
        self.assertEqual(events(case.pk), [C.EVENT_CASE_OPENED])
        occurrence = RepairOccurrence.objects.get(case=case)
        self.assertEqual((occurrence.origin, occurrence.description), ("QG1", "Vazamento de óleo no cárter"))

    def test_origin_aliases_and_after_sales_entry_mode(self):
        hot = open_nok("TST000002", origin="Teste a quente")
        after_sales = open_nok("TST000003", origin="garantia")
        self.assertEqual(RepairCase.objects.get(pk=hot.case_id).origin, "TESTE_QUENTE")
        case = RepairCase.objects.get(pk=after_sales.case_id)
        self.assertEqual((case.origin, case.entry_mode), ("POS_VENDA", C.ENTRY_AFTER_SALES))

    def test_validation_errors_write_nothing(self):
        cases = [
            {"engine_serial": "AB1"},
            {"engine_serial": "ABC-1234"},
            {"engine_serial": "ÇÃO12345"},
            {"occurrence": "   "},
            {"origin": ""},
            {"engine_type": "X" * 60},
            {"idempotency_key": "não-é-uuid"},
        ]
        for override in cases:
            with self.subTest(override=override):
                params = {
                    "engine_serial": "TST000010",
                    "engine_type": "1.6 FLEX",
                    "origin": "QG1",
                    "occurrence": "Falha",
                    "actor_username": ACTOR,
                    "now": NOW,
                    **override,
                }
                result = commands.open_case(**params)
                self.assertFalse(result.success)
                self.assertEqual(result.result_code, C.RESULT_VALIDATION)
                self.assertEqual(result.http_status, 400)
        self.assertFalse(RepairCase.objects.exists())

    def test_one_open_visit_per_engine(self):
        open_nok("TST000001")
        second = commands.open_case(
            engine_serial="TST000001", engine_type="", origin="QG2", occurrence="Outra", actor_username=ACTOR, now=NOW
        )
        self.assertEqual(second.result_code, C.RESULT_OPEN_CASE_EXISTS)
        self.assertEqual(second.http_status, 409)

    def test_same_key_is_duplicate_not_a_second_write(self):
        key = uuid.uuid4()
        first = open_nok("TST000001", idempotency_key=key)
        again = commands.open_case(
            engine_serial="TST000001",
            engine_type="",
            origin="QG1",
            occurrence="x",
            actor_username=ACTOR,
            idempotency_key=str(key),
            now=NOW,
        )
        self.assertTrue(again.success)
        self.assertEqual(again.result_code, C.RESULT_DUPLICATE)
        self.assertEqual(again.case_id, first.case_id)
        self.assertEqual(RepairCase.objects.count(), 1)

    def test_new_visit_number_after_closing(self):
        closed_case("TST000001")
        reopened = open_nok("TST000001", now=at(60))
        self.assertEqual(reopened.visit_number, 2)

    def test_timer_origin_freezes_line_exit_deadline(self):
        telemetry.save_snapshot(
            {
                "readAt": (NOW - timedelta(seconds=10)).isoformat(),
                "lines": {"FINAL": {"running": True, "taktSeconds": 118, "timeLeftSeconds": 200}},
            },
            now=NOW,
        )
        result = open_nok("TST000001", origin="FINAL")
        case = RepairCase.objects.get(pk=result.case_id)
        self.assertEqual(case.line_time_left_seconds, 190)
        self.assertEqual(case.line_exit_due_at, NOW + timedelta(seconds=190 + 120))

    def test_timer_without_fresh_reading_has_no_deadline(self):
        self.assertFalse(LineSnapshot.objects.exists())
        no_reading = RepairCase.objects.get(pk=open_nok("TST000001", origin="FINAL").case_id)
        self.assertIsNone(no_reading.line_exit_due_at)
        telemetry.save_snapshot({"readAt": NOW.isoformat(), "lines": {"FINAL": {"timeLeftSeconds": 200}}}, now=NOW)
        old_deviation = commands.open_case(
            engine_serial="TST000002",
            engine_type="",
            origin="FINAL",
            occurrence="Atrasado",
            actor_username=ACTOR,
            now=NOW,
            detected_at=NOW - timedelta(minutes=10),
        )
        self.assertIsNone(RepairCase.objects.get(pk=old_deviation.case_id).line_exit_due_at)


class TransitionTests(TestCase):
    def test_happy_path_closes_visit(self):
        opened = open_nok()
        started = start(opened, at(5))
        self.assertEqual(started.message, "Reparo iniciado: motor EM REPARO.")
        repaired = complete(started, direct_run=True, now=at(30))
        self.assertTrue(repaired.direct_run_applied)
        self.assertFalse(repaired.ndr_kept)
        finished = approve(repaired, at(45))
        self.assertEqual(finished.current_status, C.OK)
        case = RepairCase.objects.get(pk=opened.case_id)
        self.assertEqual(case.closed_at, at(45))
        self.assertEqual(case.ok_at, at(45))
        self.assertEqual(case.first_repaired_at, at(30))
        self.assertTrue(case.direct_run)
        self.assertEqual(case.row_version, 4)
        self.assertEqual(
            events(case.pk),
            [
                C.EVENT_CASE_OPENED,
                C.EVENT_REPAIR_STARTED,
                C.EVENT_REPAIR_COMPLETED,
                C.EVENT_TEST_APPROVED,
            ],
        )

    def test_stale_row_version_is_a_conflict(self):
        opened = open_nok()
        start(opened)
        result = commands.start_repair(opened.case_id, opened.row_version, ACTOR, now=NOW)
        self.assertEqual(result.result_code, C.RESULT_CONFLICT)
        self.assertEqual(result.http_status, 409)
        self.assertEqual(result.row_version, "0000000000000002")

    def test_invalid_transition(self):
        opened = open_nok()
        result = commands.confirm_ok(opened.case_id, opened.row_version, ACTOR, now=NOW)
        self.assertEqual(result.result_code, C.RESULT_INVALID_TRANSITION)
        self.assertIn("NOK → OK", result.message)
        raw = commands.transition_case(opened.case_id, C.OK, opened.row_version, ACTOR, comment="sem motivo", now=NOW)
        self.assertEqual(raw.result_code, C.RESULT_INVALID_TRANSITION)

    def test_closed_and_missing_cases(self):
        done = closed_case()
        closed = commands.start_repair(done.case_id, done.row_version, ACTOR, now=NOW)
        self.assertEqual(closed.result_code, C.RESULT_CASE_CLOSED)
        missing = commands.start_repair(999_999, "0000000000000001", ACTOR, now=NOW)
        self.assertEqual((missing.result_code, missing.http_status), (C.RESULT_CASE_NOT_FOUND, 404))

    def test_input_validation(self):
        opened = open_nok()
        self.assertEqual(commands.start_repair("abc", opened.row_version, ACTOR).result_code, C.RESULT_VALIDATION)
        self.assertEqual(commands.start_repair(opened.case_id, "123", ACTOR).result_code, C.RESULT_VALIDATION)
        self.assertEqual(
            commands.start_repair(opened.case_id, opened.row_version, " ").result_code, C.RESULT_VALIDATION
        )
        started = start(opened)
        no_choice = commands.complete_repair(started.case_id, started.row_version, "Reparo", None, ACTOR)
        self.assertEqual(no_choice.message, "Informe o Direct Run (Sim ou Não).")
        no_text = commands.complete_repair(started.case_id, started.row_version, "  ", True, ACTOR)
        self.assertEqual(no_text.message, "Descreva o reparo realizado.")
        wrong_target = commands.transition_case(opened.case_id, C.OK, started.row_version, ACTOR, direct_run=True)
        self.assertEqual(wrong_target.message, "Direct Run só pode ser informado na conclusão do reparo.")

    def test_return_to_nok_counts_rework(self):
        repaired = complete(start(open_nok()))
        missing_reason = commands.return_to_nok(repaired.case_id, repaired.row_version, "", ACTOR)
        self.assertEqual(missing_reason.result_code, C.RESULT_VALIDATION)
        returned = fail_test(repaired)
        case = RepairCase.objects.get(pk=returned.case_id)
        self.assertEqual((case.current_status, case.rework_count), (C.NOK, 1))
        event = RepairEvent.objects.filter(case=case).latest("sequence_number")
        self.assertEqual((event.event_type, event.comment), (C.EVENT_TEST_FAILED, "Ruído no teste a quente"))

    def test_duplicate_and_reused_keys(self):
        first = open_nok("TST000001")
        other = open_nok("TST000002")
        key = uuid.uuid4()
        started = ok(commands.start_repair(first.case_id, first.row_version, ACTOR, idempotency_key=key, now=NOW))
        again = commands.start_repair(first.case_id, first.row_version, ACTOR, idempotency_key=key, now=NOW)
        self.assertEqual((again.result_code, again.row_version), (C.RESULT_DUPLICATE, started.row_version))
        reused = commands.start_repair(other.case_id, other.row_version, ACTOR, idempotency_key=key, now=NOW)
        self.assertEqual(reused.result_code, C.RESULT_VALIDATION)
        self.assertEqual(RepairEvent.objects.filter(idempotency_key=key).count(), 1)


class DirectOkTests(TestCase):
    def test_requires_rework_and_justification(self):
        opened = open_nok()
        without_rework = commands.direct_ok(opened.case_id, opened.row_version, "Liberado pela engenharia", ACTOR)
        self.assertEqual(without_rework.result_code, C.RESULT_NOT_ALLOWED)
        returned = fail_test(complete(start(opened)))
        short = commands.direct_ok(returned.case_id, returned.row_version, "curto", ACTOR)
        self.assertEqual(short.result_code, C.RESULT_VALIDATION)
        done = ok(
            commands.direct_ok(returned.case_id, returned.row_version, "Liberado pela engenharia", ACTOR, now=NOW)
        )
        self.assertEqual(done.current_status, C.OK)
        event = RepairEvent.objects.filter(case_id=done.case_id).latest("sequence_number")
        self.assertEqual((event.event_type, event.reason_code), (C.EVENT_DIRECT_OK, C.REASON_DIRECT_OK))


class NdrTests(TestCase):
    def test_no_on_any_visit_locks_direct_run(self):
        first = complete(start(open_nok("TST000001")), direct_run=False)
        self.assertFalse(first.direct_run_applied)
        approve(first)
        self.assertIsNotNone(commands.engine_has_ndr("TST000001"))
        second = complete(start(open_nok("TST000001", now=at(60))), direct_run=True)
        self.assertFalse(second.direct_run_applied)
        self.assertTrue(second.ndr_kept)
        self.assertFalse(RepairCase.objects.get(pk=second.case_id).direct_run)

    def test_yes_does_not_lock(self):
        repaired = complete(start(open_nok()), direct_run=True)
        self.assertIsNone(commands.engine_has_ndr("TST000001"))
        again = complete(start(fail_test(repaired)), direct_run=False)
        self.assertFalse(again.direct_run_applied)


class OccurrenceAndCommentTests(TestCase):
    def test_occurrence_keeps_status_and_row_version(self):
        opened = open_nok(origin="QG1")
        added = ok(
            commands.add_occurrence(
                opened.case_id, "Parafuso faltando", opened.row_version, ACTOR, origin="cabeçote", now=NOW
            )
        )
        self.assertEqual(added.row_version, opened.row_version)
        default_origin = ok(commands.add_occurrence(opened.case_id, "Outra", opened.row_version, ACTOR, now=NOW))
        self.assertEqual(default_origin.current_status, C.NOK)
        origins = list(
            RepairOccurrence.objects.filter(case_id=opened.case_id).order_by("id").values_list("origin", flat=True)
        )
        self.assertEqual(origins, ["QG1", "CABECOTE", "QG1"])

    def test_occurrence_not_allowed_after_repair(self):
        repaired = complete(start(open_nok()))
        result = commands.add_occurrence(repaired.case_id, "Novo defeito", repaired.row_version, ACTOR)
        self.assertEqual(result.result_code, C.RESULT_OCCURRENCE_NOT_ALLOWED)

    def test_comment_on_open_and_closed_visits(self):
        opened = open_nok()
        ok(commands.add_comment(opened.case_id, "Aguardando peça", ACTOR, now=NOW))
        self.assertEqual(commands.add_comment(opened.case_id, " ", ACTOR).result_code, C.RESULT_VALIDATION)
        done = closed_case("TST000002")
        self.assertEqual(commands.add_comment(done.case_id, "Depois", ACTOR).result_code, C.RESULT_CASE_CLOSED)
        self.assertEqual(events(opened.case_id), [C.EVENT_CASE_OPENED, C.EVENT_COMMENT_ADDED])


class RegisterDeviationTests(TestCase):
    def deviation(self, serial="TST000001", origin="QG1", text="Torque fora", key=None):
        return commands.register_deviation(
            engine_serial=serial,
            engine_type="1.6 FLEX",
            origin=origin,
            description=text,
            actor_username=ACTOR,
            idempotency_key=key,
            now=NOW,
        )

    def test_opens_when_no_open_visit(self):
        result = ok(self.deviation())
        self.assertEqual((result.action, result.created_now), (C.ACTION_OPENED, True))

    def test_adds_occurrence_in_nok_and_in_repair(self):
        opened = ok(self.deviation())
        second = ok(self.deviation(origin="QG2"))
        self.assertEqual((second.action, second.current_status), (C.ACTION_OCCURRENCE_ADDED, C.NOK))
        start(opened)
        third = ok(self.deviation(origin="FINAL"))
        self.assertEqual((third.action, third.current_status), (C.ACTION_OCCURRENCE_ADDED, C.IN_REPAIR))
        self.assertEqual(RepairOccurrence.objects.filter(case_id=opened.case_id).count(), 3)

    def test_returns_repaired_engine_to_nok_in_one_transaction(self):
        repaired = complete(start(ok(self.deviation())))
        key = uuid.uuid4()
        result = ok(self.deviation(origin="TESTE_QUENTE", text="Ruído", key=key))
        self.assertEqual((result.action, result.current_status), (C.ACTION_RETURNED_TO_NOK, C.NOK))
        case = RepairCase.objects.get(pk=repaired.case_id)
        self.assertEqual(case.rework_count, 1)
        self.assertEqual(events(case.pk)[-2:], [C.EVENT_TEST_FAILED, C.EVENT_OCCURRENCE_ADDED])
        retry = self.deviation(origin="TESTE_QUENTE", text="Ruído", key=key)
        self.assertEqual((retry.result_code, retry.action), (C.RESULT_DUPLICATE, C.ACTION_RETURNED_TO_NOK))
        self.assertEqual(RepairCase.objects.get(pk=case.pk).rework_count, 1)

    def test_retry_of_opening_is_duplicate(self):
        key = uuid.uuid4()
        ok(self.deviation(key=key))
        retry = self.deviation(key=key)
        self.assertEqual((retry.result_code, retry.action), (C.RESULT_DUPLICATE, C.ACTION_OPENED))
        self.assertEqual(RepairOccurrence.objects.count(), 1)

    def test_validation(self):
        self.assertEqual(self.deviation(text="").result_code, C.RESULT_VALIDATION)
        self.assertEqual(self.deviation(serial="12").result_code, C.RESULT_VALIDATION)


class ExternalRepairTests(TestCase):
    def external(self, **override):
        params = {
            "engine_serial": "TST000001",
            "engine_type": "2.0 TURBO",
            "origin": "AUDITORIA",
            "occurrence": "Ruído na polia",
            "repair_description": "Polia trocada",
            "repair_location": "oficina externa",
            "actor_username": ACTOR,
            "now": NOW,
            **override,
        }
        return commands.open_external_case(**params)

    def test_visit_starts_waiting_for_test(self):
        result = ok(self.external())
        case = RepairCase.objects.get(pk=result.case_id)
        self.assertEqual((case.current_status, case.entry_mode), (C.REPAIRED, C.ENTRY_EXTERNAL_REPAIRED))
        event = RepairEvent.objects.get(case=case)
        self.assertEqual((event.event_type, event.repair_location), (C.EVENT_EXTERNAL_REPAIR, "OFICINA EXTERNA"))
        self.assertEqual(approve(result).current_status, C.OK)

    def test_requires_repair_fields(self):
        self.assertEqual(self.external(repair_description="").result_code, C.RESULT_VALIDATION)
        self.assertEqual(self.external(repair_location=" ").result_code, C.RESULT_VALIDATION)


class DatabaseConstraintTests(TestCase):
    """Defesa em profundidade: o banco recusa estados que os comandos nunca gravariam."""

    def base(self, **override):
        values = {
            "engine_serial": "TST000001",
            "visit_number": 1,
            "entry_mode": C.ENTRY_LOCAL_NOK,
            "current_status": C.NOK,
            "current_status_at": NOW,
            "origin": "QG1",
            "opened_at": NOW,
            "created_by": ACTOR,
            "updated_by": ACTOR,
        }
        values.update(override)
        return values

    def assert_refused(self, **override):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RepairCase.objects.create(**self.base(**override))

    def test_constraints(self):
        RepairCase.objects.create(**self.base())
        self.assert_refused(visit_number=2)  # segunda visita aberta do mesmo motor
        self.assert_refused(engine_serial="TST000002", current_status="PERDIDO")
        self.assert_refused(engine_serial="TST000003", current_status=C.OK)  # OK sem encerramento
        self.assert_refused(engine_serial="ABC")
        self.assert_refused(engine_serial="TST000004", visit_number=0)
