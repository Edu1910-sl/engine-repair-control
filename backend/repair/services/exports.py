"""Exportação do histórico para Excel (.xlsx) com os mesmos filtros da tela.

- datas gravadas como data/hora do Excel no fuso da planta (dd/mm/aaaa hh:mm);
- texto que começa com = + - @ (ou tab/enter) recebe um apóstrofo na frente,
  para o Excel nunca interpretar dado digitado como fórmula (CSV/Formula injection).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from io import BytesIO
from typing import Any

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import history

DATE_FORMAT = "dd/mm/yyyy hh:mm"
_RISKY_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_HEADER_FILL = PatternFill("solid", fgColor="0B1F3A")
_HEADER_FONT = Font(bold=True, color="FFFFFF")

Column = tuple[str, int, Callable[[dict[str, Any]], Any]]

CASE_COLUMNS: list[Column] = [
    ("Nº de série", 16, lambda r: r["engineSerial"]),
    ("Visita", 8, lambda r: r["visitNumber"]),
    ("Tipo de motor", 14, lambda r: r["engineType"]),
    ("Origens", 34, lambda r: r["originsText"]),
    ("Ocorrências", 60, lambda r: r["occurrenceSummary"]),
    ("Entrada", 16, lambda r: r["entryModeLabel"]),
    ("Status", 18, lambda r: r["statusDisplay"]),
    ("Direct Run", 11, lambda r: r["directRunText"]),
    ("Retrabalhos", 12, lambda r: r["reworkCount"]),
    ("Último reparo", 40, lambda r: r["repairSummary"]),
    ("Abertura", 17, lambda r: r["_openedAt"]),
    ("Encerramento", 17, lambda r: r["_closedAt"]),
    ("Tempo de ciclo", 14, lambda r: r["cycleTime"]),
    ("Tempo de ciclo (s)", 16, lambda r: r["cycleSeconds"]),
]

EVENT_COLUMNS: list[Column] = [
    ("Data/hora", 17, lambda r: r["_occurredAt"]),
    ("Nº de série", 16, lambda r: r["engineSerial"]),
    ("Visita", 8, lambda r: r["visitNumber"]),
    ("Tipo de motor", 14, lambda r: r["engineType"]),
    ("Evento", 30, lambda r: r["eventLabel"]),
    ("De", 18, lambda r: r["fromStatusDisplay"]),
    ("Para", 18, lambda r: r["toStatusDisplay"]),
    ("Usuário", 22, lambda r: r["actor"]),
    ("Origem", 22, lambda r: r["originLabel"]),
    ("Motivo", 26, lambda r: r["reasonCode"] or ""),
    ("Comentário", 50, lambda r: r["comment"]),
    ("Reparo", 40, lambda r: r["repairDescription"]),
    ("Direct Run", 11, lambda r: r["directRunText"]),
    ("Sistema", 16, lambda r: r["sourceSystem"]),
]


def safe_text(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(_RISKY_PREFIXES):
        return "'" + value
    return value


def _excel_value(value: Any) -> Any:
    if isinstance(value, datetime):
        # Excel não guarda fuso: grava a hora local da planta.
        return timezone.localtime(value).replace(tzinfo=None)
    return safe_text(value)


def build_workbook(kind: str, rows: list[dict[str, Any]], filters: history.HistoryFilters, truncated: bool) -> bytes:
    columns = CASE_COLUMNS if kind == "cases" else EVENT_COLUMNS
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Casos" if kind == "cases" else "Eventos"
    sheet.append([title for title, _, _ in columns])
    for cell in sheet[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(vertical="center")
    for row in rows:
        sheet.append([_excel_value(getter(row)) for _, _, getter in columns])
    for index, (_, width, _) in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row_cells in sheet.iter_rows(min_row=2):
        for cell in row_cells:
            if isinstance(cell.value, datetime):
                cell.number_format = DATE_FORMAT
    sheet.freeze_panes = "A2"
    if rows:
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{len(rows) + 1}"

    info = workbook.create_sheet("Filtros")
    info.append(["Filtro", "Valor"])
    for cell in info[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
    values = filters.as_dict()
    labels = {
        "serial": "Nº de série (começa com)",
        "dateFrom": "Data inicial",
        "dateTo": "Data final",
        "status": "Status",
        "directRun": "Direct Run",
        "origins": "Origens",
        "engineTypes": "Tipos de motor",
    }
    for key, label in labels.items():
        value = values[key]
        text = ", ".join(value) if isinstance(value, list) else value
        info.append([label, safe_text(text) or "Todos"])
    info.append(["Gerado em", timezone.localtime().replace(tzinfo=None)])
    info.cell(row=info.max_row, column=2).number_format = DATE_FORMAT
    info.append(["Linhas", len(rows)])
    if truncated:
        info.append(["Aviso", f"Limite de {len(rows)} linhas atingido: refine os filtros."])
    info.column_dimensions["A"].width = 26
    info.column_dimensions["B"].width = 50

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_history(kind: str, filters: history.HistoryFilters, include_audit: bool = True) -> tuple[bytes, str]:
    """(conteúdo .xlsx, nome do arquivo). Erros de banco sobem para a view responder 503."""
    loader = history.case_rows if kind == "cases" else history.event_rows
    rows, truncated = loader(filters, include_audit)
    content = build_workbook(kind, rows, filters, truncated)
    stamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    name = "casos" if kind == "cases" else "eventos"
    return content, f"historico_{name}_{stamp}.xlsx"
