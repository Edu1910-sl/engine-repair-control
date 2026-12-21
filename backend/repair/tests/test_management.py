"""Comandos de manutenção: dados de demonstração, contratos SQL e migrações em dia."""

from __future__ import annotations

from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase

from repair import constants as C
from repair.models import LineSnapshot, RepairCase


class SeedDemoTests(TestCase):
    def test_seed_creates_users_history_and_current_shift(self):
        out = StringIO()
        call_command(
            "seed_demo", "--days", "2", "--per-day", "3", "--seed", "7", "--password", "senha-demo-1", stdout=out
        )
        self.assertIn("(0 recusados)", out.getvalue())
        users = get_user_model().objects
        mechanic = users.get(username="mecanico")
        supervisor = users.get(username="supervisor")
        self.assertTrue(mechanic.check_password("senha-demo-1"))
        self.assertTrue(mechanic.has_perm("repair.operate_panel"))
        self.assertFalse(mechanic.has_perm("repair.direct_ok"))
        self.assertTrue(supervisor.has_perm("repair.direct_ok"))
        # Admin: o supervisor consulta os registros (somente leitura); o mecânico nem entra.
        self.assertTrue(supervisor.has_perm("repair.view_repaircase"))
        self.assertFalse(supervisor.has_perm("repair.change_repaircase"))
        self.client.force_login(supervisor)
        self.assertEqual(self.client.get("/admin/repair/repaircase/").status_code, 200)
        self.client.force_login(mechanic)
        self.assertEqual(self.client.get("/admin/repair/repaircase/").status_code, 302)
        statuses = set(RepairCase.objects.values_list("current_status", flat=True))
        self.assertEqual(statuses, {C.NOK, C.IN_REPAIR, C.REPAIRED, C.OK})
        self.assertTrue(LineSnapshot.objects.exists())

        again = StringIO()
        call_command("seed_demo", "--if-empty", stdout=again)
        self.assertIn("ignorado", again.getvalue())

    def test_seed_without_users(self):
        call_command("seed_demo", "--days", "1", "--per-day", "2", "--seed", "11", "--no-users", stdout=StringIO())
        self.assertFalse(get_user_model().objects.exists())
        serials = set(RepairCase.objects.values_list("engine_serial", flat=True))
        self.assertTrue(serials)
        self.assertTrue(all(serial.startswith("MT") and serial[4:6] == "11" for serial in serials), serials)


class MaintenanceCommandTests(TestCase):
    def test_check_contracts(self):
        out = StringIO()
        call_command("check_contracts", stdout=out)
        self.assertIn("consultas conferidas: OK", out.getvalue())

    def test_check_contracts_without_tables_suggests_migrate(self):
        with (
            mock.patch("django.db.connection.introspection.table_names", return_value=[]),
            self.assertRaisesMessage(CommandError, "python manage.py migrate"),
        ):
            call_command("check_contracts", stdout=StringIO())

    def test_migrations_are_up_to_date(self):
        out = StringIO()
        call_command("makemigrations", "repair", "--check", "--dry-run", stdout=out)
        self.assertIn("No changes detected", out.getvalue())
