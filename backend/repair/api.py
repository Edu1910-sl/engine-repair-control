"""API JSON v1 consumida pelo painel (JavaScript) e pelas integrações.

Leitura (GET): pública quando ERC_PUBLIC_READ=true; usuário e sistema de
origem dos eventos só aparecem para quem está logado.
Comandos (POST): sessão Django + CSRF + permissão `repair.operate_panel`
(OK direto exige também `repair.direct_ok`). O resultado é sempre o
CommandResult do comando, com o status HTTP correspondente.
Integração (/api/v1/integration/*): token Bearer (ERC_INTEGRATION_TOKEN),
sem sessão nem CSRF.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.conf import settings
from django.db import DatabaseError, transaction
from django.db.models import F
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from . import catalog
from . import constants as C
from .models import IntegrationMessage
from .services import commands, history, reads, telemetry
from .services.results import CommandResult

logger = logging.getLogger("repair.api")

PERM_OPERATE = "repair.operate_panel"
PERM_DIRECT_OK = "repair.direct_ok"
_SOURCE_SYSTEM = re.compile(r"^[A-Z0-9][A-Z0-9_.-]{1,59}$")
_PRINTABLE = re.compile(r"^[\x20-\x7E]{1,100}$")


# --- respostas -----------------------------------------------------------------
def json_response(data: dict[str, Any], status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})


def error_response(code: str, message: str, status: int) -> JsonResponse:
    return json_response({"success": False, "resultCode": code, "message": message}, status)


def can_read(request: HttpRequest) -> bool:
    return bool(settings.ERC_PUBLIC_READ or request.user.is_authenticated)


def user_info(request: HttpRequest) -> dict[str, Any]:
    user = request.user
    authenticated = bool(user.is_authenticated)
    return {
        "authenticated": authenticated,
        "username": user.get_username() if authenticated else "",
        "displayName": (user.get_full_name() or user.get_username()) if authenticated else "",
        "canOperate": authenticated and user.has_perm(PERM_OPERATE),
        "canDirectOk": authenticated and user.has_perm(PERM_OPERATE) and user.has_perm(PERM_DIRECT_OK),
    }


def _body(request: HttpRequest) -> dict[str, Any] | None:
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


# --- decoradores ------------------------------------------------------------------
def read_endpoint(view: Callable[..., JsonResponse]) -> Callable[..., HttpResponse]:
    @wraps(view)
    @never_cache
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if request.method != "GET":
            return error_response("METHOD_NOT_ALLOWED", "Método não permitido.", 405)
        if not can_read(request):
            return error_response("UNAUTHORIZED", "Entre com seu usuário para ver o painel.", 401)
        return view(request, *args, **kwargs)

    return wrapper


def command_endpoint(*permissions: str) -> Callable[[Callable[..., CommandResult]], Callable[..., HttpResponse]]:
    required = (PERM_OPERATE, *permissions)

    def decorator(view: Callable[..., CommandResult]) -> Callable[..., HttpResponse]:
        @wraps(view)
        @never_cache
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if request.method != "POST":
                return error_response("METHOD_NOT_ALLOWED", "Método não permitido.", 405)
            if not request.user.is_authenticated:
                return error_response("UNAUTHORIZED", "Entre com seu usuário para registrar ações.", 401)
            if not all(request.user.has_perm(permission) for permission in required):
                return error_response("FORBIDDEN", "Seu usuário não tem permissão para esta ação.", 403)
            body = _body(request)
            if body is None:
                return error_response(C.RESULT_VALIDATION, "Corpo da requisição deve ser um objeto JSON.", 400)
            result = view(request, body, *args, **kwargs)
            return json_response(result.to_dict(), result.http_status)

        return wrapper

    return decorator


def integration_endpoint(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    @csrf_exempt
    @wraps(view)
    @never_cache
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        token = settings.ERC_INTEGRATION_TOKEN
        if not token:
            return error_response("INTEGRATION_DISABLED", "Integração desativada: defina ERC_INTEGRATION_TOKEN.", 503)
        scheme, _, provided = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(provided.strip().encode(), token.encode()):
            response = error_response("UNAUTHORIZED", "Token de integração inválido.", 401)
            response["WWW-Authenticate"] = 'Bearer realm="engine-repair-control"'
            return response
        return view(request, *args, **kwargs)

    return wrapper


# --- leitura ----------------------------------------------------------------------
@read_endpoint
def me(request: HttpRequest) -> JsonResponse:
    return json_response({**user_info(request), "publicRead": settings.ERC_PUBLIC_READ})


@read_endpoint
def catalog_view(request: HttpRequest) -> JsonResponse:
    return json_response(catalog.get_catalog().as_public_dict())


@read_endpoint
def summary(request: HttpRequest) -> JsonResponse:
    data = reads.summary(reads.PanelFilters.from_params(request.GET))
    data["line"] = telemetry.public_status(telemetry.latest_snapshot())
    return json_response(data)


@read_endpoint
def queue(request: HttpRequest, status: str) -> JsonResponse:
    data = reads.queue(status, reads.PanelFilters.from_params(request.GET), reads.parse_page(request.GET.get("page")))
    if data["message"] == "Status inválido.":
        return error_response(C.RESULT_VALIDATION, data["message"], 400)
    return json_response(data)


@read_endpoint
def today_ok(request: HttpRequest) -> JsonResponse:
    return json_response(
        reads.today_ok(
            reads.PanelFilters.from_params(request.GET),
            reads.parse_page(request.GET.get("page")),
            include_audit=request.user.is_authenticated,
        )
    )


@read_endpoint
def case_detail(request: HttpRequest, case_id: int) -> JsonResponse:
    data = reads.case_detail(case_id, include_audit=request.user.is_authenticated)
    if data["available"] and not data["found"]:
        return error_response(C.RESULT_CASE_NOT_FOUND, data["message"], 404)
    return json_response(data, 200 if data["available"] else 503)


@read_endpoint
def engine_preview(request: HttpRequest, serial: str) -> JsonResponse:
    data = reads.deviation_preview(serial)
    data["ndr"] = reads.engine_ndr(serial) if data.get("valid") else None
    return json_response(data, 200 if data["available"] else 503)


@read_endpoint
def engine_ndr(request: HttpRequest, serial: str) -> JsonResponse:
    data = reads.engine_ndr(serial)
    return json_response(data, 200 if data["available"] else 503)


@read_endpoint
def line_status(request: HttpRequest) -> JsonResponse:
    return json_response(telemetry.public_status(telemetry.latest_snapshot()))


@read_endpoint
def history_options(request: HttpRequest) -> JsonResponse:
    return json_response(history.options())


def _history(request: HttpRequest, kind: str) -> JsonResponse:
    error, filters = history.parse_filters(request.GET)
    if error:
        return error_response(C.RESULT_VALIDATION, error, 400)
    data = history.search(kind, filters, reads.parse_page(request.GET.get("page")), request.user.is_authenticated)
    return json_response(data, 200 if data["available"] else 503)


@read_endpoint
def history_cases(request: HttpRequest) -> JsonResponse:
    return _history(request, "cases")


@read_endpoint
def history_events(request: HttpRequest) -> JsonResponse:
    return _history(request, "events")


# --- comandos do painel -------------------------------------------------------------
def _actor(request: HttpRequest) -> str:
    return request.user.get_username()


@command_endpoint()
def register_deviation(request: HttpRequest, body: dict[str, Any]) -> CommandResult:
    """Cadastro de motor NOK pelo painel (abre visita ou soma o desvio à visita aberta)."""
    return commands.register_deviation(
        engine_serial=body.get("engineSerial"),
        engine_type=body.get("engineType"),
        origin=body.get("origin"),
        description=body.get("description"),
        actor_username=_actor(request),
        idempotency_key=body.get("idempotencyKey"),
    )


@command_endpoint()
def register_external_repair(request: HttpRequest, body: dict[str, Any]) -> CommandResult:
    return commands.open_external_case(
        engine_serial=body.get("engineSerial"),
        engine_type=body.get("engineType"),
        origin=body.get("origin"),
        occurrence=body.get("occurrence"),
        repair_description=body.get("repairDescription"),
        repair_location=body.get("repairLocation"),
        actor_username=_actor(request),
        idempotency_key=body.get("idempotencyKey"),
    )


@command_endpoint()
def start_repair(request: HttpRequest, body: dict[str, Any], case_id: int) -> CommandResult:
    return commands.start_repair(
        case_id, body.get("rowVersion"), _actor(request), idempotency_key=body.get("idempotencyKey")
    )


@command_endpoint()
def complete_repair(request: HttpRequest, body: dict[str, Any], case_id: int) -> CommandResult:
    return commands.complete_repair(
        case_id,
        body.get("rowVersion"),
        body.get("repairDescription"),
        body.get("directRun"),
        _actor(request),
        idempotency_key=body.get("idempotencyKey"),
    )


@command_endpoint()
def return_to_nok(request: HttpRequest, body: dict[str, Any], case_id: int) -> CommandResult:
    return commands.return_to_nok(
        case_id, body.get("rowVersion"), body.get("reason"), _actor(request), idempotency_key=body.get("idempotencyKey")
    )


@command_endpoint()
def confirm_ok(request: HttpRequest, body: dict[str, Any], case_id: int) -> CommandResult:
    return commands.confirm_ok(
        case_id,
        body.get("rowVersion"),
        _actor(request),
        comment=body.get("comment"),
        idempotency_key=body.get("idempotencyKey"),
    )


@command_endpoint(PERM_DIRECT_OK)
def direct_ok(request: HttpRequest, body: dict[str, Any], case_id: int) -> CommandResult:
    return commands.direct_ok(
        case_id,
        body.get("rowVersion"),
        body.get("justification"),
        _actor(request),
        idempotency_key=body.get("idempotencyKey"),
    )


@command_endpoint()
def add_occurrence(request: HttpRequest, body: dict[str, Any], case_id: int) -> CommandResult:
    return commands.add_occurrence(
        case_id,
        body.get("description"),
        body.get("rowVersion"),
        _actor(request),
        origin=body.get("origin"),
        idempotency_key=body.get("idempotencyKey"),
    )


@command_endpoint()
def add_comment(request: HttpRequest, body: dict[str, Any], case_id: int) -> CommandResult:
    return commands.add_comment(
        case_id, body.get("comment"), _actor(request), idempotency_key=body.get("idempotencyKey")
    )


# --- integração (chão de fábrica) -------------------------------------------------------
@integration_endpoint
def integration_line_snapshot(request: HttpRequest) -> HttpResponse:
    """Última leitura da linha: takt, cronômetros e fila de sequenciamento (antigas tags OPC)."""
    if request.method != "POST":
        return error_response("METHOD_NOT_ALLOWED", "Método não permitido.", 405)
    body = _body(request)
    if body is None:
        return error_response(C.RESULT_VALIDATION, "Corpo da requisição deve ser um objeto JSON.", 400)
    try:
        error, snapshot = telemetry.save_snapshot(body)
    except DatabaseError as exc:
        logger.warning("Leitura da linha não gravada: %s", exc)
        return error_response(C.RESULT_DATABASE_ERROR, C.GENERIC_ERROR_MESSAGE, 503)
    if error:
        return error_response(C.RESULT_VALIDATION, error, 400)
    return json_response(
        {
            "success": True,
            "resultCode": C.RESULT_OK,
            "readAt": snapshot["readAt"],
            "lines": len(snapshot["lines"]),
            "queueItems": len(snapshot["sequence"]["queue"]),
        }
    )


def _integration_key(source_system: str, source_record_id: str, raw: Any) -> Any:
    if raw not in (None, ""):
        return raw
    return uuid.uuid5(uuid.NAMESPACE_URL, f"engine-repair/integration/{source_system}/{source_record_id}")


def _audit(source_system: str, source_record_id: str, result: CommandResult, payload: dict[str, Any]) -> None:
    """Registro da mensagem recebida (uma linha por origem/registro, com tentativas)."""
    now = timezone.now()
    values = {
        "last_attempt_at": now,
        "action": (result.action or "")[:30],
        "result_code": result.result_code[:40],
        "message": (result.message or "")[:400],
        "case_id": result.case_id,
        "payload": payload,
    }
    try:
        with transaction.atomic():
            updated = IntegrationMessage.objects.filter(
                source_system=source_system, source_record_id=source_record_id
            ).update(attempts=F("attempts") + 1, **values)
            if not updated:
                IntegrationMessage.objects.create(
                    source_system=source_system, source_record_id=source_record_id, received_at=now, **values
                )
    except DatabaseError as exc:  # a auditoria nunca derruba o comando já gravado
        logger.warning("Auditoria da integração não gravada (%s/%s): %s", source_system, source_record_id, exc)


@integration_endpoint
def integration_deviation(request: HttpRequest) -> HttpResponse:
    """Desvio vindo de um sistema externo (teste a quente, auditoria, pós-venda...)."""
    if request.method != "POST":
        return error_response("METHOD_NOT_ALLOWED", "Método não permitido.", 405)
    body = _body(request)
    if body is None:
        return error_response(C.RESULT_VALIDATION, "Corpo da requisição deve ser um objeto JSON.", 400)
    source_system = str(body.get("sourceSystem") or "").strip().upper()
    source_record_id = str(body.get("sourceRecordId") or "").strip()
    if not _SOURCE_SYSTEM.match(source_system):
        return error_response(C.RESULT_VALIDATION, "sourceSystem inválido (2-60 caracteres A-Z, 0-9, _ . -).", 400)
    if not _PRINTABLE.match(source_record_id):
        return error_response(C.RESULT_VALIDATION, "sourceRecordId obrigatório (até 100 caracteres ASCII).", 400)
    detected_at = None
    if body.get("detectedAt") not in (None, ""):
        try:
            detected_at = parse_datetime(str(body.get("detectedAt")))
        except ValueError:
            detected_at = None
        if detected_at is None:
            return error_response(C.RESULT_VALIDATION, "detectedAt deve ser uma data ISO 8601.", 400)
        if timezone.is_naive(detected_at):
            detected_at = timezone.make_aware(detected_at, timezone.get_current_timezone())
    result = commands.register_deviation(
        engine_serial=body.get("engineSerial"),
        engine_type=body.get("engineType"),
        origin=body.get("origin"),
        description=body.get("description"),
        actor_username=C.ACTOR_INTEGRATION_DEFAULT,
        source_system=source_system,
        source_record_id=source_record_id,
        idempotency_key=_integration_key(source_system, source_record_id, body.get("idempotencyKey")),
        detected_at=detected_at,
    )
    payload = {
        key: (str(body.get(key))[: C.TEXT_MAX_LENGTH] if body.get(key) is not None else None)
        for key in ("engineSerial", "engineType", "origin", "description", "detectedAt")
    }
    _audit(source_system, source_record_id, result, payload)
    return json_response(result.to_dict(), result.http_status)


@integration_endpoint
def integration_open_engines(request: HttpRequest) -> HttpResponse:
    if request.method != "GET":
        return error_response("METHOD_NOT_ALLOWED", "Método não permitido.", 405)
    data = reads.open_engines()
    return json_response(data, 200 if data["available"] else 503)
