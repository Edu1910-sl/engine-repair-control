"""Chegada automática à mecânica: decisão pura e ciclo completo (OFF / DRY_RUN / ON)."""

from __future__ import annotations

import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from repair import catalog
from repair import constants as C
from repair.models import RepairCase, RepairEvent
from repair.services import auto_arrival

from .factories import NOW, at, complete, fail_test, line_snapshot, open_nok, queue_item, start


def row(**values):
    base = {
        "CASE_ID": 1,
        "ENGINE_SERIAL": "TST000001",
        "VISIT_NUMBER": 1,
        "CURRENT_STATUS": C.NOK,
        "REWORK_COUNT": 0,
        "ENTRY_MODE": C.ENTRY_LOCAL_NOK,
        "ORIGIN": "TESTE_FRIO",
        "OPENED_AT": NOW,
        "LINE_EXIT_DUE_AT": None,
    }
    base.update(values)
    return base


class DecideTests(SimpleTestCase):
    def test_reasons(self):
        later = NOW + timedelta(minutes=10)  # TESTE_FRIO chega em 5 min
        cases = [
            (row(), later, None, ("MOVE", "LINE_EXIT_DUE")),
            (row(), NOW + timedelta(minutes=1), None, ("SKIP", "NOT_DUE")),
            (row(CURRENT_STATUS=C.IN_REPAIR), later, None, ("SKIP", "NOT_NOK")),
            (row(REWORK_COUNT=1), later, None, ("SKIP", "REWORK")),
            (row(REWORK_COUNT="1"), later, None, ("SKIP", "INVALID_REWORK_COUNT")),
            (row(ENTRY_MODE=C.ENTRY_EXTERNAL_REPAIRED), later, None, ("SKIP", "EXTERNAL_REPAIR")),
            (row(ORIGIN="MANUAL"), later, None, ("SKIP", "UNTIMED_ORIGIN")),
            (row(ORIGIN="DESCONHECIDA"), later, None, ("SKIP", "UNTIMED_ORIGIN")),
            (row(OPENED_AT="ontem"), later, None, ("SKIP", "INVALID_DATE")),
            (row(), later, NOW + timedelta(seconds=1), ("SKIP", "BEFORE_CUTOFF")),
            (row(ORIGIN="FINAL"), later, None, ("SKIP", "LINE_TIMER_NOT_STARTED")),
        ]
        for case, now, cutoff, expected in cases:
            with self.subTest(case=case, now=now):
                self.assertEqual(auto_arrival.decide(case, {}, now, cutoff), expected)

    def test_engine_held_in_sequence_is_not_moved(self):
        snapshot = line_snapshot(read_at=NOW + timedelta(minutes=10), queue=[queue_item("TST000001", 40, held=True)])
        self.assertEqual(
            auto_arrival.decide(row(), snapshot, NOW + timedelta(minutes=10), None), ("SKIP", "HELD_IN_SEQUENCE")
        )

    def test_parse_cutoff(self):
        self.assertIsNone(auto_arrival.parse_cutoff(""))
        parsed = auto_arrival.parse_cutoff("2026-03-10 08:00:00")
        self.assertEqual(timezone.localtime(parsed).hour, 8)
        self.assertEqual(auto_arrival.parse_cutoff("2026-03-10T11:00:00Z"), NOW - timedelta(hours=2))
        with self.assertRaises(ValueError):
            auto_arrival.parse_cutoff("amanhã")

    def test_command_id_is_stable(self):
        self.assertEqual(str(auto_arrival.command_id(1, 1)), "ea051f13-6037-5755-a4e5-314ab9edfe92")


@override_settings(ERC_AUTO_ARRIVAL_SINCE="")
class RunCycleTests(TestCase):
    def setUp(self):
        self.due = open_nok("TST000001", origin="TESTE_FRIO", now=at(-30))
        self.not_due = open_nok("TST000002", origin="TESTE_QUENTE", now=at(-2))
        self.manual = open_nok("TST000003", origin="MANUAL", now=at(-60))
        self.rework = fail_test(complete(start(open_nok("TST000004", origin="QG1", now=at(-90)))))

    def test_off_does_nothing(self):
        self.assertEqual(
            auto_arrival.run_cycle(NOW, "OFF"),
            {"mode": "OFF", "moved": 0, "wouldMove": 0, "errors": 0, "skippedByReason": {}},
        )

    def test_dry_run_only_reports(self):
        with self.assertLogs("repair.auto_arrival", "INFO"):
            summary = auto_arrival.run_cycle(NOW, "DRY_RUN")
        self.assertEqual((summary["wouldMove"], summary["moved"]), (1, 0))
        self.assertEqual(RepairCase.objects.get(pk=self.due.case_id).current_status, C.NOK)

    def test_on_moves_due_engines_once(self):
        with self.assertLogs("repair.auto_arrival", "INFO"):
            summary = auto_arrival.run_cycle(NOW, "ON")
        self.assertEqual(summary["moved"], 1)
        self.assertEqual(summary["skippedByReason"], {"NOT_DUE": 1, "UNTIMED_ORIGIN": 1, "REWORK": 1})
        event = RepairEvent.objects.get(case_id=self.due.case_id, event_type=C.EVENT_REPAIR_STARTED)
        self.assertEqual((event.actor_username, event.source_system), (C.ACTOR_AUTO_ARRIVAL, C.SOURCE_AUTO_ARRIVAL))
        self.assertEqual(event.idempotency_key, auto_arrival.command_id(self.due.case_id, 1))
        again = auto_arrival.run_cycle(NOW, "ON")
        self.assertEqual(again["moved"], 0)

    def test_cycle_limit(self):
        open_nok("TST000005", origin="TESTE_FRIO", now=at(-20))
        limits = {**catalog.get_catalog().auto_arrival, "maxMovesPerCycle": 1}
        with (
            mock.patch.dict(catalog.get_catalog().raw, {"autoArrival": limits}),
            self.assertLogs("repair.auto_arrival", "INFO"),
        ):
            summary = auto_arrival.run_cycle(NOW, "ON")
        self.assertEqual((summary["moved"], summary["skippedByReason"]["CYCLE_LIMIT"]), (1, 1))

    def test_guards(self):
        with self.assertLogs("repair.auto_arrival", "WARNING"):
            self.assertEqual(auto_arrival.run_cycle(NOW, "TALVEZ")["skippedByReason"], {"INVALID_MODE": 1})
        with self.settings(ERC_AUTO_ARRIVAL_SINCE="xx"), self.assertLogs("repair.auto_arrival", "WARNING"):
            self.assertEqual(auto_arrival.run_cycle(NOW, "ON")["skippedByReason"], {"INVALID_CUTOFF": 1})
        with self.settings(ERC_AUTO_ARRIVAL_SINCE=at(-10).isoformat()):
            summary = auto_arrival.run_cycle(NOW, "ON")
        self.assertEqual(summary["moved"], 0)
        self.assertEqual(summary["skippedByReason"]["BEFORE_CUTOFF"], 1)

    def test_management_command(self):
        out = StringIO()
        with self.assertLogs("repair.auto_arrival", "INFO"):
            call_command("run_auto_arrival", "--mode", "DRY_RUN", stdout=out)
        self.assertEqual(json.loads(out.getvalue())["mode"], "DRY_RUN")
