"""Executor das named queries (equivale ao `system.db.runNamedQuery` do Ignition).

- o SQL fica em `backend/sql/queries/<nome>.sql`, um arquivo por consulta;
- parâmetros e colunas de cada consulta estão em `repair/data/contracts.json`;
- o executor recusa parâmetro faltando ou desconhecido, expande listas
  (`IN (%(origins)s)` + `%(origins_count)s`), adapta datas ao banco, devolve
  as colunas em MAIÚSCULAS (o PostgreSQL rebaixa aliases) e converte os tipos.

O mesmo SQL roda em SQLite e PostgreSQL. Com PostgreSQL o Django usa ligação
de parâmetros no cliente (padrão do psycopg 3 no Django), o que permite
comparar o próprio parâmetro com NULL ou '' nos filtros opcionais.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import connections
from django.utils import timezone
from django.utils.dateparse import parse_datetime

logger = logging.getLogger("repair.queries")

QUERY_DIR = Path(getattr(settings, "ERC_SQL_DIR", Path(settings.BASE_DIR) / "sql" / "queries"))
CONTRACTS_PATH = Path(__file__).resolve().parent.parent / "data" / "contracts.json"

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_PLACEHOLDER = re.compile(r"%\((\w+)\)s")
_LIST_TYPES = {"list[str]": str, "list[int]": int}
CHUNK_SIZE = 500


class QueryError(Exception):
    """Consulta chamada fora do contrato: erro de programação, não de dados."""


# --- carga ---------------------------------------------------------------------
@cache
def contracts() -> dict[str, Any]:
    with CONTRACTS_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)["queries"]


def contract(name: str) -> dict[str, Any]:
    try:
        return contracts()[name]
    except KeyError:
        raise QueryError(f"Consulta sem contrato: {name}") from None


@cache
def load_sql(name: str) -> str:
    """Lê o arquivo .sql sem as linhas de comentário (que poderiam conter '%')."""
    if not _NAME.match(name):
        raise QueryError(f"Nome de consulta inválido: {name!r}")
    path = QUERY_DIR / f"{name}.sql"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise QueryError(f"Arquivo de consulta não encontrado: {path.name}") from None
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("--")]
    return "\n".join(lines).strip().rstrip(";").strip()


# --- parâmetros ------------------------------------------------------------------
def _scalar(name: str, kind: str, value: Any, alias: str) -> Any:
    nullable = kind.endswith("?")
    base = kind.rstrip("?")
    if value is None:
        if nullable:
            return None
        if base == "str":
            return ""
        raise QueryError(f"Parâmetro {name} não aceita NULL")
    if base == "str":
        return str(value)
    if base == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise QueryError(f"Parâmetro {name} deve ser inteiro")
        return value
    if base == "datetime":
        if not isinstance(value, datetime) or timezone.is_naive(value):
            raise QueryError(f"Parâmetro {name} deve ser datetime com fuso")
        # SQLite guarda texto UTC sem fuso; PostgreSQL recebe o datetime como está.
        return connections[alias].ops.adapt_datetimefield_value(value)
    raise QueryError(f"Tipo de parâmetro desconhecido: {kind}")


def prepare(name: str, params: dict[str, Any], alias: str = "default") -> tuple[str, dict[str, Any]]:
    """SQL pronto + dicionário de parâmetros (só os que o SQL usa)."""
    spec = contract(name)
    declared: dict[str, str] = spec.get("params", {})
    unknown = sorted(set(params) - set(declared))
    missing = sorted(set(declared) - set(params))
    if unknown or missing:
        raise QueryError(f"{name}: parâmetros desconhecidos {unknown} / faltando {missing}")
    sql = load_sql(name)
    values: dict[str, Any] = {}
    for key, kind in declared.items():
        value = params[key]
        if kind in _LIST_TYPES:
            items = list(value or [])
            item_kind = "str" if _LIST_TYPES[kind] is str else "int"
            names = [f"{key}__{index}" for index in range(len(items))]
            for item_name, item in zip(names, items, strict=True):
                values[item_name] = _scalar(key, item_kind, item, alias)
            values[f"{key}_count"] = len(items)
            replacement = ", ".join(f"%({item_name})s" for item_name in names) or "NULL"
            sql = sql.replace(f"%({key})s", replacement)
        else:
            values[key] = _scalar(key, kind, value, alias)
    used = set(_PLACEHOLDER.findall(sql))
    absent = sorted(used - set(values))
    if absent:
        raise QueryError(f"{name}: SQL usa parâmetros fora do contrato {absent}")
    return sql, {key: values[key] for key in used}


# --- resultado -----------------------------------------------------------------
def _convert(kind: str, value: Any, tz: Any) -> Any:
    if value is None:
        return None
    base = kind.rstrip("?")
    if base == "int":
        return int(value)
    if base == "bool":
        return bool(value)
    if base == "str":
        return str(value)
    if base == "datetime":
        if isinstance(value, str):
            parsed = parse_datetime(value)
            if parsed is None:
                return None
            value = parsed
        if isinstance(value, datetime) and timezone.is_naive(value):
            value = timezone.make_aware(value, tz)
        return value
    return value


def run(name: str, *, using: str = "default", **params: Any) -> list[dict[str, Any]]:
    """Executa a consulta e devolve uma lista de dicionários (colunas em MAIÚSCULAS)."""
    spec = contract(name)
    sql, values = prepare(name, params, using)
    connection = connections[using]
    started = time.perf_counter()
    with connection.cursor() as cursor:
        cursor.execute(sql, values)
        columns = [column[0].upper() for column in cursor.description]
        rows = cursor.fetchall()
    expected = list(spec["columns"])
    if columns != expected:
        raise QueryError(f"{name}: colunas {columns} diferentes do contrato {expected}")
    tz = connection.timezone or timezone.get_current_timezone()
    types = [spec["columns"][column] for column in columns]
    result = [
        {column: _convert(kind, value, tz) for column, kind, value in zip(columns, types, row, strict=True)}
        for row in rows
    ]
    logger.debug("query %s: %d linha(s) em %.1f ms", name, len(result), (time.perf_counter() - started) * 1000)
    return result


def run_one(name: str, *, using: str = "default", **params: Any) -> dict[str, Any] | None:
    rows = run(name, using=using, **params)
    return rows[0] if rows else None


def run_chunked(
    name: str, list_param: str, values: Iterable[Any], *, using: str = "default", **params: Any
) -> list[dict[str, Any]]:
    """Mesma consulta em blocos de até CHUNK_SIZE itens na lista (limite de parâmetros)."""
    items = list(dict.fromkeys(values))
    rows: list[dict[str, Any]] = []
    for start in range(0, len(items), CHUNK_SIZE):
        rows.extend(run(name, using=using, **{list_param: items[start : start + CHUNK_SIZE]}, **params))
    return rows


# --- verificação dos contratos ------------------------------------------------------
def sample_params(name: str) -> dict[str, Any]:
    """Parâmetros neutros para executar a consulta só para conferir as colunas."""
    now = timezone.now()
    samples = {"str": "", "int": 1, "datetime": now, "datetime?": None, "list[str]": [], "list[int]": []}
    return {key: samples[kind] for key, kind in contract(name).get("params", {}).items()}


def verify_all(using: str = "default") -> list[str]:
    """Executa todas as consultas do contrato e devolve a lista de problemas (vazia = ok)."""
    problems: list[str] = []
    files = {path.stem for path in QUERY_DIR.glob("*.sql")}
    for name in sorted(files - set(contracts())):
        problems.append(f"{name}.sql não tem contrato em contracts.json")
    for name in sorted(contracts()):
        try:
            run(name, using=using, **sample_params(name))
        except Exception as exc:
            problems.append(f"{name}: {exc}")
    return problems
