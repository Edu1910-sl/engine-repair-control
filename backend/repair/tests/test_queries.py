"""Named queries (.sql) contra o banco real dos testes: contratos, filtros e tipos."""

from __future__ import annotations

from datetime import datetime, timedelta

from django.test import TestCase

from repair import constants as C
from repair.services import commands, queries

from .factories import ACTOR, NOW, at, closed_case, complete, ok, open_nok, start

EMPTY_FILTERS = {"search": "", "engine_type": "", "origin": ""}


def history_params(**override):
    params = {
        "serial": "",
        "date_from": None,
        "date_to": None,
        "status": "",
        "direct_run": "",
        "origins": [],
        "engine_types": [],
        "max_rows": 100,
    }
    params.update(override)
    return params


class ContractTests(TestCase):
    def test_every_query_matches_its_contract(self):
        self.assertEqual(queries.verify_all(), [])

    def test_prepare_rejects_unknown_and_missing_params(self):
        with self.assertRaises(queries.QueryError):
            queries.prepare("case_by_id", {"case_id": 1, "extra": 2})
        with self.assertRaises(queries.QueryError):
            queries.prepare("case_by_id", {})
        with self.assertRaises(queries.QueryError):
            queries.prepare("case_by_id", {"case_id": "1"})
        with self.assertRaises(queries.QueryError):
            queries.prepare("../settings", {})
        with self.assertRaises(queries.QueryError):
            queries.prepare(
                "today_ok",
                {
                    **EMPTY_FILTERS,
                    "today_start": datetime(2026, 3, 10),
                    "tomorrow_start": NOW,
                    "page_size": 1,
                    "offset": 0,
                },
            )

    def test_list_params_expand_and_empty_list_is_null(self):
        sql, values = queries.prepare("occurrences_for_cases", {"case_ids": [3, 5, 8]})
        self.assertIn("%(case_ids__0)s, %(case_ids__1)s, %(case_ids__2)s", sql)
        self.assertEqual(values, {"case_ids__0": 3, "case_ids__1": 5, "case_ids__2": 8})
        sql, values = queries.prepare("occurrences_for_cases", {"case_ids": []})
        self.assertIn("IN (NULL)", sql)
        self.assertEqual(queries.run("occurrences_for_cases", case_ids=[]), [])

    def test_comments_are_stripped(self):
        self.assertNotIn("--", queries.load_sql("open_queue"))


class PanelQueryTests(TestCase):
    def setUp(self):
        self.a = open_nok("TSTA00001", origin="QG1", engine_type="1.6 FLEX", now=at(-30))
        self.b = open_nok("TSTB00002", origin="MANUAL", engine_type="2.0 TURBO", now=at(-20))
        ok(
            commands.add_occurrence(
                self.b.case_id, "Folga no cabeçote", self.b.row_version, ACTOR, origin="QG2", now=at(-10)
            )
        )
        self.c = start(open_nok("TSTC00003", origin="FINAL", engine_type="1.6 FLEX", now=at(-15)), at(-5))

    def queue(self, status=C.NOK, **filters):
        return queries.run("open_queue", status=status, page_size=10, offset=0, **{**EMPTY_FILTERS, **filters})

    def test_open_queue_oldest_status_first_with_types(self):
        rows = self.queue()
        self.assertEqual([row["ENGINE_SERIAL"] for row in rows], ["TSTA00001", "TSTB00002"])
        first = rows[0]
        self.assertEqual(list(first), list(queries.contract("open_queue")["columns"]))
        self.assertIsInstance(first["OPENED_AT"], datetime)
        self.assertIsNotNone(first["OPENED_AT"].tzinfo)
        self.assertEqual(first["OPENED_AT"], at(-30))
        self.assertEqual((first["ROW_VERSION"], first["REWORK_COUNT"]), (1, 0))
        self.assertEqual(first["OCCURRENCE_SUMMARY"], "Vazamento de óleo no cárter")
        self.assertEqual([row["ENGINE_SERIAL"] for row in self.queue(C.IN_REPAIR)], ["TSTC00003"])

    def test_filters(self):
        self.assertEqual([r["ENGINE_SERIAL"] for r in self.queue(search="B000")], ["TSTB00002"])
        self.assertEqual([r["ENGINE_SERIAL"] for r in self.queue(engine_type="2.0 TURBO")], ["TSTB00002"])
        # A origem casa com a origem da visita OU de qualquer ocorrência.
        self.assertEqual([r["ENGINE_SERIAL"] for r in self.queue(origin="QG2")], ["TSTB00002"])
        self.assertEqual(self.queue(search="ZZZ"), [])

    def test_paging(self):
        page = queries.run("open_queue", status=C.NOK, page_size=1, offset=1, **EMPTY_FILTERS)
        self.assertEqual([row["ENGINE_SERIAL"] for row in page], ["TSTB00002"])

    def test_dashboard_summary_and_today_ok(self):
        done = closed_case("TSTD00004", now=at(-60))
        closed_case("TSTE00005", now=NOW - timedelta(days=1))
        today = {"today_start": at(-600), "tomorrow_start": at(800)}
        summary = queries.run_one("dashboard_summary", **today, **EMPTY_FILTERS)
        self.assertEqual(
            (summary["NOK_COUNT"], summary["IN_REPAIR_COUNT"], summary["REPAIRED_COUNT"], summary["OK_TODAY_COUNT"]),
            (2, 1, 0, 1),
        )
        self.assertEqual(summary["OLDEST_OPEN_AT"], at(-30))
        rows = queries.run("today_ok", **today, **EMPTY_FILTERS, page_size=10, offset=0)
        self.assertEqual(
            [(row["CASE_ID"], row["DIRECT_RUN"], row["OK_BY"]) for row in rows], [(done.case_id, True, ACTOR)]
        )

    def test_case_detail_queries(self):
        case = queries.run_one("case_by_id", case_id=self.b.case_id)
        self.assertEqual(
            (case["ENGINE_SERIAL"], case["CURRENT_STATUS"], case["DIRECT_RUN"]), ("TSTB00002", C.NOK, None)
        )
        occurrences = queries.run("case_occurrences", case_id=self.b.case_id)
        self.assertEqual([row["ORIGIN"] for row in occurrences], ["MANUAL", "QG2"])
        events = queries.run("case_events", case_id=self.b.case_id)
        self.assertEqual([row["EVENT_TYPE"] for row in events], [C.EVENT_CASE_OPENED, C.EVENT_OCCURRENCE_ADDED])
        self.assertIsNone(queries.run_one("case_by_id", case_id=999_999))
        found = queries.run_one("open_case_by_serial", engine_serial="TSTC00003")
        self.assertEqual(found["CURRENT_STATUS"], C.IN_REPAIR)
        engines = queries.run("open_engines")
        self.assertEqual(sorted(row["ENGINE_SERIAL"] for row in engines), ["TSTA00001", "TSTB00002", "TSTC00003"])

    def test_engine_ndr(self):
        self.assertIsNone(queries.run_one("engine_ndr", engine_serial="TSTC00003"))
        complete(self.c, direct_run=False)
        row = queries.run_one("engine_ndr", engine_serial="TSTC00003")
        self.assertEqual((row["CASE_ID"], row["VISIT_NUMBER"]), (self.c.case_id, 1))


class HistoryQueryTests(TestCase):
    def setUp(self):
        self.dr = closed_case("TSTH00001", now=at(-120), origin="QG1", direct_run=True)
        self.ndr = closed_case("TSTH00002", now=at(-60), origin="FINAL", engine_type="2.0 TURBO", direct_run=False)
        self.open = open_nok("TSTJ00003", origin="MANUAL", now=at(-30))
        ok(
            commands.add_occurrence(
                self.open.case_id, "Ruído", self.open.row_version, ACTOR, origin="TESTE_QUENTE", now=at(-25)
            )
        )

    def serials(self, name="case_history", **override):
        return sorted(row["ENGINE_SERIAL"] for row in queries.run(name, **history_params(**override)))

    def test_case_filters(self):
        self.assertEqual(self.serials(), ["TSTH00001", "TSTH00002", "TSTJ00003"])
        self.assertEqual(self.serials(serial="TSTH"), ["TSTH00001", "TSTH00002"])
        self.assertEqual(self.serials(status=C.NOK), ["TSTJ00003"])
        self.assertEqual(self.serials(direct_run="SIM"), ["TSTH00001"])
        # "Não" = NDR explícito OU ainda não informado.
        self.assertEqual(self.serials(direct_run="NAO"), ["TSTH00002", "TSTJ00003"])
        self.assertEqual(self.serials(origins=["TESTE_QUENTE", "QG1"]), ["TSTH00001", "TSTJ00003"])
        self.assertEqual(self.serials(engine_types=["2.0 TURBO"]), ["TSTH00002"])
        self.assertEqual(self.serials(date_from=at(-90)), ["TSTH00002", "TSTJ00003"])
        self.assertEqual(self.serials(date_to=at(-61)), ["TSTH00001"])
        self.assertEqual(len(queries.run("case_history", **history_params(max_rows=1))), 1)

    def test_event_filters(self):
        events = queries.run("event_history", **history_params(serial="TSTH00002"))
        self.assertEqual(len(events), 4)
        self.assertEqual(events[0]["OCCURRED_AT"] >= events[-1]["OCCURRED_AT"], True)
        # Mais recente primeiro: a sequência da linha do tempo vem junto (4, 3, 2, 1).
        self.assertEqual([row["SEQUENCE_NUMBER"] for row in events], [4, 3, 2, 1])
        approved = queries.run("event_history", **history_params(status=C.OK))
        self.assertEqual({row["EVENT_TYPE"] for row in approved}, {C.EVENT_TEST_APPROVED})

    def test_options(self):
        origins = [row["OPTION_VALUE"] for row in queries.run("history_origins")]
        self.assertEqual(sorted(origins), ["FINAL", "MANUAL", "QG1", "TESTE_QUENTE"])
        types = [row["OPTION_VALUE"] for row in queries.run("history_engine_types")]
        self.assertEqual(sorted(types), ["1.6 FLEX", "2.0 TURBO"])

    def test_chunked_list_param(self):
        ids = [self.dr.case_id, self.ndr.case_id, self.open.case_id]
        rows = queries.run_chunked("occurrences_for_cases", "case_ids", ids)
        self.assertEqual(len(rows), 4)
