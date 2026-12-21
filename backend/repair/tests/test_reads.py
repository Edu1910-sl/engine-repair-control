"""Lado de leitura: KPIs, filas de cards, dock, prévia do cadastro, histórico e Excel."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO
from unittest import mock

from django.db import DatabaseError
from django.http import QueryDict
from django.test import TestCase
from openpyxl import load_workbook

from repair import constants as C
from repair.services import commands, exports, history, queries, reads

from .factories import ACTOR, NOW, approve, at, closed_case, complete, fail_test, ok, open_nok, start

NO_FILTERS = reads.PanelFilters()


class PanelFilterTests(TestCase):
    def test_from_params_normalizes(self):
        filters = reads.PanelFilters.from_params({"search": " ab-12 ", "engineType": "1.6  flex", "origin": "hot test"})
        self.assertEqual((filters.search, filters.engine_type, filters.origin), ("AB12", "1.6 FLEX", "TESTE_QUENTE"))
        self.assertEqual(reads.PanelFilters.from_params({}), NO_FILTERS)

    def test_parse_page(self):
        self.assertEqual([reads.parse_page(v) for v in (None, "x", "0", "3", "99999")], [1, 1, 1, 3, 10_000])


class SummaryAndQueueTests(TestCase):
    def test_summary_counts(self):
        open_nok("TST000001")
        start(open_nok("TST000002"))
        closed_case("TST000003", now=at(-30))
        data = reads.summary(NO_FILTERS, now=NOW)
        self.assertTrue(data["available"])
        self.assertEqual(data["counts"], {"nok": 1, "inRepair": 1, "repaired": 0, "okToday": 1})
        self.assertEqual(data["display"]["nok"], "1")

    def test_summary_without_database(self):
        with (
            mock.patch.object(queries, "run_one", side_effect=DatabaseError("fora")),
            self.assertLogs("repair.reads", "WARNING"),
        ):
            data = reads.summary(NO_FILTERS, now=NOW)
        self.assertFalse(data["available"])
        self.assertEqual(data["message"], C.NO_CONNECTION_TEXT)
        self.assertEqual(data["display"]["nok"], C.UNAVAILABLE)

    def test_queue_pages_and_cards(self):
        for index in range(3):
            open_nok(f"TST00000{index}", now=at(index))
        with mock.patch.object(C, "PAGE_SIZE", 2):
            first = reads.queue(C.NOK, NO_FILTERS, 1, now=NOW)
            second = reads.queue(C.NOK, NO_FILTERS, 2, now=NOW)
        self.assertTrue(first["hasMore"])
        self.assertEqual([card["engineSerial"] for card in first["cards"]], ["TST000000", "TST000001"])
        self.assertFalse(second["hasMore"])
        card = second["cards"][0]
        self.assertEqual(card["occurrenceLines"][0]["description"], "Vazamento de óleo no cárter")
        self.assertEqual(card["prediction"]["detail"], "Origem sem cronômetro até a mecânica")
        self.assertEqual(reads.queue("OK", NO_FILTERS)["message"], "Status inválido.")

    def test_today_ok_hides_user_for_anonymous(self):
        closed_case("TST000001", now=at(-10))
        visible = reads.today_ok(NO_FILTERS, now=NOW)
        self.assertEqual(visible["items"][0]["okBy"], ACTOR)
        self.assertEqual(visible["items"][0]["directRunText"], "DR")
        hidden = reads.today_ok(NO_FILTERS, now=NOW, include_audit=False)
        self.assertEqual(hidden["items"][0]["okBy"], C.UNAVAILABLE)


class CaseDetailTests(TestCase):
    def test_detail_with_timeline_newest_first(self):
        opened = open_nok("TST000001", origin="QG1")
        ok(commands.add_comment(opened.case_id, "Aguardando peça", ACTOR, now=at(1)))
        data = reads.case_detail(opened.case_id, now=at(2))
        self.assertTrue(data["found"])
        self.assertEqual(data["case"]["rowVersion"], "0000000000000001")
        self.assertEqual([event["eventType"] for event in data["events"]], [C.EVENT_COMMENT_ADDED, C.EVENT_CASE_OPENED])
        self.assertEqual(data["events"][0]["actor"], ACTOR)
        self.assertEqual(data["case"]["closedAtText"], "")
        self.assertEqual(data["ndr"]["ndr"], False)
        anonymous = reads.case_detail(opened.case_id, now=at(2), include_audit=False)
        self.assertEqual(anonymous["events"][0]["actor"], C.UNAVAILABLE)
        self.assertEqual(anonymous["occurrences"][0]["createdBy"], C.UNAVAILABLE)

    def test_missing_and_invalid(self):
        self.assertEqual(reads.case_detail(123456)["message"], "Visita não encontrada.")
        self.assertEqual(reads.case_detail("x")["found"], False)

    def test_ndr_notice(self):
        first = complete(start(open_nok("TST000001")), direct_run=False)
        data = reads.case_detail(first.case_id, now=NOW)
        self.assertTrue(data["ndr"]["ndr"])
        self.assertIn("O Direct Run fica travado em 'Não'", data["ndr"]["message"])
        self.assertEqual(data["case"]["directRunText"], "NDR")


class DeviationPreviewTests(TestCase):
    def test_preview_actions(self):
        self.assertFalse(reads.deviation_preview("12")["valid"])
        self.assertEqual(reads.deviation_preview("tst000001")["action"], C.ACTION_OPENED)
        opened = open_nok("TST000001")
        preview = reads.deviation_preview("TST000001")
        self.assertEqual(
            (preview["action"], preview["openCase"]["caseId"]), (C.ACTION_OCCURRENCE_ADDED, opened.case_id)
        )
        complete(start(opened))
        self.assertEqual(reads.deviation_preview("TST000001")["action"], C.ACTION_RETURNED_TO_NOK)

    def test_open_engines(self):
        open_nok("TST000001")
        closed_case("TST000002")
        data = reads.open_engines()
        self.assertEqual([engine["engineSerial"] for engine in data["engines"]], ["TST000001"])


class HistoryTests(TestCase):
    def test_parse_filters(self):
        params = QueryDict(mutable=True)
        params.update(
            {
                "serial": "tst-0001",
                "dateFrom": "2026-03-01",
                "dateTo": "2026-03-10",
                "status": "todos",
                "directRun": "ndr",
            }
        )
        params.setlist("origins", ["QG1,hot test", "QG1"])
        error, filters = history.parse_filters(params)
        self.assertIsNone(error)
        self.assertEqual(filters.serial, "TST0001")
        self.assertEqual((filters.date_from, filters.date_to), (date(2026, 3, 1), date(2026, 3, 10)))
        self.assertEqual((filters.status, filters.direct_run), ("", "NAO"))
        self.assertEqual(filters.origins, ("QG1", "TESTE_QUENTE"))

    def test_parse_filter_errors(self):
        cases = [
            ({"dateFrom": "10/03/2026"}, "Data inicial inválida. Use o formato AAAA-MM-DD."),
            ({"dateFrom": "2026-03-10", "dateTo": "2026-03-01"}, "A data final não pode ser anterior à data inicial."),
            ({"status": "PERDIDO"}, "Status inválido."),
            ({"directRun": "talvez"}, "Filtro de Direct Run inválido."),
        ]
        for params, message in cases:
            with self.subTest(params=params):
                self.assertEqual(history.parse_filters(params)[0], message)

    def test_search_cases_and_events(self):
        closed_case("TST000001", now=at(-90))
        repaired = complete(start(open_nok("TST000002", origin="QG1", now=at(-60)), at(-50)), now=at(-40))
        fail_test(repaired, at(-30))
        _, filters = history.parse_filters({})
        cases = history.search("cases", filters)
        self.assertEqual(cases["total"], 2)
        row = next(item for item in cases["rows"] if item["engineSerial"] == "TST000001")
        self.assertEqual((row["cycleTime"], row["statusDisplay"], row["directRunText"]), ("00:00:00", "OK", "DR"))
        reworked = next(item for item in cases["rows"] if item["engineSerial"] == "TST000002")
        self.assertEqual((reworked["reworkCount"], reworked["closedAtText"], reworked["cycleTime"]), (1, "", ""))
        self.assertNotIn("_openedAt", reworked)
        events = history.search("events", filters, include_audit=False)
        self.assertEqual(events["total"], 8)
        self.assertEqual(events["rows"][0]["actor"], C.UNAVAILABLE)

    def test_paging_and_truncation(self):
        for index in range(3):
            open_nok(f"TST00000{index}", now=at(index))
        _, filters = history.parse_filters({})
        with mock.patch.object(history, "HISTORY_PAGE_SIZE", 2):
            page = history.search("cases", filters, page=5)
        self.assertEqual((page["page"], page["pages"], len(page["rows"])), (2, 2, 1))
        with mock.patch.object(C, "HISTORY_MAX_ROWS", 2):
            truncated = history.search("cases", filters)
        self.assertTrue(truncated["truncated"])
        self.assertEqual(truncated["total"], 2)
        self.assertIn("Refine os filtros", truncated["message"])

    def test_cycle_time_and_origins(self):
        self.assertEqual(history.cycle_time(176_710), "49:05:10")
        self.assertEqual(history.cycle_time(None), "")
        origins, summary = history._origin_info(
            "QG1",
            [
                {"ORIGIN": "TESTE_QUENTE", "OCCURRENCE_ID": 5, "DESCRIPTION": "Ruído"},
                {"ORIGIN": "QG1", "OCCURRENCE_ID": 7, "DESCRIPTION": "Torque"},
            ],
        )
        self.assertEqual(origins, ["QG1", "TESTE_QUENTE"])
        self.assertEqual(summary, "TESTE A QUENTE: Ruído | QG1 · BLOCO: Torque")

    def test_options(self):
        open_nok("TST000001", origin="AUDITORIA", engine_type="3.0 V6")
        data = history.options()
        self.assertEqual(data["origins"], [{"value": "AUDITORIA", "label": "AUDITORIA DE PRODUTO"}])
        self.assertEqual(data["engineTypes"], [{"value": "3.0 V6", "label": "3.0 V6"}])

    def test_unavailable_database(self):
        _, filters = history.parse_filters({})
        with (
            mock.patch.object(queries, "run", side_effect=DatabaseError("fora")),
            self.assertLogs("repair.history", "WARNING"),
        ):
            self.assertFalse(history.search("cases", filters)["available"])
            self.assertFalse(history.options()["available"])


class ExportTests(TestCase):
    def test_cases_workbook(self):
        formula = '=HYPERLINK("http://exemplo")'
        repaired = complete(start(open_nok("TST000001", now=at(-90)), at(-80)), now=at(-70), description=formula)
        approve(repaired, at(-60))
        _, filters = history.parse_filters({"origins": "MANUAL"})
        content, filename = exports.export_history("cases", filters)
        self.assertRegex(filename, r"^historico_casos_\d{8}_\d{4}\.xlsx$")
        book = load_workbook(BytesIO(content))
        self.assertEqual(book.sheetnames, ["Casos", "Filtros"])
        sheet = book["Casos"]
        self.assertEqual(sheet.max_row, 2)
        row = {header.value: cell for header, cell in zip(sheet[1], sheet[2], strict=True)}
        self.assertEqual(row["Nº de série"].value, "TST000001")
        # Texto digitado que começa com "=" vira texto, nunca fórmula.
        self.assertEqual((row["Último reparo"].value, row["Último reparo"].data_type), ("'" + formula, "s"))
        self.assertFalse(any(cell.data_type == "f" for cell in sheet[2]))
        self.assertEqual(row["Tempo de ciclo"].value, "00:30:00")
        self.assertEqual(row["Abertura"].number_format, exports.DATE_FORMAT)
        filters_sheet = {line[0].value: line[1].value for line in book["Filtros"].iter_rows(min_row=2)}
        self.assertEqual(filters_sheet["Origens"], "MANUAL")

    def test_safe_text(self):
        self.assertEqual(exports.safe_text("=1+1"), "'=1+1")
        self.assertEqual(exports.safe_text("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(exports.safe_text("Normal"), "Normal")
        self.assertEqual(exports.safe_text(5), 5)

    def test_events_workbook(self):
        open_nok("TST000001", now=NOW - timedelta(hours=1))
        _, filters = history.parse_filters({})
        content, filename = exports.export_history("events", filters, include_audit=False)
        self.assertTrue(filename.startswith("historico_eventos_"))
        self.assertEqual(load_workbook(BytesIO(content))["Eventos"].max_row, 2)
