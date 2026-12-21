"""Chegada automática à mecânica (antigo Gateway Timer do Ignition).

A cada ciclo: lê todas as páginas da coluna NOK (antes de gravar, para o
OFFSET não andar no meio do ciclo), decide motor a motor com `decide` (função
pura) e move NOK -> EM REPARO quem já deveria ter chegado à mecânica pela
previsão de saída da linha.

Modos (ERC_AUTO_ARRIVAL_MODE): OFF, DRY_RUN (só registra no log) e ON.
ERC_AUTO_ARRIVAL_SINCE (opcional, 'AAAA-MM-DD HH:MM:SS' no fuso da planta ou ISO 8601):
visitas abertas antes disso nunca são movidas (protege o estoque antigo na
primeira ativação).

A chave de idempotência é derivada da visita (uuid5), então dois processos
rodando ao mesmo tempo nunca movem o mesmo motor duas vezes.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime
from typing import Any

from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .. import catalog
from .. import constants as C
from ..models import format_row_version
from . import commands, predictions, queries, telemetry

logger = logging.getLogger("repair.auto_arrival")

MODES = ("OFF", "DRY_RUN", "ON")
_RUN_LOCK = threading.Lock()


def command_id(case_id: int, visit_number: int) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"engine-repair/auto-arrival/{int(case_id)}/{int(visit_number)}")


def parse_cutoff(value: Any) -> datetime | None:
    """'' -> sem corte. Formato inválido -> ValueError (o ciclo não roda)."""
    text = str(value or "").strip()
    if not text:
        return None
    parsed = parse_datetime(text)
    if parsed is None:
        raise ValueError("INVALID_AUTO_ARRIVAL_SINCE")
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def decide(row: dict[str, Any], snapshot: dict[str, Any], now: datetime, cutoff: datetime | None) -> tuple[str, str]:
    """Decisão pura: ('MOVE', motivo) ou ('SKIP', motivo). Não lê banco nem relógio."""
    try:
        if str(row.get("CURRENT_STATUS") or "").upper() != C.NOK:
            return "SKIP", "NOT_NOK"
        rework = row.get("REWORK_COUNT")
        if not isinstance(rework, int) or rework < 0:
            return "SKIP", "INVALID_REWORK_COUNT"
        if rework:
            return "SKIP", "REWORK"
        if row.get("ENTRY_MODE") == C.ENTRY_EXTERNAL_REPAIRED:
            return "SKIP", "EXTERNAL_REPAIR"
        rule = catalog.origin_rule(catalog.normalize_origin(row.get("ORIGIN")))
        if rule is None or rule.mode == "NONE":
            return "SKIP", "UNTIMED_ORIGIN"
        opened = row.get("OPENED_AT")
        if not isinstance(opened, datetime):
            return "SKIP", "INVALID_DATE"
        if cutoff is not None and opened < cutoff:
            return "SKIP", "BEFORE_CUTOFF"
        forecast = predictions.get_forecast(row, snapshot, now)
        if forecast["type"] == "RELEASE":
            return "SKIP", "HELD_IN_SEQUENCE"
        if forecast["type"] == "LINE_EXIT" and forecast["state"] == "DUE":
            return "MOVE", "LINE_EXIT_DUE"
        return "SKIP", "NOT_DUE" if forecast["available"] else forecast["reason"]
    except Exception:
        return "SKIP", "INVALID_INPUT"


def _skip(summary: dict[str, Any], reason: str) -> None:
    summary["skippedByReason"][reason] = summary["skippedByReason"].get(reason, 0) + 1


def run_cycle(now: datetime | None = None, mode: str | None = None) -> dict[str, Any]:
    summary: dict[str, Any] = {"mode": None, "moved": 0, "wouldMove": 0, "errors": 0, "skippedByReason": {}}
    mode = str(mode or settings.ERC_AUTO_ARRIVAL_MODE or "OFF").strip().upper()
    summary["mode"] = mode
    if mode == "OFF":
        return summary
    if mode not in MODES:
        logger.warning("Chegada automática bloqueada: modo inválido %r", mode)
        _skip(summary, "INVALID_MODE")
        return summary
    if not _RUN_LOCK.acquire(blocking=False):
        _skip(summary, "CYCLE_ALREADY_RUNNING")
        return summary
    try:
        try:
            cutoff = parse_cutoff(settings.ERC_AUTO_ARRIVAL_SINCE)
        except ValueError:
            logger.warning("Chegada automática bloqueada: ERC_AUTO_ARRIVAL_SINCE inválido")
            _skip(summary, "INVALID_CUTOFF")
            return summary
        now = now or timezone.now()
        limits = catalog.get_catalog().auto_arrival
        max_pages = int(limits.get("maxPages", 20))
        max_moves = int(limits.get("maxMovesPerCycle", 25))
        rows: list[dict[str, Any]] = []
        try:
            for page in range(max_pages):
                batch = queries.run(
                    "open_queue",
                    status=C.NOK,
                    search="",
                    engine_type="",
                    origin="",
                    page_size=C.PAGE_SIZE,
                    offset=page * C.PAGE_SIZE,
                )
                rows.extend(batch)
                if len(batch) < C.PAGE_SIZE:
                    break
        except DatabaseError as error:
            logger.warning("Chegada automática: banco indisponível (%s)", error)
            summary["errors"] += 1
            return summary
        snapshot = telemetry.latest_snapshot()
        seen: set[int] = set()
        attempts = 0
        for row in rows:
            action, reason = decide(row, snapshot, now, cutoff)
            if action != "MOVE":
                _skip(summary, reason)
                continue
            case_id = row["CASE_ID"]
            if case_id in seen:
                _skip(summary, "DUPLICATE_ROW")
                continue
            seen.add(case_id)
            if attempts >= max_moves:
                _skip(summary, "CYCLE_LIMIT")
                continue
            attempts += 1
            if mode == "DRY_RUN":
                summary["wouldMove"] += 1
                logger.info("DRY_RUN visita=%s série=%s LINE_EXIT_DUE", case_id, row["ENGINE_SERIAL"])
                continue
            result = commands.start_repair(
                case_id,
                format_row_version(row["ROW_VERSION"]),
                C.ACTOR_AUTO_ARRIVAL,
                source_system=C.SOURCE_AUTO_ARRIVAL,
                source_record_id=str(case_id),
                idempotency_key=command_id(case_id, row["VISIT_NUMBER"]),
                now=now,
            )
            if result.success:
                summary["moved"] += 1
            elif result.result_code in (C.RESULT_CONFLICT, C.RESULT_INVALID_TRANSITION, C.RESULT_CASE_CLOSED):
                _skip(summary, result.result_code)
            else:
                summary["errors"] += 1
                logger.warning("Chegada automática visita=%s resultado=%s", case_id, result.result_code)
    finally:
        _RUN_LOCK.release()
    if summary["moved"] or summary["wouldMove"] or summary["errors"]:
        logger.info(
            "Chegada automática: movidos=%d simulados=%d erros=%d ignorados=%s",
            summary["moved"],
            summary["wouldMove"],
            summary["errors"],
            summary["skippedByReason"],
        )
    return summary
