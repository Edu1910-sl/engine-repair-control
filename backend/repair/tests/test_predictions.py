"""Previsões dos cards (funções puras) e validação da telemetria da linha."""

from __future__ import annotations

from datetime import datetime, timedelta

from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from repair import constants as C
from repair.services import predictions, telemetry

from .factories import NOW, line_snapshot, queue_item


def local(year, month, day, hour, minute=0) -> datetime:
    return timezone.make_aware(datetime(year, month, day, hour, minute), timezone.get_current_timezone())


def row(**values) -> dict:
    base = {
        "CASE_ID": 1,
        "ENGINE_SERIAL": "TST000001",
        "VISIT_NUMBER": 1,
        "ENGINE_TYPE": "1.6 FLEX",
        "ORIGIN": "QG1",
        "ENTRY_MODE": C.ENTRY_LOCAL_NOK,
        "CURRENT_STATUS": C.NOK,
        "STATUS_AT": NOW,
        "OPENED_AT": NOW,
        "CLOSED_AT": None,
        "REWORK_COUNT": 0,
        "ROW_VERSION": 1,
        "LINE_EXIT_DUE_AT": None,
        "LINE_TIME_LEFT_SECONDS": None,
        "OCCURRENCE_SUMMARY": "Torque fora",
        "REPAIR_SUMMARY": None,
        "LAST_REPAIR_COMPLETED_AT": None,
    }
    base.update(values)
    return base


class WorkWindowTests(SimpleTestCase):
    def test_adds_inside_window(self):
        self.assertEqual(predictions.add_seconds_in_work_window(local(2026, 3, 10, 10), 3600), local(2026, 3, 10, 11))

    def test_pauses_at_night(self):
        result = predictions.add_seconds_in_work_window(local(2026, 3, 10, 22, 55), 600)
        self.assertEqual(result, local(2026, 3, 11, 6, 5))

    def test_starts_at_window_opening(self):
        self.assertEqual(predictions.add_seconds_in_work_window(local(2026, 3, 10, 5), 60), local(2026, 3, 10, 6, 1))

    def test_invalid_input(self):
        self.assertIsNone(predictions.add_seconds_in_work_window(None, 10))
        self.assertIsNone(predictions.add_seconds_in_work_window(NOW, -1))


class LineExitTests(SimpleTestCase):
    def test_stations_uses_takt_from_opening(self):
        snapshot = line_snapshot(base_takt=100)
        forecast = predictions.line_prediction(row(ORIGIN="QG1"), snapshot, NOW + timedelta(minutes=10))
        self.assertEqual((forecast["lineMode"], forecast["exitSeconds"]), ("STATIONS", 1800))
        self.assertEqual(forecast["dueAt"], NOW + timedelta(seconds=1800))
        self.assertEqual((forecast["state"], forecast["minutes"]), ("AVAILABLE", 20))
        late = predictions.line_prediction(row(ORIGIN="QG1"), snapshot, NOW + timedelta(hours=1))
        self.assertEqual(late["state"], "DUE")

    def test_stations_without_takt(self):
        forecast = predictions.line_prediction(row(ORIGIN="QG2"), line_snapshot(base_takt=None), NOW)
        self.assertEqual((forecast["available"], forecast["reason"]), (False, "LINE_DATA_UNAVAILABLE"))

    def test_timer_uses_frozen_deadline(self):
        missing = predictions.line_prediction(row(ORIGIN="FINAL"), {}, NOW)
        self.assertEqual(missing["reason"], "LINE_TIMER_NOT_STARTED")
        due = NOW + timedelta(seconds=310)
        forecast = predictions.line_prediction(
            row(ORIGIN="FINAL", LINE_EXIT_DUE_AT=due, LINE_TIME_LEFT_SECONDS=190), {}, NOW
        )
        self.assertEqual((forecast["dueAt"], forecast["timeLeftSeconds"]), (due, 190))
        view = predictions.prediction_view(forecast, 0, C.NOK, NOW)
        self.assertEqual((view["value"], view["countdown"]), ("00:05:10", "HMS"))
        self.assertEqual(view["detail"], "Ciclo restante 190s no registro + 2 min")

    def test_fixed_and_none(self):
        fixed = predictions.line_prediction(row(ORIGIN="TESTE_FRIO"), {}, NOW)
        self.assertEqual(fixed["dueAt"], NOW + timedelta(seconds=300))
        view = predictions.prediction_view(fixed, 0, C.NOK, NOW)
        self.assertEqual((view["value"], view["detail"]), ("5 min", "Tempo fixo de 5 min desde o registro"))
        manual = predictions.line_prediction(row(ORIGIN="MANUAL"), {}, NOW)
        self.assertEqual(manual["reason"], "NO_LINE_TIMER")
        view = predictions.prediction_view(manual, 0, C.NOK, NOW)
        self.assertEqual((view["title"], view["value"]), ("SAÍDA ESTIMADA DA LINHA", "Previsão não disponível"))
        self.assertEqual(view["detail"], "Origem sem cronômetro até a mecânica")

    def test_rework_and_unknown_origin(self):
        rework = predictions.line_prediction(row(REWORK_COUNT=1), {}, NOW)
        self.assertEqual(rework["type"], "REWORK")
        self.assertEqual(predictions.prediction_view(rework, 1, C.NOK, NOW)["title"], "RETRABALHO")
        self.assertEqual(predictions.line_prediction(row(ORIGIN="XYZ"), {}, NOW)["reason"], "ORIGIN_NOT_MAPPED")
        self.assertEqual(predictions.line_prediction(row(REWORK_COUNT=-1), {}, NOW)["reason"], "INVALID_REWORK_COUNT")


class ReleaseTests(SimpleTestCase):
    def test_counts_engines_to_target_position(self):
        snapshot = line_snapshot(queue=[queue_item("TST000001", 41, held=True)])
        forecast = predictions.get_forecast(row(CURRENT_STATUS=C.IN_REPAIR), snapshot, NOW)
        self.assertEqual(forecast["type"], "RELEASE")
        self.assertEqual((forecast["motorsToTarget"], forecast["releaseSeconds"]), (11, 88 + 10 * 150))
        self.assertEqual(forecast["dueAt"], NOW + timedelta(seconds=1588))
        view = predictions.prediction_view(forecast, 0, C.IN_REPAIR, NOW)
        self.assertEqual(view["detail"], "Posição 41 | 11 motores até a pos. 30 | MECANICA/TESTE")
        self.assertEqual(view["value"], "00:26:28")

    def test_inside_target_is_due(self):
        snapshot = line_snapshot(queue=[queue_item("TST000001", 12, held=True)])
        forecast = predictions.release_prediction(row(CURRENT_STATUS=C.IN_REPAIR), snapshot, NOW)
        self.assertEqual((forecast["state"], forecast["releaseSeconds"]), ("DUE", 0))
        view = predictions.prediction_view(forecast, 0, C.IN_REPAIR, NOW)
        self.assertEqual(view["value"], "Prazo atingido")
        self.assertIn("Dentro das 30 primeiras", view["detail"])

    def test_unavailable_reasons(self):
        case = row(CURRENT_STATUS=C.IN_REPAIR)
        stale = line_snapshot(read_at=NOW - timedelta(seconds=120), queue=[queue_item("TST000001", 40)])
        self.assertEqual(predictions.release_prediction(case, stale, NOW)["reason"], "SNAPSHOT_STALE")
        self.assertEqual(predictions.release_prediction(case, line_snapshot(), NOW)["reason"], "SERIAL_NOT_FOUND")
        twice = line_snapshot(queue=[queue_item("TST000001", 40), queue_item("TST000001", 41)])
        self.assertEqual(predictions.release_prediction(case, twice, NOW)["reason"], "POSITION_INVALID")
        self.assertEqual(predictions.release_prediction(case, {}, NOW)["reason"], "SEQUENCE_UNAVAILABLE")

    def test_stopped_sequence(self):
        snapshot = line_snapshot(remaining=None, queue=[queue_item("TST000001", 32)])
        forecast = predictions.release_prediction(row(CURRENT_STATUS=C.IN_REPAIR), snapshot, NOW)
        self.assertTrue(forecast["stopped"])
        self.assertEqual(forecast["releaseSeconds"], 150)
        self.assertIn("Sequência parada", predictions.prediction_view(forecast, 0, C.IN_REPAIR, NOW)["detail"])

    def test_held_nok_or_repaired_engine_uses_release(self):
        held = line_snapshot(queue=[queue_item("TST000001", 50, held=True)])
        self.assertEqual(predictions.get_forecast(row(), held, NOW)["type"], "RELEASE")
        self.assertEqual(predictions.get_forecast(row(CURRENT_STATUS=C.REPAIRED), held, NOW)["type"], "RELEASE")
        not_held = line_snapshot(queue=[queue_item("TST000001", 50)])
        self.assertEqual(
            predictions.get_forecast(row(CURRENT_STATUS=C.REPAIRED), not_held, NOW)["state"], "NOT_APPLICABLE"
        )


class CardTests(SimpleTestCase):
    def occurrence(self, id_, origin, text, minutes):
        return {"id": id_, "origin": origin, "description": text, "created_at": NOW + timedelta(minutes=minutes)}

    def test_latest_per_origin_case_origin_first_max_three(self):
        items = [
            self.occurrence(1, "QG2", "Primeiro QG2", 1),
            self.occurrence(2, "QG1", "Antigo QG1", 0),
            self.occurrence(3, "FINAL", "Final", 2),
            self.occurrence(4, "QG1", "Novo QG1", 3),
            self.occurrence(5, "AUDITORIA", "Auditoria", 4),
        ]
        lines, more = predictions.card_occurrence_lines(row(ORIGIN="QG1"), items)
        self.assertEqual([line["description"] for line in lines], ["Novo QG1", "Primeiro QG2", "Final"])
        self.assertEqual(more, 1)

    def test_after_rework_only_new_deviations(self):
        completed = NOW + timedelta(minutes=10)
        items = [self.occurrence(1, "QG1", "Antes", 0), self.occurrence(2, "TESTE_QUENTE", "Depois", 20)]
        case = row(REWORK_COUNT=1, LAST_REPAIR_COMPLETED_AT=completed)
        lines, _ = predictions.card_occurrence_lines(case, items)
        self.assertEqual([line["description"] for line in lines], ["Depois"])
        nothing_new, _ = predictions.card_occurrence_lines(case, items[:1])
        self.assertEqual([line["description"] for line in nothing_new], ["Antes"])

    def test_card_texts_and_actions(self):
        nok = predictions.build_card(row(STATUS_AT=NOW - timedelta(minutes=75)), {}, NOW)
        self.assertTrue(nok["metaText"].startswith("ENTRADA 10/03 10:00 | NO STATUS 1h 15min"))
        self.assertEqual(nok["rowVersion"], "0000000000000001")
        self.assertTrue(nok["actions"]["startRepair"])
        self.assertFalse(nok["actions"]["directOk"])
        in_repair = predictions.build_card(row(CURRENT_STATUS=C.IN_REPAIR), {}, NOW)
        self.assertTrue(in_repair["metaText"].startswith("INÍCIO REPARO"))
        repaired = predictions.build_card(row(CURRENT_STATUS=C.REPAIRED, REPAIR_SUMMARY="Junta trocada"), {}, NOW)
        self.assertEqual(repaired["summaryText"], "Junta trocada")
        self.assertFalse(repaired["prediction"]["visible"])
        actions = predictions.available_actions(C.NOK, 1)
        self.assertTrue(actions["directOk"] and actions["addOccurrence"])
        self.assertFalse(any(predictions.available_actions(C.OK, 0, is_open=False).values()))


class LineTimerTests(SimpleTestCase):
    def test_start_line_timer_guards(self):
        snapshot = line_snapshot(read_at=NOW - timedelta(seconds=5), final_left=100)
        self.assertEqual(predictions.start_line_timer("FINAL", snapshot, NOW), (NOW + timedelta(seconds=215), 95))
        self.assertEqual(predictions.start_line_timer("QG1", snapshot, NOW), (None, None))
        stale = line_snapshot(read_at=NOW - timedelta(seconds=100))
        self.assertEqual(predictions.start_line_timer("FINAL", stale, NOW), (None, None))
        too_long = line_snapshot(final_left=4000)
        self.assertEqual(predictions.start_line_timer("FINAL", too_long, NOW), (None, None))
        self.assertEqual(predictions.start_line_timer("FINAL", {}, NOW), (None, None))


class TelemetryTests(TestCase):
    def test_rejects_malformed_payloads(self):
        bad = [
            [],
            {"readAt": "ontem"},
            {"lines": ["BASE"]},
            {"lines": {"BASE": 5}},
            {"sequence": []},
            {"sequence": {"queue": {"engineSerial": "TST000001"}}},
            {"sequence": {"queue": ["x"]}},
        ]
        for payload in bad:
            with self.subTest(payload=payload):
                error, _ = telemetry.parse_snapshot(payload, now=NOW)
                self.assertIsNotNone(error)

    def test_normalizes_values(self):
        error, snapshot = telemetry.parse_snapshot(
            {
                "lines": {"base": {"taktSeconds": -3, "timeLeftSeconds": "12"}},
                "sequence": {
                    "queue": [
                        {"engineSerial": " tst000001 ", "position": 3},
                        {"engineSerial": "", "position": 4},
                        {"engineSerial": "TST000002", "position": True},
                    ]
                },
            },
            now=NOW,
        )
        self.assertIsNone(error)
        self.assertEqual(snapshot["readAt"], NOW.isoformat())
        self.assertEqual(snapshot["lines"]["BASE"], {"running": True, "taktSeconds": None, "timeLeftSeconds": 12.0})
        self.assertEqual([item["engineSerial"] for item in snapshot["sequence"]["queue"]], ["TST000001", "TST000002"])
        self.assertIsNone(snapshot["sequence"]["queue"][1]["position"])

    def test_save_and_read_back(self):
        self.assertFalse(telemetry.latest_snapshot()["available"])
        error, _ = telemetry.save_snapshot({"source": "SIM", "readAt": NOW.isoformat(), "lines": {}}, now=NOW)
        self.assertIsNone(error)
        latest = telemetry.latest_snapshot()
        self.assertEqual((latest["available"], latest["source"], latest["readAt"]), (True, "SIM", NOW))
        status = telemetry.public_status(latest, NOW + timedelta(seconds=42))
        self.assertEqual(status["ageSeconds"], 42)
