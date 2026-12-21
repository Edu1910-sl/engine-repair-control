"""Páginas HTML (painel e histórico), exportação Excel, health check e falha de CSRF."""

from __future__ import annotations

import logging

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.db import DatabaseError, connection
from django.http import HttpRequest, HttpResponse, HttpResponseServerError, JsonResponse
from django.shortcuts import render
from django.template import loader
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from . import catalog
from . import constants as C
from .api import can_read, user_info
from .services import exports, history

logger = logging.getLogger("repair.views")

COLUMNS = [
    {"status": C.NOK, "css": "nok", "title": "MOTORES NOK", "subtitle": "Aguardando chegada à mecânica"},
    {
        "status": C.IN_REPAIR,
        "css": "repair",
        "title": "MOTORES EM REPARO",
        "subtitle": "Prioridade para liberação à sequência",
    },
    {
        "status": C.REPAIRED,
        "css": "repaired",
        "title": "MOTORES REPARADOS",
        "subtitle": "Reparo concluído · aguardando teste",
    },
]


def _page_config(request: HttpRequest) -> dict:
    return {
        "user": user_info(request),
        "catalog": catalog.get_catalog().as_public_dict(),
        "refreshSeconds": 30,
        "pageSize": C.PAGE_SIZE,
        "loginUrl": f"{reverse('login')}?next={request.path}",
        "api": "/api/v1",
        "timeZone": settings.TIME_ZONE,
        "exportUrl": reverse("repair:history_export"),
    }


@require_GET
@ensure_csrf_cookie
def panel(request: HttpRequest) -> HttpResponse:
    if not can_read(request):
        return redirect_to_login(request.get_full_path())
    cat = catalog.get_catalog()
    return render(
        request,
        "repair/panel.html",
        {
            "page_config": _page_config(request),
            "columns": COLUMNS,
            "engine_types": cat.engine_types,
            "origins": cat.origins.values(),
        },
    )


@require_GET
@ensure_csrf_cookie
def history_page(request: HttpRequest) -> HttpResponse:
    if not can_read(request):
        return redirect_to_login(request.get_full_path())
    return render(request, "repair/history.html", {"page_config": _page_config(request)})


@require_GET
@never_cache
def history_export(request: HttpRequest) -> HttpResponse:
    if not can_read(request):
        return redirect_to_login(request.get_full_path())
    kind = request.GET.get("kind", "cases")
    if kind not in history.KINDS:
        return HttpResponse("Tipo de exportação inválido.", status=400, content_type="text/plain; charset=utf-8")
    error, filters = history.parse_filters(request.GET)
    if error:
        return HttpResponse(error, status=400, content_type="text/plain; charset=utf-8")
    try:
        content, filename = exports.export_history(kind, filters, include_audit=request.user.is_authenticated)
    except DatabaseError as exc:
        logger.warning("Exportação indisponível: %s", exc)
        return HttpResponse(C.NO_CONNECTION_TEXT, status=503, content_type="text/plain; charset=utf-8")
    response = HttpResponse(content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@require_GET
@never_cache
def healthz(request: HttpRequest) -> JsonResponse:
    """Usado pelo docker-compose e por balanceadores: 200 com banco ok, 503 sem banco."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        database = True
    except DatabaseError:
        database = False
    return JsonResponse(
        {"status": "ok" if database else "degraded", "database": database}, status=200 if database else 503
    )


def csrf_failure(request: HttpRequest, reason: str = "") -> HttpResponse:
    message = "Sessão expirada ou página desatualizada. Recarregue a página e tente de novo."
    if request.path.startswith("/api/"):
        return JsonResponse({"success": False, "resultCode": "CSRF_FAILED", "message": message}, status=403)
    return render(request, "repair/error.html", {"title": "Ação recusada", "message": message}, status=403)


def not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """404 em português: JSON para a API, página com o visual do painel para o resto."""
    if request.path.startswith("/api/"):
        return JsonResponse(
            {"success": False, "resultCode": "NOT_FOUND", "message": "Recurso não encontrado."},
            status=404,
            json_dumps_params={"ensure_ascii": False},
        )
    message = "O endereço acessado não existe. Confira o link ou volte ao painel."
    return render(request, "repair/error.html", {"title": "Página não encontrada", "message": message}, status=404)


def server_error(request: HttpRequest) -> HttpResponse:
    """500 sem tocar no banco (o erro pode ter sido justamente o banco fora do ar)."""
    if request.path.startswith("/api/"):
        return JsonResponse(
            {"success": False, "resultCode": "SERVER_ERROR", "message": C.GENERIC_ERROR_MESSAGE},
            status=500,
            json_dumps_params={"ensure_ascii": False},
        )
    return HttpResponseServerError(loader.get_template("repair/500.html").render())
