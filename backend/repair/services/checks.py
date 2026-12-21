"""Validações de entrada dos comandos.

Cada `validate_*` devolve a mensagem de erro (str) quando o valor é inválido,
ou None quando está tudo certo. Os comandos chamam essas funções antes de abrir
qualquer transação - o banco continua sendo a última barreira (constraints).
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from .. import constants as C

_HEX16 = re.compile(r"^[0-9A-F]{16}$")


def is_blank(value: Any) -> bool:
    return value is None or not str(value).strip()


def clean(value: Any) -> str | None:
    """Texto digitado pelo operador: sem espaços nas pontas; vazio vira None."""
    if is_blank(value):
        return None
    return str(value).strip()


def normalize_serial(value: Any) -> str:
    return "" if value is None else str(value).strip().upper()


def validate_serial(serial: Any) -> str | None:
    if is_blank(serial):
        return "O número de série do motor é obrigatório."
    text = normalize_serial(serial)
    if not (C.SERIAL_MIN_LENGTH <= len(text) <= C.SERIAL_MAX_LENGTH):
        return f"O número de série deve ter entre {C.SERIAL_MIN_LENGTH} e {C.SERIAL_MAX_LENGTH} caracteres."
    if not (text.isascii() and text.isalnum()):
        return "O número de série deve conter apenas letras e números."
    return None


def validate_actor(actor_username: Any) -> str | None:
    if is_blank(actor_username):
        return "Usuário autenticado não identificado."
    if len(str(actor_username).strip()) > 100:
        return "Nome de usuário muito longo."
    return None


def validate_case_id(case_id: Any) -> str | None:
    if case_id is None or isinstance(case_id, bool):
        return "Caso não identificado."
    try:
        if int(case_id) <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return "Identificador do caso inválido."
    return None


def validate_target_status(target_status: Any) -> str | None:
    if is_blank(target_status):
        return "Status de destino é obrigatório."
    if str(target_status).strip().upper() not in C.STATUSES:
        return f"Status de destino inválido: {target_status!r}."
    return None


def parse_row_version(token: Any) -> tuple[str | None, int | None]:
    """Token público (16 hex) -> (erro, versão inteira)."""
    if is_blank(token):
        return "Token de concorrência (rowVersion) ausente.", None
    text = str(token).strip().upper()
    if text.startswith("0X"):
        text = text[2:]
    if not _HEX16.match(text):
        return "Token de concorrência (rowVersion) inválido.", None
    return None, int(text, 16)


def parse_idempotency_key(value: Any) -> tuple[str | None, uuid.UUID | None]:
    """Chave do comando: vazia gera uma nova; texto que não é UUID é recusado."""
    if is_blank(value):
        return None, uuid.uuid4()
    try:
        return None, uuid.UUID(str(value).strip())
    except (TypeError, ValueError):
        return "Identificador do comando inválido.", None


def _validate_text(value: Any, empty_message: str, max_length: int = C.TEXT_MAX_LENGTH) -> str | None:
    if is_blank(value):
        return empty_message
    if len(str(value).strip()) > max_length:
        return f"O texto deve ter até {max_length} caracteres."
    return None


def validate_occurrence(description: Any) -> str | None:
    return _validate_text(description, "Descreva a ocorrência.")


def validate_repair_description(description: Any) -> str | None:
    return _validate_text(description, "Descreva o reparo realizado.")


def validate_return_reason(reason: Any) -> str | None:
    return _validate_text(reason, "Descreva o motivo do retorno.")


def validate_comment(text: Any) -> str | None:
    return _validate_text(text, "Digite um comentário.")


def validate_optional_comment(text: Any) -> str | None:
    if is_blank(text):
        return None
    return _validate_text(text, "")


def validate_direct_ok_justification(justification: Any) -> str | None:
    if is_blank(justification):
        return "Justificativa obrigatória para OK Direto."
    if len(str(justification).strip()) < C.DIRECT_OK_MIN_JUSTIFICATION:
        return "Justificativa muito curta - descreva o motivo do OK Direto."
    return _validate_text(justification, "")


def validate_direct_run(direct_run: Any, target_status: Any) -> str | None:
    """Direct Run só é informado na conclusão do reparo (-> REPAIRED). None = não informado."""
    if direct_run is None:
        return None
    if not isinstance(direct_run, bool):
        return "Direct Run deve ser Sim ou Não."
    if is_blank(target_status) or str(target_status).strip().upper() != C.REPAIRED:
        return "Direct Run só pode ser informado na conclusão do reparo."
    return None


def validate_direct_run_choice(direct_run: Any) -> str | None:
    """Na conclusão pela tela o mecânico sempre escolhe Sim ou Não."""
    if direct_run is None:
        return "Informe o Direct Run (Sim ou Não)."
    return validate_direct_run(direct_run, C.REPAIRED)


def validate_origin(origin_code: Any) -> str | None:
    if is_blank(origin_code):
        return "Informe a origem do desvio."
    if len(str(origin_code)) > C.SHORT_TEXT_MAX_LENGTH:
        return f"A origem deve ter até {C.SHORT_TEXT_MAX_LENGTH} caracteres."
    return None


def validate_engine_type(engine_type: Any) -> str | None:
    if engine_type is not None and len(str(engine_type).strip()) > C.SHORT_TEXT_MAX_LENGTH:
        return f"O tipo do motor deve ter até {C.SHORT_TEXT_MAX_LENGTH} caracteres."
    return None


def validate_repair_location(location: Any) -> str | None:
    return _validate_text(location, "Informe o local do reparo.", C.SHORT_TEXT_MAX_LENGTH)


def first_error(*errors: str | None) -> str | None:
    return next((error for error in errors if error), None)
