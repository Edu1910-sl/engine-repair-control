"""python manage.py seed_demo [--days 30] [--per-day 9] [--seed 2026] [--if-empty]

Cria os usuários de demonstração e um histórico FICTÍCIO de reparos de motores
de carro. Tudo passa pelos mesmos comandos de negócio da tela (com o relógio
injetado), então o histórico respeita a máquina de estados, gera auditoria e
é idempotente: rodar de novo com a mesma semente não duplica nada.

Usuários:
  mecanico   -> grupo "Mecânicos"    (registrar e movimentar motores)
  supervisor -> grupo "Supervisores" (também libera OK direto; acesso ao admin)
Senha: --password ou ERC_DEMO_PASSWORD (padrão: demo1234). Só para demonstração.
"""

from __future__ import annotations

import os
import random
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.utils import timezone

from repair import catalog
from repair import constants as C
from repair.models import RepairCase
from repair.services import commands, telemetry
from repair.services.results import CommandResult

MECHANIC = "mecanico"
SUPERVISOR = "supervisor"
SOURCE = C.SOURCE_DEMO_SEED

DEFECTS = {
    "QG1": [
        "Torque fora do especificado nos parafusos do mancal",
        "Rosca danificada no furo do bloco",
        "Junta do cárter mal posicionada",
        "Bujão do bloco sem vedante",
    ],
    "QG2": [
        "Folga de válvula fora da tolerância",
        "Vela de ignição com torque incorreto",
        "Tampa de válvulas com vedação danificada",
        "Ruído no comando de válvulas",
    ],
    "FINAL": [
        "Conector do chicote mal encaixado",
        "Mangueira de arrefecimento sem abraçadeira",
        "Correia auxiliar desalinhada",
        "Sensor de rotação sem sinal",
    ],
    "TESTE_FRIO": [
        "Falha na partida no teste a frio",
        "Vazamento de óleo na junta do cárter",
        "Compressão baixa no cilindro 3",
        "Vibração acima do limite no teste a frio",
    ],
    "TESTE_QUENTE": [
        "Pressão de óleo baixa no teste a quente",
        "Temperatura acima de 105 °C no teste a quente",
        "Falha de ignição no cilindro 2",
        "Ruído de batida no virabrequim",
    ],
    "AUDITORIA": [
        "Marcação de torque ausente na flange",
        "Respingo de selante na tampa frontal",
        "Etiqueta de identificação ilegível",
        "Torque divergente na auditoria de produto",
    ],
    "POS_VENDA": [
        "Cliente relata consumo de óleo elevado",
        "Luz de injeção acesa com 2.000 km",
        "Gotejamento na bomba d'água",
        "Perda de potência em subida",
    ],
    "MANUAL": [
        "Dano visual na tampa de distribuição",
        "Peça faltante identificada na inspeção visual",
    ],
}
REPAIRS = [
    "Junta substituída e reaperto conforme especificação",
    "Reaperto com torquímetro calibrado e marcação refeita",
    "Componente substituído e teste de estanqueidade aprovado",
    "Conector refeito e travado; chicote revisado",
    "Folga de válvulas ajustada",
    "Sensor substituído e sinal conferido no diagnóstico",
    "Mangueira reposicionada e abraçadeira substituída",
    "Bobina de ignição substituída",
    "Correia realinhada e tensor substituído",
    "Bomba de óleo substituída e pressão conferida",
]
TEST_FAILURES = [
    "Reteste reprovado: vazamento persiste na junta",
    "Ruído ainda presente no teste a quente",
    "Pressão de óleo abaixo do mínimo no reteste",
    "Falha de ignição intermitente no reteste",
]
COMMENTS = [
    "Aguardando peça do almoxarifado",
    "Motor priorizado pela programação da linha",
    "Conferido pelo supervisor antes do teste",
]
EXTERNAL_REPAIRS = [
    ("Retífica do cabeçote realizada no fornecedor", "FORNECEDOR"),
    ("Troca do kit de embreagem em oficina parceira", "OFICINA EXTERNA"),
    ("Análise de óleo e troca de filtro em laboratório", "LABORATÓRIO"),
]
ORIGIN_WEIGHTS = {
    "QG1": 14,
    "QG2": 12,
    "FINAL": 18,
    "TESTE_FRIO": 16,
    "TESTE_QUENTE": 20,
    "AUDITORIA": 8,
    "POS_VENDA": 7,
    "MANUAL": 5,
}
LINE_ORIGINS = {"QG1", "QG2", "FINAL", "TESTE_FRIO", "TESTE_QUENTE"}


class Seeder:
    def __init__(self, rng: random.Random, now: datetime, seed: int, stdout: Any) -> None:
        self.rng = rng
        self.now = now
        self.seed = seed
        self.stdout = stdout
        self.serial_counter = 0
        self.stats = {"engines": 0, "commands": 0, "failures": 0}
        cat = catalog.get_catalog()
        self.origins = [code for code in ORIGIN_WEIGHTS if code in cat.origins]
        self.weights = [ORIGIN_WEIGHTS[code] for code in self.origins]
        self.types = list(cat.engine_types)
        self.work_start = cat.work_start
        self.work_end = cat.work_end

    # --- utilitários ----------------------------------------------------------
    def key(self, serial: str, step: str) -> uuid.UUID:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"engine-repair/demo/{self.seed}/{serial}/{step}")

    def next_serial(self) -> str:
        self.serial_counter += 1
        year = timezone.localtime(self.now).strftime("%y")
        return f"MT{year}{self.seed % 100:02d}{self.serial_counter:05d}"

    def origin(self, exclude: str | None = None) -> str:
        while True:
            code = self.rng.choices(self.origins, self.weights)[0]
            if code != exclude:
                return code

    def defect(self, origin: str) -> str:
        return self.rng.choice(DEFECTS.get(origin) or DEFECTS["MANUAL"])

    def actor_for(self, origin: str) -> tuple[str, str]:
        if origin in LINE_ORIGINS:
            return C.ACTOR_INTEGRATION_DEFAULT, C.SOURCE_INTEGRATION_DEFAULT
        return MECHANIC, SOURCE

    def run(self, step: str, func: Callable[..., CommandResult], *args: Any, **kwargs: Any) -> CommandResult | None:
        self.stats["commands"] += 1
        result = func(*args, **kwargs)
        if not result.success:
            self.stats["failures"] += 1
            self.stdout.write(f"  ! {step}: {result.result_code} - {result.message}")
            return None
        return result

    def random_time_on(self, day: datetime) -> datetime:
        start = day.replace(hour=self.work_start.hour, minute=self.work_start.minute, second=0, microsecond=0)
        end = day.replace(hour=max(self.work_start.hour, self.work_end.hour - 4), minute=0, second=0, microsecond=0)
        seconds = int((end - start).total_seconds())
        return start + timedelta(seconds=self.rng.randint(0, max(seconds, 60)))

    # --- ciclo de vida de um motor ------------------------------------------------
    def engine(self, opened_at: datetime, *, stop_at: datetime, plan: str | None = None) -> None:
        """Simula uma visita; passos com horário depois de `stop_at` ficam para o futuro (visita aberta)."""
        rng = self.rng
        serial = self.next_serial()
        origin = self.origin()
        engine_type = rng.choice(self.types)
        self.stats["engines"] += 1
        plan = plan or rng.choices(["ok", "rework", "direct_ok", "new_deviation", "external"], [66, 15, 5, 9, 5])[0]

        if plan == "external":
            repair, location = rng.choice(EXTERNAL_REPAIRS)
            result = self.run(
                "externo",
                commands.open_external_case,
                engine_serial=serial,
                engine_type=engine_type,
                origin="POS_VENDA",
                occurrence=self.defect("POS_VENDA"),
                repair_description=repair,
                repair_location=location,
                actor_username=SUPERVISOR,
                source_system=SOURCE,
                idempotency_key=self.key(serial, "external"),
                now=opened_at,
            )
            if result is None:
                return
            t = opened_at + timedelta(minutes=rng.randint(40, 180))
            if t < stop_at:
                self.run(
                    "ok externo",
                    commands.confirm_ok,
                    result.case_id,
                    result.row_version,
                    SUPERVISOR,
                    comment="Teste aprovado após reparo externo",
                    source_system=SOURCE,
                    idempotency_key=self.key(serial, "external-ok"),
                    now=t,
                )
            return

        actor, source = self.actor_for(origin)
        result = self.run(
            "abrir",
            commands.register_deviation,
            engine_serial=serial,
            engine_type=engine_type,
            origin=origin,
            description=self.defect(origin),
            actor_username=actor,
            source_system=source,
            source_record_id=f"DEMO-{serial}-1" if source != SOURCE else None,
            idempotency_key=self.key(serial, "open"),
            now=opened_at,
        )
        if result is None:
            return
        case_id, version = result.case_id, result.row_version
        t = opened_at

        def step(minutes: tuple[int, int]) -> datetime | None:
            nonlocal t
            t = t + timedelta(minutes=rng.randint(*minutes))
            return t if t < stop_at else None

        # Segundo desvio enquanto NOK (multi-origem).
        if rng.random() < 0.18 and step((3, 25)):
            other = self.origin(exclude=origin)
            res = self.run(
                "ocorrência",
                commands.add_occurrence,
                case_id,
                self.defect(other),
                version,
                MECHANIC,
                origin=other,
                source_system=SOURCE,
                idempotency_key=self.key(serial, "occ-1"),
                now=t,
            )
            if res:
                version = res.row_version

        for cycle in range(3):
            if not step((12, 80)):
                return
            res = self.run(
                "iniciar",
                commands.start_repair,
                case_id,
                version,
                MECHANIC,
                source_system=SOURCE,
                idempotency_key=self.key(serial, f"start-{cycle}"),
                now=t,
            )
            if res is None:
                return
            version = res.row_version
            if rng.random() < 0.12 and step((5, 30)):
                res = self.run(
                    "comentário",
                    commands.add_comment,
                    case_id,
                    rng.choice(COMMENTS),
                    MECHANIC,
                    source_system=SOURCE,
                    idempotency_key=self.key(serial, f"comment-{cycle}"),
                    now=t,
                )
            if not step((25, 190)):
                return
            res = self.run(
                "concluir",
                commands.complete_repair,
                case_id,
                version,
                rng.choice(REPAIRS),
                rng.random() < 0.82,
                MECHANIC,
                source_system=SOURCE,
                idempotency_key=self.key(serial, f"complete-{cycle}"),
                now=t,
            )
            if res is None:
                return
            version = res.row_version
            if not step((15, 120)):
                return
            if plan == "new_deviation" and cycle == 0:
                other = self.origin(exclude=origin)
                res = self.run(
                    "novo desvio",
                    commands.register_deviation,
                    engine_serial=serial,
                    engine_type=engine_type,
                    origin=other,
                    description=self.defect(other),
                    actor_username=C.ACTOR_INTEGRATION_DEFAULT,
                    source_system=C.SOURCE_INTEGRATION_DEFAULT,
                    source_record_id=f"DEMO-{serial}-2",
                    idempotency_key=self.key(serial, "deviation-2"),
                    now=t,
                )
                if res is None:
                    return
                version = res.row_version
                continue
            if plan in ("rework", "direct_ok") and cycle == 0:
                res = self.run(
                    "reprovar",
                    commands.return_to_nok,
                    case_id,
                    version,
                    rng.choice(TEST_FAILURES),
                    SUPERVISOR,
                    source_system=SOURCE,
                    idempotency_key=self.key(serial, "return-0"),
                    now=t,
                )
                if res is None:
                    return
                version = res.row_version
                if plan == "direct_ok":
                    if not step((10, 45)):
                        return
                    self.run(
                        "ok direto",
                        commands.direct_ok,
                        case_id,
                        version,
                        "Reteste aprovado no banco de provas após ajuste de conector; sem nova desmontagem.",
                        SUPERVISOR,
                        source_system=SOURCE,
                        idempotency_key=self.key(serial, "direct-ok"),
                        now=t,
                    )
                    return
                continue
            self.run(
                "aprovar",
                commands.confirm_ok,
                case_id,
                version,
                SUPERVISOR,
                source_system=SOURCE,
                idempotency_key=self.key(serial, f"ok-{cycle}"),
                now=t,
            )
            return

    # --- cenário completo -----------------------------------------------------------
    def history(self, days: int, per_day: int) -> None:
        today = timezone.localtime(self.now).replace(hour=0, minute=0, second=0, microsecond=0)
        for offset in range(days, 0, -1):
            day = today - timedelta(days=offset)
            for _ in range(max(1, int(self.rng.gauss(per_day, 2)))):
                self.engine(self.random_time_on(day), stop_at=self.now)
        # Hoje: motores abertos de madrugada até ~3h30 atrás (a maioria já fecha como OK hoje).
        first = max(today, self.now - timedelta(hours=12))
        last = self.now - timedelta(hours=3, minutes=30)
        if last > first:
            span = int((last - first).total_seconds())
            for _ in range(max(2, per_day // 2)):
                self.engine(first + timedelta(seconds=self.rng.randint(0, span)), stop_at=self.now, plan="ok")

    def current_shift(self) -> None:
        """Motores abertos agora, em todos os status, para o painel nascer cheio."""
        now = self.now
        plans = [
            # (minutos atrás da abertura, plano, até onde avança)
            *[(m, "ok", 0) for m in (4, 9, 16, 24, 38, 55, 70)],
            *[(m, "ok", 1) for m in (95, 120, 150, 185)],
            *[(m, "ok", 2) for m in (140, 175, 210, 260, 300)],
            (230, "rework", 3),
            (280, "rework", 3),
        ]
        for minutes, plan, depth in plans:
            opened = now - timedelta(minutes=minutes)
            self._open_until(opened, plan, depth)

    def _open_until(self, opened_at: datetime, plan: str, depth: int) -> None:
        """depth: 0 = NOK, 1 = EM REPARO, 2 = AGUARDANDO TESTE, 3 = NOK com retrabalho."""
        rng = self.rng
        serial = self.next_serial()
        origin = self.origin()
        engine_type = rng.choice(self.types)
        actor, source = self.actor_for(origin)
        self.stats["engines"] += 1
        res = self.run(
            "abrir",
            commands.register_deviation,
            engine_serial=serial,
            engine_type=engine_type,
            origin=origin,
            description=self.defect(origin),
            actor_username=actor,
            source_system=source,
            source_record_id=f"DEMO-{serial}-1" if source != SOURCE else None,
            idempotency_key=self.key(serial, "open"),
            now=opened_at,
        )
        if res is None or depth == 0:
            if res is not None and rng.random() < 0.3:
                other = self.origin(exclude=origin)
                self.run(
                    "ocorrência",
                    commands.add_occurrence,
                    res.case_id,
                    self.defect(other),
                    res.row_version,
                    MECHANIC,
                    origin=other,
                    source_system=SOURCE,
                    idempotency_key=self.key(serial, "occ-1"),
                    now=opened_at + timedelta(minutes=1),
                )
            return
        span = (self.now - opened_at).total_seconds()
        moments = sorted(opened_at + timedelta(seconds=span * fraction) for fraction in (0.18, 0.5, 0.72, 0.9))
        res = self.run(
            "iniciar",
            commands.start_repair,
            res.case_id,
            res.row_version,
            MECHANIC,
            source_system=SOURCE,
            idempotency_key=self.key(serial, "start-0"),
            now=moments[0],
        )
        if res is None or depth == 1:
            return
        res = self.run(
            "concluir",
            commands.complete_repair,
            res.case_id,
            res.row_version,
            rng.choice(REPAIRS),
            rng.random() < 0.8,
            MECHANIC,
            source_system=SOURCE,
            idempotency_key=self.key(serial, "complete-0"),
            now=moments[1],
        )
        if res is None or depth == 2:
            return
        self.run(
            "reprovar",
            commands.return_to_nok,
            res.case_id,
            res.row_version,
            rng.choice(TEST_FAILURES),
            SUPERVISOR,
            source_system=SOURCE,
            idempotency_key=self.key(serial, "return-0"),
            now=moments[2],
        )

    def snapshot(self) -> None:
        """Leitura da linha inicial (o simulador Java passa a atualizar depois)."""
        open_cases = list(RepairCase.objects.filter(closed_at__isnull=True).order_by("opened_at"))
        queue = []
        position = 1
        in_repair = [case for case in open_cases if case.current_status == C.IN_REPAIR]
        held = [case for case in open_cases if case.current_status == C.REPAIRED][:1]
        slots = {case.engine_serial: pos for case, pos in zip(in_repair, (12, 37, 48, 63, 79, 95), strict=False)}
        slots.update({case.engine_serial: 41 for case in held})
        reserved = {pos: serial for serial, pos in slots.items()}
        while position <= 110:
            serial = reserved.get(position) or f"SQ{self.seed % 100:02d}{position:05d}"
            local = "MECANICA/TESTE" if serial in slots else "LINHA"
            queue.append({"engineSerial": serial, "position": position, "local": local})
            position += 1
        telemetry.save_snapshot(
            {
                "source": "DEMO_SEED",
                "readAt": self.now.isoformat(),
                "lines": {
                    "BASE": {"running": True, "taktSeconds": 96.5, "timeLeftSeconds": 41},
                    "FINAL": {"running": True, "taktSeconds": 118, "timeLeftSeconds": 73},
                },
                "sequence": {"running": True, "taktSeconds": 150, "remainingSeconds": 88, "queue": queue},
            },
            now=self.now,
        )


class Command(BaseCommand):
    help = "Cria usuários de demonstração e um histórico fictício de reparos de motores."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30, help="Dias de histórico (padrão 30).")
        parser.add_argument("--per-day", type=int, default=9, help="Média de motores por dia (padrão 9).")
        parser.add_argument("--seed", type=int, default=2026, help="Semente aleatória (mesma semente = mesmos dados).")
        parser.add_argument("--if-empty", action="store_true", help="Não faz nada se já existir alguma visita.")
        parser.add_argument("--no-users", action="store_true", help="Não cria os usuários de demonstração.")
        parser.add_argument(
            "--password",
            default=os.environ.get("ERC_DEMO_PASSWORD", "demo1234"),
            help="Senha dos usuários criados (padrão: ERC_DEMO_PASSWORD ou demo1234).",
        )

    def handle(self, *args, **options):
        if options["if_empty"] and RepairCase.objects.exists():
            self.stdout.write("Já existem visitas: seed_demo ignorado (--if-empty).")
            return
        if not options["no_users"]:
            self.create_users(options["password"])
        now = timezone.now().replace(microsecond=0)
        seeder = Seeder(random.Random(options["seed"]), now, options["seed"], self.stdout)
        seeder.history(max(options["days"], 0), max(options["per_day"], 1))
        seeder.snapshot()  # antes do turno atual: origens com cronômetro já nascem com prazo
        seeder.current_shift()
        seeder.snapshot()  # de novo, agora com os motores EM REPARO do turno na fila
        stats = seeder.stats
        self.stdout.write(
            self.style.SUCCESS(
                f"Demonstração pronta: {stats['engines']} motores, {stats['commands']} comandos "
                f"({stats['failures']} recusados)."
            )
        )

    def create_users(self, password: str) -> None:
        operate = Permission.objects.get(content_type__app_label="repair", codename="operate_panel")
        direct = Permission.objects.get(content_type__app_label="repair", codename="direct_ok")
        mechanics, _ = Group.objects.get_or_create(name="Mecânicos")
        mechanics.permissions.add(operate)
        supervisors, _ = Group.objects.get_or_create(name="Supervisores")
        # O admin é só consulta (ReadOnlyAdmin): o supervisor recebe apenas as permissões de visualização.
        view_models = ("repaircase", "repairevent", "repairoccurrence", "linesnapshot", "integrationmessage")
        views = Permission.objects.filter(
            content_type__app_label="repair", codename__in=[f"view_{name}" for name in view_models]
        )
        supervisors.permissions.add(operate, direct, *views)
        user_model = get_user_model()
        for username, first_name, group, staff in (
            (MECHANIC, "Mecânico", mechanics, False),
            (SUPERVISOR, "Supervisor", supervisors, True),
        ):
            user, created = user_model.objects.get_or_create(
                username=username, defaults={"first_name": first_name, "last_name": "Demo", "is_staff": staff}
            )
            if created:
                user.set_password(password)
                user.save()
            user.groups.add(group)
            self.stdout.write(f"Usuário {username}: {'criado' if created else 'já existia'} (grupo {group.name}).")
