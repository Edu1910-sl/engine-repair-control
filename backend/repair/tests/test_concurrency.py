"""Concorrência real (várias conexões ao mesmo tempo). Só roda no PostgreSQL.

No SQLite as transações são serializadas por BEGIN IMMEDIATE (um escritor por vez),
então estes cenários não têm como acontecer lá.
"""

from __future__ import annotations

import threading
import uuid
from unittest import skipUnless

from django.db import connection, connections
from django.test import TransactionTestCase

from repair import constants as C
from repair.models import RepairCase, RepairEvent, RepairOccurrence
from repair.services import commands

from .factories import ACTOR, open_nok


@skipUnless(connection.vendor == "postgresql", "concorrência entre conexões só é testada no PostgreSQL")
class ConcurrencyTests(TransactionTestCase):
    def parallel(self, *calls):
        barrier = threading.Barrier(len(calls))
        results: list = [None] * len(calls)
        errors: list = []

        def worker(index, call):
            try:
                barrier.wait(timeout=10)
                results[index] = call()
            except Exception as error:
                errors.append(error)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=item) for item in enumerate(calls)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])
        return results

    def test_two_mechanics_start_the_same_engine(self):
        opened = open_nok()
        results = self.parallel(
            lambda: commands.start_repair(opened.case_id, opened.row_version, "mecanico.a"),
            lambda: commands.start_repair(opened.case_id, opened.row_version, "mecanico.b"),
        )
        self.assertEqual(sorted(result.result_code for result in results), [C.RESULT_CONFLICT, C.RESULT_OK])
        self.assertEqual(RepairEvent.objects.filter(event_type=C.EVENT_REPAIR_STARTED).count(), 1)

    def test_double_click_with_the_same_key(self):
        opened = open_nok()
        key = uuid.uuid4()
        results = self.parallel(
            *[lambda: commands.start_repair(opened.case_id, opened.row_version, ACTOR, idempotency_key=key)] * 2
        )
        self.assertEqual(sorted(result.result_code for result in results), [C.RESULT_DUPLICATE, C.RESULT_OK])
        self.assertTrue(all(result.success for result in results))

    def test_new_engine_reported_by_several_systems_at_once(self):
        results = self.parallel(
            *[
                (
                    lambda index=index: commands.register_deviation(
                        engine_serial="TST000001",
                        engine_type="",
                        origin="QG1",
                        description=f"Desvio {index}",
                        actor_username="integracao",
                        source_system=f"SISTEMA_{index}",
                    )
                )
                for index in range(4)
            ]
        )
        self.assertTrue(all(result.success for result in results), [r.result_code for r in results])
        actions = sorted(result.action for result in results)
        self.assertEqual(actions, [C.ACTION_OCCURRENCE_ADDED] * 3 + [C.ACTION_OPENED])
        self.assertEqual(RepairCase.objects.count(), 1)
        self.assertEqual(RepairOccurrence.objects.count(), 4)

    def test_same_integration_message_delivered_twice_at_once(self):
        key = uuid.uuid4()
        results = self.parallel(
            *[
                lambda: commands.register_deviation(
                    engine_serial="TST000002",
                    engine_type="",
                    origin="QG2",
                    description="Mesmo desvio",
                    actor_username="integracao",
                    idempotency_key=key,
                )
            ]
            * 2
        )
        self.assertEqual(sorted(result.result_code for result in results), [C.RESULT_DUPLICATE, C.RESULT_OK])
        self.assertEqual(RepairOccurrence.objects.count(), 1)
