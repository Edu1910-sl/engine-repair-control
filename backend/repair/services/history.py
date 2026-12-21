"""Histórico: abas CASOS e EVENTOS, opções de filtro e dados da exportação.

Regras de filtro (iguais ao projeto original):
  - série: começa com o texto digitado;
  - data inicial: filtra a ABERTURA da visita (aba EVENTOS: a data do evento);
  - data final: filtra o ENCERRAMENTO (inclusive o dia todo; visitas abertas
    ficam de fora quando há data final); aba EVENTOS: a data do evento;
  - origem: a visita entra se a origem dela OU de qualquer ocorrência bater;
  - Direct Run: SIM = DR; NÃO = NDR ou ainda não informado.

As colunas agregadas (todas as origens, resumo das ocorrências e tempo de
ciclo HH:MM:SS) são montadas aqui em Python, o que mantém o SQL portável.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from django.db import DatabaseError
from django.utils import timezone

from .. import catalog
from .. import constants as C
from . import predictions, queries
from .reads import direct_run_text, event_view, iso

logger = logging.getLogger("repair.history")

KINDS = ("cases", "events")
HISTORY_PAGE_SIZE = 100
MAX_LIST_ITEMS = 50
STATUS_FILTER_OPTIONS = [{"value": "", "label": "Todos"}] + [
    {"value": status, "label": C.STATUS_DISPLAY[status]} for status in C.STATUSES
]
DIRECT_RUN_OPTIONS = [
    {"value": "", "label": "Todos"},
    {"value": "SIM", "label": "Sim (DR)"},
    {"value": "NAO", "label": "Não (NDR ou não informado)"},
]
_DIRECT_RUN_VALUES = {"": "", "TODOS": "", "SIM": "SIM", "DR": "SIM", "NAO": "NAO", "NÃO": "NAO", "NDR": "NAO"}
_SERIAL_CLEAN = re.compile(r"[^A-Z0-9]")


@dataclass(frozen=True)
class HistoryFilters:
    serial: str = ""
    date_from: date | None = None
    date_to: date | None = None
    status: str = ""
    direct_run: str = ""
    origins: tuple[str, ...] = field(default_factory=tuple)
    engine_types: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "dateFrom": self.date_from.isoformat() if self.date_from else "",
            "dateTo": self.date_to.isoformat() if self.date_to else "",
            "status": self.status,
            "directRun": self.direct_run,
            "origins": list(self.origins),
            "engineTypes": list(self.engine_types),
        }


def _values(params: Mapping[str, Any], name: str) -> list[str]:
    """Aceita ?origins=A&origins=B, ?origins=A,B ou uma lista (JSON)."""
    if hasattr(params, "getlist"):
        raw = params.getlist(name)
    else:
        value = params.get(name)
        raw = value if isinstance(value, (list, tuple)) else [value]
    items: list[str] = []
    for value in raw:
        if value is None:
            continue
        items.extend(part for part in str(value).split(",") if part.strip())
    return items


def _date(value: Any, label: str) -> tuple[str | None, date | None]:
    text = str(value or "").strip()
    if not text:
        return None, None
    try:
        return None, date.fromisoformat(text[:10])
    except ValueError:
        return f"{label} inválida. Use o formato AAAA-MM-DD.", None


def parse_filters(params: Mapping[str, Any]) -> tuple[str | None, HistoryFilters]:
    serial = _SERIAL_CLEAN.sub("", str(params.get("serial") or "").upper())[: C.SERIAL_MAX_LENGTH]
    error_from, date_from = _date(params.get("dateFrom"), "Data inicial")
    error_to, date_to = _date(params.get("dateTo"), "Data final")
    status = str(params.get("status") or "").strip().upper()
    status = "" if status == "TODOS" else status
    direct_run = _DIRECT_RUN_VALUES.get(str(params.get("directRun") or "").strip().upper())
    origins = tuple(dict.fromkeys(catalog.normalize_origin(item) for item in _values(params, "origins")))
    engine_types = tuple(dict.fromkeys(catalog.normalize_engine_type(item) for item in _values(params, "engineTypes")))
    error = error_from or error_to
    if not error and date_from and date_to and date_to < date_from:
        error = "A data final não pode ser anterior à data inicial."
    if not error and status and status not in C.STATUSES:
        error = "Status inválido."
    if not error and direct_run is None:
        error = "Filtro de Direct Run inválido."
    if not error and (len(origins) > MAX_LIST_ITEMS or len(engine_types) > MAX_LIST_ITEMS):
        error = "Filtro com itens demais."
    filters = HistoryFilters(
        serial=serial,
        date_from=date_from,
        date_to=date_to,
        status=status,
        direct_run=direct_run or "",
        origins=tuple(item for item in origins if item)[:MAX_LIST_ITEMS],
        engine_types=tuple(item for item in engine_types if item)[:MAX_LIST_ITEMS],
    )
    return error, filters


def _query_params(filters: HistoryFilters) -> dict[str, Any]:
    tz = timezone.get_current_timezone()
    start = datetime.combine(filters.date_from, time.min, tzinfo=tz) if filters.date_from else None
    end = datetime.combine(filters.date_to + timedelta(days=1), time.min, tzinfo=tz) if filters.date_to else None
    return {
        "serial": filters.serial,
        "date_from": start,
        "date_to": end,
        "status": filters.status,
        "direct_run": filters.direct_run,
        "origins": list(filters.origins),
        "engine_types": list(filters.engine_types),
        "max_rows": C.HISTORY_MAX_ROWS + 1,
    }


def cycle_time(seconds: int | None) -> str:
    """HH:MM:SS mesmo acima de 24 horas (ex.: 49:05:10)."""
    if seconds is None:
        return ""
    seconds = max(int(seconds), 0)
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def _origin_info(case_origin: str, occurrences: Iterable[Mapping[str, Any]]) -> tuple[list[str], str]:
    """Todas as origens (a da visita primeiro, depois na ordem do 1º desvio) + resumo dos desvios."""
    first_seen: dict[str, int] = {case_origin: 0} if case_origin else {}
    parts: list[str] = []
    for item in occurrences:
        origin = item["ORIGIN"] or case_origin
        first_seen.setdefault(origin, int(item["OCCURRENCE_ID"]))
        parts.append(f"{catalog.origin_label(origin)}: {item['DESCRIPTION']}")
    ordered = sorted(first_seen, key=lambda origin: (0 if origin == case_origin else 1, first_seen[origin], origin))
    return ordered, " | ".join(parts)


def case_rows(filters: HistoryFilters, include_audit: bool = True) -> tuple[list[dict[str, Any]], bool]:
    rows = queries.run("case_history", **_query_params(filters))
    truncated = len(rows) > C.HISTORY_MAX_ROWS
    rows = rows[: C.HISTORY_MAX_ROWS]
    grouped: dict[int, list[dict[str, Any]]] = {}
    for item in queries.run_chunked("occurrences_for_cases", "case_ids", [row["CASE_ID"] for row in rows]):
        grouped.setdefault(item["CASE_ID"], []).append(item)
    result = []
    for row in rows:
        origins, summary = _origin_info(row["ORIGIN"], grouped.get(row["CASE_ID"], []))
        opened, closed = row["OPENED_AT"], row["CLOSED_AT"]
        seconds = (
            int((closed - opened).total_seconds())
            if isinstance(opened, datetime) and isinstance(closed, datetime)
            else None
        )
        result.append(
            {
                "caseId": row["CASE_ID"],
                "engineSerial": row["ENGINE_SERIAL"],
                "visitNumber": row["VISIT_NUMBER"],
                "engineType": row["ENGINE_TYPE"] or "",
                "origin": row["ORIGIN"],
                "origins": origins,
                "originsText": ", ".join(catalog.origin_label(origin) for origin in origins),
                "occurrenceSummary": summary,
                "entryMode": row["ENTRY_MODE"],
                "entryModeLabel": C.ENTRY_MODE_DISPLAY.get(row["ENTRY_MODE"], row["ENTRY_MODE"]),
                "currentStatus": row["CURRENT_STATUS"],
                "statusDisplay": C.STATUS_DISPLAY.get(row["CURRENT_STATUS"], row["CURRENT_STATUS"]),
                "directRun": row["DIRECT_RUN"],
                "directRunText": direct_run_text(row["DIRECT_RUN"]),
                "reworkCount": row["REWORK_COUNT"],
                "repairSummary": row["REPAIR_SUMMARY"] or "",
                "openedAt": iso(opened),
                "openedAtText": predictions.format_full(opened),
                "closedAt": iso(closed),
                "closedAtText": predictions.format_full(closed) if closed else "",
                "cycleSeconds": seconds,
                "cycleTime": cycle_time(seconds),
                "_openedAt": opened,
                "_closedAt": closed,
            }
        )
    return result, truncated


def event_rows(filters: HistoryFilters, include_audit: bool = True) -> tuple[list[dict[str, Any]], bool]:
    rows = queries.run("event_history", **_query_params(filters))
    truncated = len(rows) > C.HISTORY_MAX_ROWS
    result = []
    for row in rows[: C.HISTORY_MAX_ROWS]:
        view = event_view(row, include_audit)
        view.update(
            engineSerial=row["ENGINE_SERIAL"],
            visitNumber=row["VISIT_NUMBER"],
            engineType=row["ENGINE_TYPE"] or "",
            _occurredAt=row["OCCURRED_AT"],
        )
        result.append(view)
    return result, truncated


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if not key.startswith("_")}


def search(kind: str, filters: HistoryFilters, page: int = 1, include_audit: bool = True) -> dict[str, Any]:
    """Uma página do histórico (até 100 linhas), com o total encontrado (máx. 5000)."""
    loader = case_rows if kind == "cases" else event_rows
    base = {
        "kind": kind,
        "filters": filters.as_dict(),
        "page": page,
        "pageSize": HISTORY_PAGE_SIZE,
        "maxRows": C.HISTORY_MAX_ROWS,
    }
    try:
        rows, truncated = loader(filters, include_audit)
    except DatabaseError as error:
        logger.warning("Histórico indisponível: %s", error)
        return {
            **base,
            "available": False,
            "message": C.NO_CONNECTION_TEXT,
            "rows": [],
            "total": 0,
            "pages": 0,
            "truncated": False,
        }
    pages = max((len(rows) + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE, 1)
    page = min(page, pages)
    start = (page - 1) * HISTORY_PAGE_SIZE
    message = (
        f"Mostrando as {C.HISTORY_MAX_ROWS} linhas mais recentes. Refine os filtros para ver o restante."
        if truncated
        else ""
    )
    return {
        **base,
        "page": page,
        "available": True,
        "message": message,
        "rows": [_public(row) for row in rows[start : start + HISTORY_PAGE_SIZE]],
        "total": len(rows),
        "pages": pages,
        "truncated": truncated,
    }


def options() -> dict[str, Any]:
    """Opções dos filtros: origens e tipos que existem no banco + status e Direct Run fixos."""
    try:
        origins = [row["OPTION_VALUE"] for row in queries.run("history_origins")]
        engine_types = [row["OPTION_VALUE"] for row in queries.run("history_engine_types")]
        available = True
    except DatabaseError as error:
        logger.warning("Opções do histórico indisponíveis: %s", error)
        origins, engine_types, available = [], [], False
    return {
        "available": available,
        "message": "" if available else C.NO_CONNECTION_TEXT,
        "origins": [{"value": code, "label": catalog.origin_label(code)} for code in origins],
        "engineTypes": [{"value": value, "label": value} for value in engine_types],
        "statuses": STATUS_FILTER_OPTIONS,
        "directRun": DIRECT_RUN_OPTIONS,
    }
