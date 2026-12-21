"""Atalhos para montar cenários nos testes (sempre pelos comandos reais)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from repair import constants as C
from repair.services import commands, telemetry
from repair.services.results import CommandResult

# 10:00 em São Paulo (UTC-3): dentro da janela útil 06:00-23:00 do catálogo.
NOW = datetime(2026, 3, 10, 13, 0, tzinfo=UTC)
ACTOR = "teste.mecanico"


def at(minutes: float = 0) -> datetime:
    return NOW + timedelta(minutes=minutes)


def ok(result: CommandResult) -> CommandResult:
    assert result.success, f"{result.result_code}: {result.message}"
    return result


def open_nok(
    serial: str = "TST000001",
    *,
    origin: str = "MANUAL",
    occurrence: str = "Vazamento de óleo no cárter",
    engine_type: str = "1.6 FLEX",
    now: datetime = NOW,
    **kwargs: Any,
) -> CommandResult:
    return ok(
        commands.open_case(
            engine_serial=serial,
            engine_type=engine_type,
            origin=origin,
            occurrence=occurrence,
            actor_username=ACTOR,
            now=now,
            **kwargs,
        )
    )


def start(result: CommandResult, now: datetime = NOW) -> CommandResult:
    return ok(commands.start_repair(result.case_id, result.row_version, ACTOR, now=now))


def complete(
    result: CommandResult,
    direct_run: bool = True,
    now: datetime = NOW,
    description: str = "Junta do cárter substituída",
) -> CommandResult:
    return ok(commands.complete_repair(result.case_id, result.row_version, description, direct_run, ACTOR, now=now))


def fail_test(result: CommandResult, now: datetime = NOW, reason: str = "Ruído no teste a quente") -> CommandResult:
    return ok(commands.return_to_nok(result.case_id, result.row_version, reason, ACTOR, now=now))


def approve(result: CommandResult, now: datetime = NOW) -> CommandResult:
    return ok(commands.confirm_ok(result.case_id, result.row_version, ACTOR, now=now))


def closed_case(
    serial: str = "TST000001", now: datetime = NOW, direct_run: bool = True, **kwargs: Any
) -> CommandResult:
    """Visita completa NOK -> EM REPARO -> AGUARDANDO TESTE -> OK."""
    opened = open_nok(serial, now=now, **kwargs)
    return approve(complete(start(opened, now), direct_run, now), now)


def line_snapshot(
    *,
    read_at: datetime = NOW,
    base_takt: float | None = 100.0,
    final_left: float | None = 200.0,
    sequence_takt: float = 150.0,
    remaining: float | None = 88.0,
    queue: list[dict[str, Any]] | None = None,
    running: bool = True,
) -> dict[str, Any]:
    """Snapshot no formato que `telemetry.latest_snapshot()` devolve (readAt como datetime)."""
    error, snapshot = telemetry.parse_snapshot(
        {
            "source": "TESTE",
            "readAt": read_at.isoformat(),
            "lines": {
                "BASE": {"running": True, "taktSeconds": base_takt, "timeLeftSeconds": 40},
                "FINAL": {"running": True, "taktSeconds": 118, "timeLeftSeconds": final_left},
            },
            "sequence": {
                "running": running,
                "taktSeconds": sequence_takt,
                "remainingSeconds": remaining,
                "queue": queue or [],
            },
        }
    )
    assert error is None, error
    snapshot["readAt"] = read_at
    return snapshot


def queue_item(serial: str, position: int, held: bool = False) -> dict[str, Any]:
    return {"engineSerial": serial, "position": position, "local": "MECANICA/TESTE" if held else "LINHA"}


def user(username: str, *codenames: str, password: str = "senha-teste-123"):
    account = get_user_model().objects.create_user(username=username, password=password)
    for codename in codenames:
        account.user_permissions.add(Permission.objects.get(content_type__app_label="repair", codename=codename))
    return account


def mechanic():
    return user("mecanico.teste", "operate_panel")


def supervisor():
    return user("supervisor.teste", "operate_panel", "direct_ok")


__all__ = [
    "ACTOR",
    "NOW",
    "C",
    "approve",
    "at",
    "closed_case",
    "complete",
    "fail_test",
    "line_snapshot",
    "mechanic",
    "ok",
    "open_nok",
    "queue_item",
    "start",
    "supervisor",
    "user",
]
