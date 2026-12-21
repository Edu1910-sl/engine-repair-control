"""python manage.py run_auto_arrival [--loop] [--interval 60] [--mode ON|DRY_RUN|OFF]

Substitui o Gateway Timer do Ignition: roda um ciclo da chegada automática
(ou fica em laço, como o serviço `scheduler` do docker-compose).
"""

from __future__ import annotations

import json
import signal
import time

from django.core.management.base import BaseCommand, CommandError

from repair.services import auto_arrival


class Command(BaseCommand):
    help = "Move para EM REPARO os motores NOK cuja previsão de saída da linha já venceu."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Fica rodando em laço.")
        parser.add_argument("--interval", type=int, default=60, help="Segundos entre ciclos no modo --loop (mín. 10).")
        parser.add_argument("--mode", choices=auto_arrival.MODES, help="Sobrescreve ERC_AUTO_ARRIVAL_MODE.")

    def handle(self, *args, **options):
        interval = options["interval"]
        if interval < 10:
            raise CommandError("--interval deve ser de pelo menos 10 segundos.")
        stop = {"requested": False}

        def request_stop(*_):
            stop["requested"] = True

        if options["loop"]:  # um ciclo só (cron, testes) mantém os sinais padrão do processo
            signal.signal(signal.SIGTERM, request_stop)
            signal.signal(signal.SIGINT, request_stop)
        while True:
            summary = auto_arrival.run_cycle(mode=options["mode"])
            self.stdout.write(json.dumps(summary, ensure_ascii=False))
            if not options["loop"]:
                return
            deadline = time.monotonic() + interval
            while time.monotonic() < deadline and not stop["requested"]:
                time.sleep(0.5)
            if stop["requested"]:
                self.stdout.write("Encerrando chegada automática.")
                return
