"""Leituras do painel (lado de consulta). Nunca lançam erro de banco para a tela.

Equivale aos scripts de leitura e de montagem de tela do projeto Ignition original:
KPIs, filas paginadas de cards, popup de OK do dia, dock de detalhes, prévia
do cadastro de NOK e consulta de NDR permanente.

Sem banco, a tela recebe `available: False` e o texto "SEM CONEXÃO COM O
BANCO" em vez de zeros falsos.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, TypeVar

from django.db import DatabaseError
from django.utils import timezone

from .. import catalog
from .. import constants as C
from ..models import format_row_version
from . import checks, predictions, queries, telemetry

logger = logging.getLogger("repair.reads")

T = TypeVar("T")
QUEUE_STATUSES = (C.NOK, C.IN_REPAIR, C.REPAIRED)
_SEARCH_CLEAN = re.compile(r"[^A-Z0-9]")


# --- utilitários ---------------------------------------------------------------
def day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """Início de hoje e de amanhã no fuso da planta (aware)."""
    start = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def when(value: Any) -> str:
    """dd/mm/aaaa hh:mm no fuso da planta, ou '' quando não houver data."""
    return predictions.format_full(value) if isinstance(value, datetime) else ""


def direct_run_text(value: bool | None) -> str:
    if value is None:
        return C.UNAVAILABLE
    return "DR" if value else "NDR"


def _safe(label: str, func: Callable[[], T]) -> tuple[bool, T | None]:
    try:
        return True, func()
    except DatabaseError as error:
        logger.warning("Leitura %s indisponível: %s", label, error)
        return False, None


@dataclass(frozen=True)
class PanelFilters:
    """Filtros do cabeçalho do painel: série (parcial), tipo de motor e origem."""

    search: str = ""
    engine_type: str = ""
    origin: str = ""

    @classmethod
    def from_params(cls, params: Mapping[str, Any]) -> PanelFilters:
        search = _SEARCH_CLEAN.sub("", str(params.get("search") or "").upper())[: C.SERIAL_MAX_LENGTH]
        engine_type = catalog.normalize_engine_type(params.get("engineType"))[: C.SHORT_TEXT_MAX_LENGTH]
        raw_origin = params.get("origin")
        origin = "" if checks.is_blank(raw_origin) else catalog.normalize_origin(raw_origin)[: C.SHORT_TEXT_MAX_LENGTH]
        return cls(search=search, engine_type=engine_type, origin=origin)

    def as_query_params(self) -> dict[str, str]:
        return {"search": self.search, "engine_type": self.engine_type, "origin": self.origin}

    def as_dict(self) -> dict[str, str]:
        return {"search": self.search, "engineType": self.engine_type, "origin": self.origin}


def parse_page(value: Any) -> int:
    try:
        page = int(str(value).strip())
    except (TypeError, ValueError):
        return 1
    return min(max(page, 1), 10_000)


# --- KPIs -------------------------------------------------------------------------
def summary(filters: PanelFilters, now: datetime | None = None) -> dict[str, Any]:
    now = now or timezone.now()
    today_start, tomorrow_start = day_bounds(now)
    ok, row = _safe(
        "summary",
        lambda: queries.run_one(
            "dashboard_summary", today_start=today_start, tomorrow_start=tomorrow_start, **filters.as_query_params()
        ),
    )
    keys = (
        ("nok", "NOK_COUNT"),
        ("inRepair", "IN_REPAIR_COUNT"),
        ("repaired", "REPAIRED_COUNT"),
        ("okToday", "OK_TODAY_COUNT"),
    )
    if not ok or row is None:
        return {
            "available": False,
            "message": C.NO_CONNECTION_TEXT,
            "counts": {key: None for key, _ in keys},
            "display": {key: C.UNAVAILABLE for key, _ in keys},
            "oldestOpenAt": None,
            "filters": filters.as_dict(),
            "generatedAt": now.isoformat(),
        }
    counts = {key: int(row[column] or 0) for key, column in keys}
    return {
        "available": True,
        "message": "",
        "counts": counts,
        "display": {key: str(value) for key, value in counts.items()},
        "oldestOpenAt": iso(row["OLDEST_OPEN_AT"]),
        "filters": filters.as_dict(),
        "generatedAt": now.isoformat(),
    }


# --- filas de cards ---------------------------------------------------------------
def _occurrences_by_case(case_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {case_id: [] for case_id in case_ids}
    if not case_ids:
        return grouped
    for row in queries.run_chunked("occurrences_for_cases", "case_ids", case_ids):
        grouped.setdefault(row["CASE_ID"], []).append(
            {
                "id": row["OCCURRENCE_ID"],
                "origin": row["ORIGIN"],
                "description": row["DESCRIPTION"],
                "created_at": row["CREATED_AT"],
            }
        )
    return grouped


def queue(status: str, filters: PanelFilters, page: int = 1, now: datetime | None = None) -> dict[str, Any]:
    """Uma página (até PAGE_SIZE motores) da coluna do status, já no formato de card."""
    now = now or timezone.now()
    status = str(status or "").strip().upper()
    base = {
        "status": status,
        "statusDisplay": C.STATUS_DISPLAY.get(status, status),
        "page": page,
        "pageSize": C.PAGE_SIZE,
        "hasMore": False,
        "cards": [],
        "filters": filters.as_dict(),
        "generatedAt": now.isoformat(),
    }
    if status not in QUEUE_STATUSES:
        return {**base, "available": False, "message": "Status inválido."}

    def load() -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
        rows = queries.run(
            "open_queue",
            status=status,
            page_size=C.PAGE_SIZE + 1,
            offset=(page - 1) * C.PAGE_SIZE,
            **filters.as_query_params(),
        )
        return rows, _occurrences_by_case([row["CASE_ID"] for row in rows[: C.PAGE_SIZE]])

    ok, loaded = _safe(f"queue {status}", load)
    if not ok or loaded is None:
        return {**base, "available": False, "message": C.NO_CONNECTION_TEXT}
    rows, occurrences = loaded
    snapshot = telemetry.latest_snapshot()
    cards = [
        predictions.build_card(row, snapshot, now, occurrences.get(row["CASE_ID"], [])) for row in rows[: C.PAGE_SIZE]
    ]
    return {**base, "available": True, "message": "", "hasMore": len(rows) > C.PAGE_SIZE, "cards": cards}


def today_ok(
    filters: PanelFilters, page: int = 1, now: datetime | None = None, include_audit: bool = True
) -> dict[str, Any]:
    now = now or timezone.now()
    today_start, tomorrow_start = day_bounds(now)
    ok, rows = _safe(
        "today_ok",
        lambda: queries.run(
            "today_ok",
            today_start=today_start,
            tomorrow_start=tomorrow_start,
            page_size=C.PAGE_SIZE + 1,
            offset=(page - 1) * C.PAGE_SIZE,
            **filters.as_query_params(),
        ),
    )
    base = {"page": page, "pageSize": C.PAGE_SIZE, "filters": filters.as_dict(), "generatedAt": now.isoformat()}
    if not ok or rows is None:
        return {**base, "available": False, "message": C.NO_CONNECTION_TEXT, "hasMore": False, "items": []}
    items = [
        {
            "caseId": row["CASE_ID"],
            "engineSerial": row["ENGINE_SERIAL"],
            "visitNumber": row["VISIT_NUMBER"],
            "engineType": row["ENGINE_TYPE"] or "",
            "origin": row["ORIGIN"],
            "originLabel": catalog.origin_label(row["ORIGIN"]),
            "entryModeLabel": C.ENTRY_MODE_DISPLAY.get(row["ENTRY_MODE"], row["ENTRY_MODE"]),
            "reworkCount": row["REWORK_COUNT"],
            "directRun": row["DIRECT_RUN"],
            "directRunText": direct_run_text(row["DIRECT_RUN"]),
            "okAt": iso(row["OK_AT"]),
            "okAtText": when(row["OK_AT"]),
            "okBy": row["OK_BY"] if include_audit else C.UNAVAILABLE,
        }
        for row in rows[: C.PAGE_SIZE]
    ]
    return {**base, "available": True, "message": "", "hasMore": len(rows) > C.PAGE_SIZE, "items": items}


# --- dock de detalhes ----------------------------------------------------------------
def event_view(row: Mapping[str, Any], include_audit: bool = True) -> dict[str, Any]:
    from_status = row.get("FROM_STATUS")
    to_status = row.get("TO_STATUS")
    origin = row.get("ORIGIN")
    return {
        "eventId": row.get("EVENT_ID"),
        "caseId": row.get("CASE_ID"),
        "sequenceNumber": row.get("SEQUENCE_NUMBER"),
        "eventType": row.get("EVENT_TYPE"),
        "eventLabel": C.EVENT_DISPLAY.get(row.get("EVENT_TYPE"), row.get("EVENT_TYPE")),
        "fromStatus": from_status,
        "fromStatusDisplay": C.STATUS_DISPLAY.get(from_status, from_status or ""),
        "toStatus": to_status,
        "toStatusDisplay": C.STATUS_DISPLAY.get(to_status, to_status or ""),
        "occurredAt": iso(row.get("OCCURRED_AT")),
        "occurredAtText": predictions.format_full(row.get("OCCURRED_AT")),
        "actor": row.get("ACTOR_USERNAME") if include_audit else C.UNAVAILABLE,
        "origin": origin,
        "originLabel": catalog.origin_label(origin) if origin else "",
        "reasonCode": row.get("REASON_CODE"),
        "comment": row.get("COMMENT") or "",
        "repairDescription": row.get("REPAIR_DESCRIPTION") or "",
        "repairLocation": row.get("REPAIR_LOCATION") or "",
        "directRun": row.get("DIRECT_RUN"),
        "directRunText": direct_run_text(row.get("DIRECT_RUN")) if row.get("DIRECT_RUN") is not None else "",
        "sourceSystem": row.get("SOURCE_SYSTEM") if include_audit else C.UNAVAILABLE,
    }


def occurrence_view(row: Mapping[str, Any], include_audit: bool = True) -> dict[str, Any]:
    return {
        "occurrenceId": row["OCCURRENCE_ID"],
        "origin": row["ORIGIN"],
        "originLabel": catalog.origin_label(row["ORIGIN"]),
        "description": row["DESCRIPTION"],
        "createdAt": iso(row["CREATED_AT"]),
        "createdAtText": predictions.format_full(row["CREATED_AT"]),
        "createdBy": row["CREATED_BY"] if include_audit else C.UNAVAILABLE,
        "sourceSystem": row["SOURCE_SYSTEM"] if include_audit else C.UNAVAILABLE,
    }


def engine_ndr(engine_serial: Any) -> dict[str, Any]:
    """NDR permanente: um 'Não' explícito em qualquer visita trava o Direct Run do motor."""
    serial = checks.normalize_serial(engine_serial)
    if checks.validate_serial(serial):
        return {"available": True, "engineSerial": serial, "ndr": False, "at": None, "visitNumber": None, "message": ""}
    ok, row = _safe("engine_ndr", lambda: queries.run_one("engine_ndr", engine_serial=serial))
    if not ok:
        return {
            "available": False,
            "engineSerial": serial,
            "ndr": False,
            "at": None,
            "visitNumber": None,
            "message": C.NO_CONNECTION_TEXT,
        }
    if row is None:
        return {"available": True, "engineSerial": serial, "ndr": False, "at": None, "visitNumber": None, "message": ""}
    return {
        "available": True,
        "engineSerial": serial,
        "ndr": True,
        "at": iso(row["OCCURRED_AT"]),
        "visitNumber": row["VISIT_NUMBER"],
        "message": (
            f"Motor marcado como NDR na visita {row['VISIT_NUMBER']} "
            f"({predictions.format_full(row['OCCURRED_AT'])}). O Direct Run fica travado em 'Não'."
        ),
    }


def case_detail(case_id: Any, now: datetime | None = None, include_audit: bool = True) -> dict[str, Any]:
    """Tudo o que o dock mostra: card (mesma previsão do painel), dados, desvios e linha do tempo."""
    now = now or timezone.now()
    if checks.validate_case_id(case_id):
        return {"available": True, "found": False, "message": "Visita inválida."}
    case_id = int(case_id)

    def load() -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[dict[str, Any]]]:
        row = queries.run_one("case_by_id", case_id=case_id)
        if row is None:
            return None, [], []
        return row, queries.run("case_occurrences", case_id=case_id), queries.run("case_events", case_id=case_id)

    ok, loaded = _safe("case_detail", load)
    if not ok or loaded is None:
        return {"available": False, "found": False, "message": C.NO_CONNECTION_TEXT}
    row, occurrence_rows, event_rows = loaded
    if row is None:
        return {"available": True, "found": False, "message": "Visita não encontrada."}
    snapshot = telemetry.latest_snapshot()
    occurrences = [
        {
            "id": item["OCCURRENCE_ID"],
            "origin": item["ORIGIN"],
            "description": item["DESCRIPTION"],
            "created_at": item["CREATED_AT"],
        }
        for item in occurrence_rows
    ]
    card = predictions.build_card(row, snapshot, now, occurrences)
    ndr = engine_ndr(row["ENGINE_SERIAL"]) if row["CLOSED_AT"] is None else None
    return {
        "available": True,
        "found": True,
        "message": "",
        "card": card,
        "case": {
            "caseId": row["CASE_ID"],
            "engineSerial": row["ENGINE_SERIAL"],
            "visitNumber": row["VISIT_NUMBER"],
            "engineType": row["ENGINE_TYPE"] or "",
            "origin": row["ORIGIN"],
            "originLabel": catalog.origin_label(row["ORIGIN"]),
            "entryMode": row["ENTRY_MODE"],
            "entryModeLabel": C.ENTRY_MODE_DISPLAY.get(row["ENTRY_MODE"], row["ENTRY_MODE"]),
            "currentStatus": row["CURRENT_STATUS"],
            "statusDisplay": C.STATUS_DISPLAY.get(row["CURRENT_STATUS"], row["CURRENT_STATUS"]),
            "isOpen": row["CLOSED_AT"] is None,
            "reworkCount": row["REWORK_COUNT"],
            "directRun": row["DIRECT_RUN"],
            "directRunText": direct_run_text(row["DIRECT_RUN"]),
            "rowVersion": format_row_version(row["ROW_VERSION"]),
            "openedAtText": when(row["OPENED_AT"]),
            "statusAtText": when(row["STATUS_AT"]),
            "firstRepairedAtText": when(row["FIRST_REPAIRED_AT"]),
            "lastRepairedAtText": when(row["LAST_REPAIRED_AT"]),
            "okAtText": when(row["OK_AT"]),
            "closedAtText": when(row["CLOSED_AT"]),
            "createdBy": row["CREATED_BY"] if include_audit else C.UNAVAILABLE,
            "updatedBy": row["UPDATED_BY"] if include_audit else C.UNAVAILABLE,
            "updatedAtText": when(row["UPDATED_AT"]),
        },
        "occurrences": [occurrence_view(item, include_audit) for item in occurrence_rows],
        "events": [event_view(item, include_audit) for item in reversed(event_rows)],
        "ndr": ndr,
        "generatedAt": now.isoformat(),
    }


# --- cadastro de NOK -----------------------------------------------------------------
def deviation_preview(engine_serial: Any) -> dict[str, Any]:
    """O que acontece se um desvio for registrado agora para este motor (popup de NOK)."""
    serial = checks.normalize_serial(engine_serial)
    error = checks.validate_serial(serial)
    if error:
        return {
            "available": True,
            "valid": False,
            "engineSerial": serial,
            "message": error,
            "openCase": None,
            "action": None,
        }
    ok, row = _safe("open_case_by_serial", lambda: queries.run_one("open_case_by_serial", engine_serial=serial))
    if not ok:
        return {
            "available": False,
            "valid": True,
            "engineSerial": serial,
            "message": C.NO_CONNECTION_TEXT,
            "openCase": None,
            "action": None,
        }
    if row is None:
        return {
            "available": True,
            "valid": True,
            "engineSerial": serial,
            "openCase": None,
            "action": C.ACTION_OPENED,
            "message": "Nenhuma visita aberta: será aberta uma nova visita NOK.",
        }
    status = row["CURRENT_STATUS"]
    if status == C.REPAIRED:
        action = C.ACTION_RETURNED_TO_NOK
        message = "Motor AGUARDANDO TESTE: o desvio retorna a visita para NOK (retrabalho +1)."
    else:
        action = C.ACTION_OCCURRENCE_ADDED
        message = f"Motor já está em {C.STATUS_DISPLAY.get(status, status)}: o desvio entra como nova ocorrência."
    return {
        "available": True,
        "valid": True,
        "engineSerial": serial,
        "action": action,
        "message": message,
        "openCase": {
            "caseId": row["CASE_ID"],
            "visitNumber": row["VISIT_NUMBER"],
            "engineType": row["ENGINE_TYPE"] or "",
            "origin": row["ORIGIN"],
            "originLabel": catalog.origin_label(row["ORIGIN"]),
            "currentStatus": status,
            "statusDisplay": C.STATUS_DISPLAY.get(status, status),
            "openedAtText": when(row["OPENED_AT"]),
        },
    }


def open_engines() -> dict[str, Any]:
    ok, rows = _safe("open_engines", lambda: queries.run("open_engines"))
    if not ok or rows is None:
        return {"available": False, "message": C.NO_CONNECTION_TEXT, "engines": []}
    return {
        "available": True,
        "message": "",
        "engines": [
            {"caseId": row["CASE_ID"], "engineSerial": row["ENGINE_SERIAL"], "currentStatus": row["CURRENT_STATUS"]}
            for row in rows
        ],
    }
