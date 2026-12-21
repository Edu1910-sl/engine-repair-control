"""Comandos de negócio (lado de escrita).

Equivalem às stored procedures de escrita + scripts de comando do projeto
Ignition original. Cada comando:

  1. valida a entrada (checks) - VALIDATION_ERROR sem tocar no banco;
  2. abre UMA transação;
  3. trata a idempotência: a mesma chave nunca grava duas vezes (duplo clique,
     resposta perdida, reenvio da integração) e devolve DUPLICATE_COMMAND;
  4. trava a visita (SELECT ... FOR UPDATE) e confere o row_version
     (concorrência otimista: CONCURRENCY_CONFLICT se outra ação mudou o caso);
  5. aplica a máquina de estados e grava o evento de auditoria;
  6. devolve um CommandResult - nunca lança exceção para a tela.

A UI chama um comando por ação de negócio (start_repair, complete_repair,
return_to_nok, confirm_ok, direct_ok, add_occurrence, add_comment) e não
precisa conhecer status alvo nem reason code.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import F, Max
from django.utils import timezone

from .. import catalog
from .. import constants as C
from ..models import RepairCase, RepairEvent, RepairOccurrence
from . import checks, predictions, telemetry
from .results import CommandResult, database_error, validation_error

logger = logging.getLogger("repair.commands")

TRANSITION_MESSAGES = {
    C.EVENT_REPAIR_STARTED: "Reparo iniciado: motor EM REPARO.",
    C.EVENT_REPAIR_COMPLETED: "Reparo concluído: motor AGUARDANDO TESTE.",
    C.EVENT_TEST_FAILED: "Teste reprovado: motor voltou para NOK (retrabalho +1).",
    C.EVENT_TEST_APPROVED: "Teste aprovado: motor liberado como OK.",
    C.EVENT_DIRECT_OK: "OK Direto registrado: visita encerrada.",
}


class _Abort(Exception):
    """Interrompe a transação (rollback) devolvendo um resultado de negócio."""

    def __init__(self, result: CommandResult) -> None:
        super().__init__(result.result_code)
        self.result = result


def _atomic(body: Callable[[], CommandResult], case_id: int | None = None) -> CommandResult:
    """Executa `body` numa transação. Equivale ao TRY/CATCH das procedures.

    IntegrityError (duas sessões gravando ao mesmo tempo a mesma chave ou a
    mesma visita aberta) repete uma vez: a segunda leitura já enxerga o que a
    outra sessão gravou e devolve DUPLICATE_COMMAND / OPEN_CASE_EXISTS.
    """
    for attempt in (1, 2):
        try:
            with transaction.atomic():
                return body()
        except _Abort as abort:
            return abort.result
        except IntegrityError:
            if attempt == 2:
                logger.warning("Conflito de integridade repetido (case_id=%s)", case_id)
                return database_error(case_id)
        except DatabaseError:
            logger.exception("Falha de banco (case_id=%s)", case_id)
            return database_error(case_id)
    return database_error(case_id)  # pragma: no cover


def derive_key(base: uuid.UUID, step: str) -> uuid.UUID:
    """Chave fixa por passo de um comando composto (abrir/retornar/ocorrência)."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"{base}/{step}")


# --- helpers que assumem transação aberta ----------------------------------
def _case_result(case: RepairCase, code: str, message: str, success: bool = False) -> CommandResult:
    return CommandResult(
        success,
        code,
        message,
        case_id=case.pk,
        current_status=case.current_status,
        row_version=case.row_version_token,
        visit_number=case.visit_number,
    )


def _duplicate(case: RepairCase, message: str = "Este comando já foi processado.") -> CommandResult:
    return _case_result(case, C.RESULT_DUPLICATE, message, success=True)


def _check_key(key: uuid.UUID, case_id: int) -> CommandResult | None:
    """Todo comando grava um evento com a sua chave: achar o evento = comando já feito."""
    found = RepairEvent.objects.select_related("case").filter(idempotency_key=key).first()
    if found is None:
        return None
    if found.case_id != case_id:
        return validation_error("Esta chave de comando já foi usada em outra visita.", case_id)
    return _duplicate(found.case)


def _lock_case(case_id: int) -> RepairCase:
    case = RepairCase.objects.select_for_update().filter(pk=case_id).first()
    if case is None:
        raise _Abort(CommandResult(False, C.RESULT_CASE_NOT_FOUND, "Caso não encontrado.", case_id=case_id))
    return case


def _check_open(case: RepairCase, expected_version: int | None = None) -> None:
    if case.closed_at is not None:
        raise _Abort(_case_result(case, C.RESULT_CASE_CLOSED, "Este caso já está encerrado."))
    if expected_version is not None and case.row_version != expected_version:
        raise _Abort(
            _case_result(case, C.RESULT_CONFLICT, "O caso foi alterado por outra ação. Recarregue e tente novamente.")
        )


def _next_sequence(case: RepairCase) -> int:
    current = RepairEvent.objects.filter(case=case).aggregate(value=Max("sequence_number"))["value"]
    return (current or 0) + 1


def _save_case(case: RepairCase, actor: str, now: datetime, **changes: Any) -> None:
    """UPDATE condicional ao row_version lido: garante a concorrência até no SQLite."""
    changes.update(updated_by=actor, updated_at=now, row_version=F("row_version") + 1)
    updated = RepairCase.objects.filter(pk=case.pk, row_version=case.row_version).update(**changes)
    if updated != 1:
        raise _Abort(
            _case_result(case, C.RESULT_CONFLICT, "O caso foi alterado por outra ação. Recarregue e tente novamente.")
        )
    case.refresh_from_db()


def _record_event(
    case: RepairCase,
    event_type: str,
    from_status: str | None,
    to_status: str | None,
    actor: str,
    now: datetime,
    key: uuid.UUID,
    source_system: str,
    source_record_id: str | None,
    **fields: Any,
) -> RepairEvent:
    return RepairEvent.objects.create(
        case=case,
        sequence_number=_next_sequence(case),
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        occurred_at=now,
        actor_username=actor,
        source_system=source_system,
        source_record_id=source_record_id,
        idempotency_key=key,
        created_at=now,
        **fields,
    )


def engine_has_ndr(engine_serial: str) -> RepairEvent | None:
    """Última conclusão de reparo com Direct Run = Não, em qualquer visita do motor."""
    return (
        RepairEvent.objects.select_related("case")
        .filter(case__engine_serial=engine_serial, event_type=C.EVENT_REPAIR_COMPLETED, direct_run=False)
        .order_by("-occurred_at", "-id")
        .first()
    )


def _open_case_locked(
    *,
    serial: str,
    engine_type: str | None,
    origin: str,
    occurrence: str,
    actor: str,
    source_system: str,
    source_record_id: str | None,
    key: uuid.UUID,
    now: datetime,
    detected_at: datetime | None = None,
    external: dict[str, str] | None = None,
) -> CommandResult:
    existing = RepairEvent.objects.select_related("case").filter(idempotency_key=key).first()
    if existing is not None:
        return _duplicate(existing.case, "Comando já processado anteriormente.")
    if RepairCase.objects.filter(engine_serial=serial, closed_at__isnull=True).exists():
        return CommandResult(False, C.RESULT_OPEN_CASE_EXISTS, "Este motor já possui uma visita aberta.")

    last_visit = RepairCase.objects.filter(engine_serial=serial).aggregate(value=Max("visit_number"))["value"]
    status = C.REPAIRED if external else C.NOK
    due_at, time_left = (None, None)
    if not external:
        due_at, time_left = predictions.start_line_timer(origin, telemetry.latest_snapshot(), now, detected_at)
    case = RepairCase.objects.create(
        engine_serial=serial,
        visit_number=(last_visit or 0) + 1,
        entry_mode=C.ENTRY_EXTERNAL_REPAIRED if external else catalog.entry_mode_for(origin),
        current_status=status,
        current_status_at=now,
        engine_type=engine_type or None,
        origin=origin,
        opened_at=now,
        first_repaired_at=now if external else None,
        last_repaired_at=now if external else None,
        line_exit_due_at=due_at,
        line_time_left_seconds=time_left,
        created_by=actor,
        created_at=now,
        updated_by=actor,
        updated_at=now,
    )
    if external:
        _record_event(
            case,
            C.EVENT_EXTERNAL_REPAIR,
            None,
            C.REPAIRED,
            actor,
            now,
            key,
            source_system,
            source_record_id,
            origin=origin,
            reason_code=C.REASON_EXTERNAL_ENTRY,
            comment=occurrence,
            repair_description=external["repair_description"],
            repair_location=external["repair_location"],
        )
    else:
        _record_event(
            case,
            C.EVENT_CASE_OPENED,
            None,
            C.NOK,
            actor,
            now,
            key,
            source_system,
            source_record_id,
            origin=origin,
            reason_code=C.REASON_NEW_VISIT,
            comment=occurrence,
        )
    RepairOccurrence.objects.create(
        case=case,
        origin=origin,
        description=occurrence,
        source_system=source_system,
        source_record_id=source_record_id,
        created_by=actor,
        created_at=now,
        idempotency_key=key,
    )
    message = "Reparo externo registrado." if external else "Visita aberta."
    result = _case_result(case, C.RESULT_OK, message, success=True)
    result.action = C.ACTION_OPENED
    result.created_now = True
    return result


def _apply_transition(
    case: RepairCase,
    target: str,
    actor: str,
    now: datetime,
    key: uuid.UUID,
    *,
    source_system: str,
    source_record_id: str | None,
    reason_code: str | None = None,
    comment: str | None = None,
    repair_description: str | None = None,
    direct_run: bool | None = None,
) -> CommandResult:
    from_status = case.current_status
    event_type = C.TRANSITIONS.get((from_status, target))
    if event_type == C.EVENT_DIRECT_OK and reason_code != C.REASON_DIRECT_OK:
        event_type = None
    if event_type is None:
        raise _Abort(
            _case_result(
                case,
                C.RESULT_INVALID_TRANSITION,
                f"Transição inválida: {C.STATUS_DISPLAY[from_status]} → {C.STATUS_DISPLAY.get(target, target)}.",
            )
        )
    if event_type == C.EVENT_DIRECT_OK:
        if case.rework_count < 1:
            raise _Abort(
                _case_result(
                    case,
                    C.RESULT_NOT_ALLOWED,
                    "OK Direto só é permitido após pelo menos um retrabalho (NOK → REPARADO → NOK).",
                )
            )
        if checks.is_blank(comment):
            raise _Abort(_case_result(case, C.RESULT_VALIDATION, "Justificativa obrigatória para OK Direto."))
    if event_type == C.EVENT_REPAIR_COMPLETED and checks.is_blank(repair_description):
        raise _Abort(_case_result(case, C.RESULT_VALIDATION, "Descreva o reparo realizado."))

    changes: dict[str, Any] = {"current_status": target, "current_status_at": now}
    ndr_kept = False
    applied = None
    if target == C.REPAIRED:
        # NDR permanente: um "Não" explícito em qualquer visita do motor vale para sempre.
        if engine_has_ndr(case.engine_serial) is not None:
            ndr_kept = direct_run is True
            direct_run = False
        applied = case.direct_run if direct_run is None else direct_run
        changes.update(first_repaired_at=case.first_repaired_at or now, last_repaired_at=now, direct_run=applied)
    elif target == C.NOK:
        changes.update(rework_count=F("rework_count") + 1, ok_at=None, closed_at=None)
    elif target == C.OK:
        changes.update(ok_at=now, closed_at=now)

    _save_case(case, actor, now, **changes)
    _record_event(
        case,
        event_type,
        from_status,
        target,
        actor,
        now,
        key,
        source_system,
        source_record_id,
        origin=case.origin,
        reason_code=reason_code,
        comment=comment,
        repair_description=repair_description,
        direct_run=direct_run if event_type == C.EVENT_REPAIR_COMPLETED else None,
    )
    result = _case_result(case, C.RESULT_OK, TRANSITION_MESSAGES.get(event_type, "Transição registrada."), success=True)
    if event_type == C.EVENT_REPAIR_COMPLETED:
        result.direct_run_applied = applied
        result.ndr_kept = ndr_kept
    return result


def _add_occurrence_locked(
    case: RepairCase,
    description: str,
    origin: str,
    actor: str,
    now: datetime,
    key: uuid.UUID,
    *,
    source_system: str,
    source_record_id: str | None,
) -> CommandResult:
    if case.current_status not in (C.NOK, C.IN_REPAIR):
        raise _Abort(
            _case_result(
                case,
                C.RESULT_OCCURRENCE_NOT_ALLOWED,
                "Ocorrência só pode ser adicionada com o motor em NOK ou EM REPARO.",
            )
        )
    RepairOccurrence.objects.create(
        case=case,
        origin=origin,
        description=description,
        source_system=source_system,
        source_record_id=source_record_id,
        created_by=actor,
        created_at=now,
        idempotency_key=key,
    )
    _record_event(
        case,
        C.EVENT_OCCURRENCE_ADDED,
        case.current_status,
        case.current_status,
        actor,
        now,
        key,
        source_system,
        source_record_id,
        origin=origin,
        reason_code=C.REASON_NEW_OCCURRENCE,
        comment=description,
    )
    return _case_result(case, C.RESULT_OK, "Ocorrência adicionada.", success=True)


# --- comandos públicos -------------------------------------------------------
def open_case(
    *,
    engine_serial: Any,
    engine_type: Any,
    origin: Any,
    occurrence: Any,
    actor_username: str,
    source_system: str = C.SOURCE_WEB_PANEL,
    source_record_id: str | None = None,
    idempotency_key: Any = None,
    detected_at: datetime | None = None,
    now: datetime | None = None,
) -> CommandResult:
    """Abre uma visita NOK. Recusa se o motor já tem visita aberta (use register_deviation)."""
    serial = checks.normalize_serial(engine_serial)
    origin_code = catalog.normalize_origin(origin)
    error = checks.first_error(
        checks.validate_serial(serial),
        checks.validate_actor(actor_username),
        checks.validate_origin(origin_code),
        checks.validate_engine_type(engine_type),
        checks.validate_occurrence(occurrence),
    )
    key_error, key = checks.parse_idempotency_key(idempotency_key)
    if error or key_error:
        return validation_error(error or key_error)
    now = now or timezone.now()
    return _atomic(
        lambda: _open_case_locked(
            serial=serial,
            engine_type=catalog.normalize_engine_type(engine_type) or None,
            origin=origin_code,
            occurrence=checks.clean(occurrence),
            actor=actor_username.strip(),
            source_system=source_system,
            source_record_id=source_record_id,
            key=key,
            now=now,
            detected_at=detected_at,
        )
    )


def open_external_case(
    *,
    engine_serial: Any,
    engine_type: Any,
    origin: Any,
    occurrence: Any,
    repair_description: Any,
    repair_location: Any,
    actor_username: str,
    source_system: str = C.SOURCE_WEB_PANEL,
    source_record_id: str | None = None,
    idempotency_key: Any = None,
    now: datetime | None = None,
) -> CommandResult:
    """Motor reparado fora da mecânica: a visita já nasce AGUARDANDO TESTE."""
    serial = checks.normalize_serial(engine_serial)
    origin_code = catalog.normalize_origin(origin)
    error = checks.first_error(
        checks.validate_serial(serial),
        checks.validate_actor(actor_username),
        checks.validate_origin(origin_code),
        checks.validate_engine_type(engine_type),
        checks.validate_occurrence(occurrence),
        checks.validate_repair_description(repair_description),
        checks.validate_repair_location(repair_location),
    )
    key_error, key = checks.parse_idempotency_key(idempotency_key)
    if error or key_error:
        return validation_error(error or key_error)
    now = now or timezone.now()
    return _atomic(
        lambda: _open_case_locked(
            serial=serial,
            engine_type=catalog.normalize_engine_type(engine_type) or None,
            origin=origin_code,
            occurrence=checks.clean(occurrence),
            actor=actor_username.strip(),
            source_system=source_system,
            source_record_id=source_record_id,
            key=key,
            now=now,
            external={
                "repair_description": checks.clean(repair_description),
                "repair_location": checks.clean(repair_location).upper(),
            },
        )
    )


def transition_case(
    case_id: Any,
    target_status: Any,
    expected_row_version: Any,
    actor_username: str,
    *,
    reason_code: str | None = None,
    comment: Any = None,
    repair_description: Any = None,
    direct_run: bool | None = None,
    source_system: str = C.SOURCE_WEB_PANEL,
    source_record_id: str | None = None,
    idempotency_key: Any = None,
    now: datetime | None = None,
) -> CommandResult:
    """Transição de status de uma visita existente.

    Aceitas: NOK -> EM REPARO -> AGUARDANDO TESTE -> OK; AGUARDANDO TESTE -> NOK
    (retrabalho + 1); NOK -> OK só com REASON_DIRECT_OK, retrabalho >= 1 e
    justificativa (ver direct_ok). direct_run só vale na conclusão do reparo.
    """
    case_error = checks.validate_case_id(case_id)
    if case_error:
        return validation_error(case_error)
    case_id = int(case_id)
    target = str(target_status or "").strip().upper()
    version_error, version = checks.parse_row_version(expected_row_version)
    error = checks.first_error(
        checks.validate_target_status(target),
        checks.validate_repair_description(repair_description) if target == C.REPAIRED else None,
        checks.validate_direct_run(direct_run, target),
        checks.validate_optional_comment(comment),
        checks.validate_actor(actor_username),
        version_error,
    )
    key_error, key = checks.parse_idempotency_key(idempotency_key)
    if error or key_error:
        return validation_error(error or key_error, case_id)
    now = now or timezone.now()

    def body() -> CommandResult:
        # Trava a visita ANTES de conferir a chave: um duplo clique simultâneo espera o
        # primeiro terminar e então enxerga o evento dele (DUPLICATE_COMMAND, não conflito).
        case = _lock_case(case_id)
        duplicate = _check_key(key, case_id)
        if duplicate is not None:
            return duplicate
        _check_open(case, version)
        return _apply_transition(
            case,
            target,
            actor_username.strip(),
            now,
            key,
            source_system=source_system,
            source_record_id=source_record_id,
            reason_code=reason_code,
            comment=checks.clean(comment),
            repair_description=checks.clean(repair_description),
            direct_run=direct_run,
        )

    return _atomic(body, case_id)


def start_repair(case_id: Any, expected_row_version: Any, actor_username: str, **kwargs: Any) -> CommandResult:
    """NOK -> EM REPARO: o mecânico assumiu o motor (ou o motor chegou à mecânica)."""
    return transition_case(
        case_id, C.IN_REPAIR, expected_row_version, actor_username, reason_code=C.REASON_REPAIR_STARTED, **kwargs
    )


def complete_repair(
    case_id: Any,
    expected_row_version: Any,
    repair_description: Any,
    direct_run: Any,
    actor_username: str,
    **kwargs: Any,
) -> CommandResult:
    """EM REPARO -> AGUARDANDO TESTE, com a descrição do reparo e o Direct Run (obrigatório)."""
    error = checks.validate_direct_run_choice(direct_run)
    if error:
        return validation_error(error, case_id if isinstance(case_id, int) else None)
    return transition_case(
        case_id,
        C.REPAIRED,
        expected_row_version,
        actor_username,
        repair_description=repair_description,
        direct_run=direct_run,
        **kwargs,
    )


def return_to_nok(
    case_id: Any, expected_row_version: Any, reason: Any, actor_username: str, **kwargs: Any
) -> CommandResult:
    """AGUARDANDO TESTE -> NOK: teste reprovado; o motivo é obrigatório (retrabalho + 1)."""
    error = checks.validate_return_reason(reason)
    if error:
        return validation_error(error, case_id if isinstance(case_id, int) else None)
    return transition_case(case_id, C.NOK, expected_row_version, actor_username, comment=reason, **kwargs)


def confirm_ok(
    case_id: Any, expected_row_version: Any, actor_username: str, comment: Any = None, **kwargs: Any
) -> CommandResult:
    """AGUARDANDO TESTE -> OK: teste aprovado, encerra a visita; comentário opcional."""
    return transition_case(case_id, C.OK, expected_row_version, actor_username, comment=comment, **kwargs)


def direct_ok(
    case_id: Any, expected_row_version: Any, justification: Any, actor_username: str, **kwargs: Any
) -> CommandResult:
    """OK Direto: exceção auditada NOK -> OK, só depois de retrabalho e com justificativa."""
    error = checks.validate_direct_ok_justification(justification)
    if error:
        return validation_error(error, case_id if isinstance(case_id, int) else None)
    return transition_case(
        case_id,
        C.OK,
        expected_row_version,
        actor_username,
        reason_code=C.REASON_DIRECT_OK,
        comment=justification,
        **kwargs,
    )


def add_occurrence(
    case_id: Any,
    description: Any,
    expected_row_version: Any,
    actor_username: str,
    *,
    origin: Any = None,
    source_system: str = C.SOURCE_WEB_PANEL,
    source_record_id: str | None = None,
    idempotency_key: Any = None,
    now: datetime | None = None,
) -> CommandResult:
    """Novo desvio na mesma visita (NOK ou EM REPARO), com a origem informada."""
    case_error = checks.validate_case_id(case_id)
    if case_error:
        return validation_error(case_error)
    case_id = int(case_id)
    origin_code = catalog.normalize_origin(origin) if not checks.is_blank(origin) else None
    version_error, version = checks.parse_row_version(expected_row_version)
    error = checks.first_error(
        checks.validate_occurrence(description),
        checks.validate_origin(origin_code) if origin_code is not None else None,
        checks.validate_actor(actor_username),
        version_error,
    )
    key_error, key = checks.parse_idempotency_key(idempotency_key)
    if error or key_error:
        return validation_error(error or key_error, case_id)
    now = now or timezone.now()

    def body() -> CommandResult:
        case = _lock_case(case_id)
        duplicate = _check_key(key, case_id)
        if duplicate is not None:
            return duplicate
        _check_open(case, version)
        return _add_occurrence_locked(
            case,
            checks.clean(description),
            origin_code or case.origin,
            actor_username.strip(),
            now,
            key,
            source_system=source_system,
            source_record_id=source_record_id,
        )

    return _atomic(body, case_id)


def add_comment(
    case_id: Any,
    comment_text: Any,
    actor_username: str,
    *,
    source_system: str = C.SOURCE_WEB_PANEL,
    source_record_id: str | None = None,
    idempotency_key: Any = None,
    now: datetime | None = None,
) -> CommandResult:
    """Comentário livre na linha do tempo de uma visita aberta (não muda o status)."""
    case_error = checks.validate_case_id(case_id)
    if case_error:
        return validation_error(case_error)
    case_id = int(case_id)
    error = checks.first_error(checks.validate_comment(comment_text), checks.validate_actor(actor_username))
    key_error, key = checks.parse_idempotency_key(idempotency_key)
    if error or key_error:
        return validation_error(error or key_error, case_id)
    now = now or timezone.now()

    def body() -> CommandResult:
        case = _lock_case(case_id)
        duplicate = _check_key(key, case_id)
        if duplicate is not None:
            return duplicate
        _check_open(case)
        _record_event(
            case,
            C.EVENT_COMMENT_ADDED,
            case.current_status,
            case.current_status,
            actor_username.strip(),
            now,
            key,
            source_system,
            source_record_id,
            origin=case.origin,
            comment=checks.clean(comment_text),
        )
        return _case_result(case, C.RESULT_OK, "Comentário registrado.", success=True)

    return _atomic(body, case_id)


def register_deviation(
    *,
    engine_serial: Any,
    engine_type: Any,
    origin: Any,
    description: Any,
    actor_username: str,
    source_system: str = C.SOURCE_WEB_PANEL,
    source_record_id: str | None = None,
    idempotency_key: Any = None,
    detected_at: datetime | None = None,
    now: datetime | None = None,
) -> CommandResult:
    """Desvio de qualquer origem aplicado à visita do motor (uma visita aberta por motor).

      sem visita aberta   -> abre visita NOK
      visita NOK          -> nova ocorrência (status não muda)
      visita EM REPARO    -> nova ocorrência com a origem (status não muda)
      visita REPARADA     -> retorna para NOK (retrabalho + 1) e recebe a ocorrência

    Tudo numa única transação: não existe mais o estado "retornou mas não gravou
    o desvio" que o projeto original precisava tratar (desvio parcial).
    """
    serial = checks.normalize_serial(engine_serial)
    origin_code = catalog.normalize_origin(origin)
    error = checks.first_error(
        checks.validate_serial(serial),
        checks.validate_actor(actor_username),
        checks.validate_origin(origin_code),
        checks.validate_engine_type(engine_type),
        checks.validate_occurrence(description),
    )
    key_error, base = checks.parse_idempotency_key(idempotency_key)
    if error or key_error:
        return validation_error(error or key_error)
    return_key = derive_key(base, "return")
    occurrence_key = derive_key(base, "occurrence")
    actor = actor_username.strip()
    text = checks.clean(description)
    now = now or timezone.now()

    def body() -> CommandResult:
        found = {
            event.idempotency_key: event
            for event in RepairEvent.objects.select_related("case").filter(
                idempotency_key__in=[base, return_key, occurrence_key]
            )
        }
        if base in found or occurrence_key in found:
            event = found.get(base) or found[occurrence_key]
            result = _duplicate(event.case, "Desvio já registrado.")
            result.action = (
                C.ACTION_OPENED
                if base in found
                else C.ACTION_RETURNED_TO_NOK
                if return_key in found
                else C.ACTION_OCCURRENCE_ADDED
            )
            result.created_now = False
            return result

        case = RepairCase.objects.select_for_update().filter(engine_serial=serial, closed_at__isnull=True).first()
        if case is None:
            return _open_case_locked(
                serial=serial,
                engine_type=catalog.normalize_engine_type(engine_type) or None,
                origin=origin_code,
                occurrence=text,
                actor=actor,
                source_system=source_system,
                source_record_id=source_record_id,
                key=base,
                now=now,
                detected_at=detected_at,
            )

        returned = False
        if case.current_status == C.REPAIRED:
            _apply_transition(
                case,
                C.NOK,
                actor,
                now,
                return_key,
                source_system=source_system,
                source_record_id=source_record_id,
                reason_code=C.REASON_NEW_DEVIATION_RETURN,
                comment=f"Novo desvio ({catalog.origin_label(origin_code)}): {text}"[: C.TEXT_MAX_LENGTH],
            )
            returned = True
        result = _add_occurrence_locked(
            case,
            text,
            origin_code,
            actor,
            now,
            occurrence_key,
            source_system=source_system,
            source_record_id=source_record_id,
        )
        result.action = C.ACTION_RETURNED_TO_NOK if returned else C.ACTION_OCCURRENCE_ADDED
        result.created_now = False
        result.message = (
            "Motor retornou para NOK (retrabalho +1) e o desvio entrou na visita aberta."
            if returned
            else "Desvio adicionado à visita aberta."
        )
        return result

    return _atomic(body)
