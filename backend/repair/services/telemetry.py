"""Telemetria da linha publicada pelo chão de fábrica (simulador Java).

No projeto original as previsões liam tags do SCADA (takt da linha, tempo
restante do ciclo e a fila de sequenciamento). Aqui essas leituras chegam como
um JSON em POST /api/v1/integration/line-snapshot e a última leitura fica na
tabela `line_snapshot`. Este módulo valida o JSON e devolve sempre uma
estrutura completa - nunca lança erro para quem monta a tela.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Any

from django.db import DatabaseError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import LineSnapshot
from . import checks

logger = logging.getLogger("repair.telemetry")

SNAPSHOT_ID = 1
MAX_LINES = 20
MAX_QUEUE_ITEMS = 500


def empty_snapshot() -> dict[str, Any]:
    return {
        "available": False,
        "source": None,
        "readAt": None,
        "receivedAt": None,
        "lines": {},
        "sequence": {"available": False, "running": False, "taktSeconds": None, "remainingSeconds": None, "queue": []},
    }


def _number(value: Any, *, allow_zero: bool = True) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number) or number < 0 or (number == 0 and not allow_zero):
        return None
    return number


def _datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = parse_datetime(value.strip())
    else:
        return None
    if parsed is None:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def parse_snapshot(payload: Any, *, now: datetime | None = None) -> tuple[str | None, dict[str, Any]]:
    """Valida o JSON recebido. Devolve (erro, snapshot normalizado e serializável)."""
    if not isinstance(payload, dict):
        return "O corpo deve ser um objeto JSON.", {}
    now = now or timezone.now()
    read_at = _datetime(payload.get("readAt")) if payload.get("readAt") is not None else now
    if read_at is None:
        return "readAt deve ser uma data ISO 8601.", {}

    raw_lines = payload.get("lines") or {}
    if not isinstance(raw_lines, dict) or len(raw_lines) > MAX_LINES:
        return f"lines deve ser um objeto com até {MAX_LINES} linhas.", {}
    lines: dict[str, Any] = {}
    for name, data in raw_lines.items():
        if not isinstance(data, dict):
            return f"lines.{name} deve ser um objeto.", {}
        lines[str(name).strip().upper()[:30]] = {
            "running": bool(data.get("running", True)),
            "taktSeconds": _number(data.get("taktSeconds"), allow_zero=False),
            "timeLeftSeconds": _number(data.get("timeLeftSeconds")),
        }

    raw_sequence = payload.get("sequence")
    sequence = {"available": False, "running": False, "taktSeconds": None, "remainingSeconds": None, "queue": []}
    if raw_sequence is not None:
        if not isinstance(raw_sequence, dict):
            return "sequence deve ser um objeto.", {}
        raw_queue = raw_sequence.get("queue") or []
        if not isinstance(raw_queue, list) or len(raw_queue) > MAX_QUEUE_ITEMS:
            return f"sequence.queue deve ser uma lista com até {MAX_QUEUE_ITEMS} itens.", {}
        queue = []
        for item in raw_queue:
            if not isinstance(item, dict):
                return "Cada item de sequence.queue deve ser um objeto.", {}
            serial = checks.normalize_serial(item.get("engineSerial"))
            if not serial:
                continue
            position = item.get("position")
            valid_position = isinstance(position, int) and not isinstance(position, bool) and position > 0
            queue.append(
                {
                    "engineSerial": serial[:30],
                    "position": position if valid_position else None,
                    "local": str(item.get("local") or "").strip()[:40],
                }
            )
        sequence = {
            "available": True,
            "running": bool(raw_sequence.get("running", True)),
            "taktSeconds": _number(raw_sequence.get("taktSeconds"), allow_zero=False),
            "remainingSeconds": _number(raw_sequence.get("remainingSeconds")),
            "queue": queue,
        }

    snapshot = {
        "available": True,
        "source": str(payload.get("source") or "LINE_INTEGRATION").strip()[:60],
        "readAt": read_at.isoformat(),
        "lines": lines,
        "sequence": sequence,
    }
    return None, snapshot


def save_snapshot(payload: Any, *, now: datetime | None = None) -> tuple[str | None, dict[str, Any]]:
    now = now or timezone.now()
    error, snapshot = parse_snapshot(payload, now=now)
    if error:
        return error, {}
    LineSnapshot.objects.update_or_create(
        pk=SNAPSHOT_ID,
        defaults={
            "source": snapshot["source"],
            "read_at": _datetime(snapshot["readAt"]),
            "received_at": now,
            "payload": snapshot,
        },
    )
    return None, snapshot


def latest_snapshot() -> dict[str, Any]:
    """Última leitura com readAt como datetime. Sem leitura/banco fora = snapshot vazio."""
    try:
        row = LineSnapshot.objects.filter(pk=SNAPSHOT_ID).first()
    except DatabaseError as error:
        logger.warning("Leitura da telemetria indisponível: %s", error)
        return empty_snapshot()
    if row is None or not isinstance(row.payload, dict):
        return empty_snapshot()
    snapshot = empty_snapshot()
    snapshot.update(row.payload)
    snapshot["readAt"] = _datetime(row.payload.get("readAt")) or row.read_at
    snapshot["receivedAt"] = row.received_at
    snapshot["available"] = True
    return snapshot


def public_status(snapshot: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Resumo para o cabeçalho da tela (indicador 'linha ao vivo')."""
    now = now or timezone.now()
    read_at = snapshot.get("readAt")
    age = (now - read_at).total_seconds() if isinstance(read_at, datetime) else None
    return {
        "available": bool(snapshot.get("available")),
        "source": snapshot.get("source"),
        "readAt": read_at.isoformat() if isinstance(read_at, datetime) else None,
        "ageSeconds": None if age is None else max(int(age), 0),
    }
