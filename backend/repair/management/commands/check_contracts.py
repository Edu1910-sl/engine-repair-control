"""python manage.py check_contracts

Executa todas as named queries (backend/sql/queries) contra o banco
configurado e confere as colunas com repair/data/contracts.json.
Equivale ao teste de contratos do projeto original; usado na CI com
SQLite e PostgreSQL.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from repair.services import queries


class Command(BaseCommand):
    help = "Confere as named queries SQL contra os contratos JSON."

    def handle(self, *args, **options):
        missing = {"repair_case", "repair_event", "repair_occurrence"} - set(connection.introspection.table_names())
        if missing:
            raise CommandError(
                f"Banco sem as tabelas do app ({', '.join(sorted(missing))}). Rode antes: python manage.py migrate"
            )
        problems = queries.verify_all()
        if problems:
            for problem in problems:
                self.stderr.write(f"- {problem}")
            raise CommandError(f"{len(problems)} problema(s) nos contratos das consultas.")
        self.stdout.write(self.style.SUCCESS(f"{len(queries.contracts())} consultas conferidas: OK"))
