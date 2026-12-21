"""Resultado padronizado de todo comando de escrita.

Os comandos nunca lançam exceção para a tela: devolvem sempre um
CommandResult, que vira JSON na API (camelCase) com um status HTTP coerente.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from http import HTTPStatus
from typing import Any

from .. import constants as C

_HTTP_STATUS = {
    C.RESULT_OK: HTTPStatus.OK,
    C.RESULT_DUPLICATE: HTTPStatus.OK,
    C.RESULT_VALIDATION: HTTPStatus.BAD_REQUEST,
    C.RESULT_CASE_NOT_FOUND: HTTPStatus.NOT_FOUND,
    C.RESULT_OPEN_CASE_EXISTS: HTTPStatus.CONFLICT,
    C.RESULT_CASE_CLOSED: HTTPStatus.CONFLICT,
    C.RESULT_CONFLICT: HTTPStatus.CONFLICT,
    C.RESULT_INVALID_TRANSITION: HTTPStatus.CONFLICT,
    C.RESULT_NOT_ALLOWED: HTTPStatus.CONFLICT,
    C.RESULT_OCCURRENCE_NOT_ALLOWED: HTTPStatus.CONFLICT,
    C.RESULT_DATABASE_ERROR: HTTPStatus.SERVICE_UNAVAILABLE,
}


def _camel(name: str) -> str:
    head, *tail = name.split("_")
    return head + "".join(part.capitalize() for part in tail)


@dataclass
class CommandResult:
    success: bool
    result_code: str
    message: str = ""
    case_id: int | None = None
    current_status: str | None = None
    row_version: str | None = None
    visit_number: int | None = None
    action: str | None = None
    created_now: bool | None = None
    direct_run_applied: bool | None = None
    ndr_kept: bool | None = None

    @property
    def recorded(self) -> bool:
        """Gravado agora ou já gravado pela mesma chave (duplo clique / resposta perdida)."""
        return self.success or self.result_code == C.RESULT_DUPLICATE

    @property
    def http_status(self) -> int:
        return int(_HTTP_STATUS.get(self.result_code, HTTPStatus.BAD_REQUEST))

    def to_dict(self) -> dict[str, Any]:
        return {_camel(key): value for key, value in asdict(self).items() if value is not None or key in _ALWAYS}


_ALWAYS = {"success", "result_code", "message", "case_id", "current_status", "row_version"}


def validation_error(message: str, case_id: int | None = None) -> CommandResult:
    return CommandResult(False, C.RESULT_VALIDATION, message, case_id=case_id)


def database_error(case_id: int | None = None) -> CommandResult:
    return CommandResult(False, C.RESULT_DATABASE_ERROR, C.GENERIC_ERROR_MESSAGE, case_id=case_id)
