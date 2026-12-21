"""Catálogo da planta (JSON): origens, tipos de motor e regras de previsão.

No projeto original essas listas estavam espalhadas em três lugares (dropdowns
das views, scripts e queries). Aqui existe uma fonte única, `data/catalog.json`,
validada na carga.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from . import constants as C

PREDICTION_MODES = {"STATIONS", "TIMER", "FIXED", "NONE"}
_NON_ALNUM = re.compile(r"[^A-Z0-9]+")


@dataclass(frozen=True)
class OriginRule:
    code: str
    label: str
    mode: str
    line: str | None = None
    stations: int | None = None
    seconds: int | None = None
    extra_seconds: int = 0
    max_time_left_seconds: int = 3600
    entry_mode: str = C.ENTRY_LOCAL_NOK

    @property
    def has_line_exit(self) -> bool:
        return self.mode != "NONE"


@dataclass(frozen=True)
class Catalog:
    raw: dict[str, Any]
    origins: dict[str, OriginRule]
    aliases: dict[str, str]
    engine_types: tuple[str, ...]
    repair_locations: tuple[str, ...]
    work_start: time
    work_end: time

    @property
    def release(self) -> dict[str, Any]:
        return self.raw["release"]

    @property
    def line_exit(self) -> dict[str, Any]:
        return self.raw["lineExit"]

    @property
    def auto_arrival(self) -> dict[str, Any]:
        return self.raw.get("autoArrival", {})

    @property
    def plant(self) -> dict[str, Any]:
        return self.raw.get("plant", {})

    def as_public_dict(self) -> dict[str, Any]:
        """Versão enviada à tela (/api/v1/catalog)."""
        return {
            "plant": self.plant,
            "engineTypes": list(self.engine_types),
            "repairLocations": list(self.repair_locations),
            "origins": [
                {"code": rule.code, "label": rule.label, "predictionMode": rule.mode} for rule in self.origins.values()
            ],
            "release": {
                "title": self.release["title"],
                "targetPosition": self.release["targetPosition"],
            },
            "workWindow": {"start": self.work_start.strftime("%H:%M"), "end": self.work_end.strftime("%H:%M")},
        }


def _fail(message: str) -> None:
    raise ImproperlyConfigured(f"Catálogo inválido ({settings.ERC_CATALOG_PATH}): {message}")


def _parse_time(value: Any, field: str) -> time:
    try:
        hours, minutes = str(value).split(":")
        return time(int(hours), int(minutes))
    except (ValueError, TypeError):
        _fail(f"{field} deve estar no formato HH:MM (recebido {value!r}).")
        raise  # pragma: no cover - _fail sempre lança


def _positive_int(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        _fail(f"{field} deve ser um inteiro positivo (recebido {value!r}).")
    return value


def strip_accents(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def origin_key(value: Any) -> str:
    """'Teste a quente' -> 'TESTE_A_QUENTE' (sem acento, maiúsculo, '_' como separador)."""
    text = strip_accents("" if value is None else str(value)).upper()
    return _NON_ALNUM.sub("_", text).strip("_")


def build_catalog(raw: dict[str, Any]) -> Catalog:
    for key in ("origins", "engineTypes", "workWindow", "release", "lineExit", "lines"):
        if key not in raw:
            _fail(f"chave obrigatória ausente: {key!r}.")

    lines = raw["lines"]
    origins: dict[str, OriginRule] = {}
    for item in raw["origins"]:
        code = origin_key(item.get("code"))
        if not code or code != item.get("code"):
            _fail(f"código de origem deve ser MAIÚSCULO_SEM_ACENTO: {item.get('code')!r}.")
        if code in origins:
            _fail(f"origem repetida: {code}.")
        prediction = item.get("prediction") or {}
        mode = prediction.get("mode")
        if mode not in PREDICTION_MODES:
            _fail(f"origem {code}: modo de previsão {mode!r} desconhecido.")
        line = prediction.get("line")
        if mode in {"STATIONS", "TIMER"} and line not in lines:
            _fail(f"origem {code}: linha {line!r} não existe em 'lines'.")
        entry_mode = item.get("entryMode", C.ENTRY_LOCAL_NOK)
        if entry_mode not in (C.ENTRY_LOCAL_NOK, C.ENTRY_AFTER_SALES):
            _fail(f"origem {code}: entryMode {entry_mode!r} inválido.")
        origins[code] = OriginRule(
            code=code,
            label=str(item.get("label") or code),
            mode=mode,
            line=line,
            stations=_positive_int(prediction["stations"], f"{code}.stations") if mode == "STATIONS" else None,
            seconds=_positive_int(prediction["seconds"], f"{code}.seconds") if mode == "FIXED" else None,
            extra_seconds=int(prediction.get("extraSeconds", 0)),
            max_time_left_seconds=int(prediction.get("maxTimeLeftSeconds", 3600)),
            entry_mode=entry_mode,
        )

    aliases = {origin_key(alias): origin_key(target) for alias, target in raw.get("originAliases", {}).items()}
    for alias, target in aliases.items():
        if target not in origins:
            _fail(f"apelido {alias} aponta para origem inexistente {target}.")

    release = raw["release"]
    _positive_int(release.get("targetPosition"), "release.targetPosition")
    _positive_int(release.get("taktSeconds"), "release.taktSeconds")
    _positive_int(release.get("snapshotMaxAgeSeconds"), "release.snapshotMaxAgeSeconds")

    work_start = _parse_time(raw["workWindow"].get("start"), "workWindow.start")
    work_end = _parse_time(raw["workWindow"].get("end"), "workWindow.end")
    if work_end <= work_start:
        _fail("workWindow.end deve ser depois de workWindow.start.")

    engine_types = tuple(normalize_engine_type(value) for value in raw["engineTypes"])
    return Catalog(
        raw=raw,
        origins=origins,
        aliases=aliases,
        engine_types=engine_types,
        repair_locations=tuple(str(value).strip().upper() for value in raw.get("repairLocations", [])),
        work_start=work_start,
        work_end=work_end,
    )


@lru_cache(maxsize=1)
def get_catalog() -> Catalog:
    path = Path(settings.ERC_CATALOG_PATH)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ImproperlyConfigured(f"Não foi possível ler o catálogo {path}: {error}") from error
    return build_catalog(raw)


def normalize_origin(value: Any) -> str:
    """Origem digitada/recebida -> código do catálogo (ou o texto normalizado, se desconhecida)."""
    key = origin_key(value)
    catalog = get_catalog()
    return catalog.aliases.get(key, key)


def origin_rule(code: str) -> OriginRule | None:
    return get_catalog().origins.get(code)


def origin_label(code: str | None) -> str:
    if not code:
        return "Não informado"
    rule = origin_rule(code)
    return rule.label if rule else code.replace("_", " ")


def entry_mode_for(origin_code: str) -> str:
    rule = origin_rule(origin_code)
    return rule.entry_mode if rule else C.ENTRY_LOCAL_NOK


def normalize_engine_type(value: Any) -> str:
    return " ".join(("" if value is None else str(value)).upper().split())
