from django.urls import path

from . import api, views

app_name = "repair"

urlpatterns = [
    # Páginas
    path("", views.panel, name="panel"),
    path("historico/", views.history_page, name="history"),
    path("historico/exportar.xlsx", views.history_export, name="history_export"),
    path("healthz", views.healthz, name="healthz"),
    # Leitura
    path("api/v1/me", api.me, name="api_me"),
    path("api/v1/catalog", api.catalog_view, name="api_catalog"),
    path("api/v1/summary", api.summary, name="api_summary"),
    path("api/v1/queue/<str:status>", api.queue, name="api_queue"),
    path("api/v1/today-ok", api.today_ok, name="api_today_ok"),
    path("api/v1/cases/<int:case_id>", api.case_detail, name="api_case"),
    path("api/v1/engines/<str:serial>/preview", api.engine_preview, name="api_engine_preview"),
    path("api/v1/engines/<str:serial>/ndr", api.engine_ndr, name="api_engine_ndr"),
    path("api/v1/line-status", api.line_status, name="api_line_status"),
    path("api/v1/history/options", api.history_options, name="api_history_options"),
    path("api/v1/history/cases", api.history_cases, name="api_history_cases"),
    path("api/v1/history/events", api.history_events, name="api_history_events"),
    # Comandos do painel (sessão + CSRF + permissão)
    path("api/v1/deviations", api.register_deviation, name="api_deviations"),
    path("api/v1/external-repairs", api.register_external_repair, name="api_external_repairs"),
    path("api/v1/cases/<int:case_id>/start-repair", api.start_repair, name="api_start_repair"),
    path("api/v1/cases/<int:case_id>/complete-repair", api.complete_repair, name="api_complete_repair"),
    path("api/v1/cases/<int:case_id>/return-to-nok", api.return_to_nok, name="api_return_to_nok"),
    path("api/v1/cases/<int:case_id>/confirm-ok", api.confirm_ok, name="api_confirm_ok"),
    path("api/v1/cases/<int:case_id>/direct-ok", api.direct_ok, name="api_direct_ok"),
    path("api/v1/cases/<int:case_id>/occurrences", api.add_occurrence, name="api_add_occurrence"),
    path("api/v1/cases/<int:case_id>/comments", api.add_comment, name="api_add_comment"),
    # Integração com o chão de fábrica (token Bearer)
    path("api/v1/integration/line-snapshot", api.integration_line_snapshot, name="api_integration_snapshot"),
    path("api/v1/integration/deviations", api.integration_deviation, name="api_integration_deviations"),
    path("api/v1/integration/open-engines", api.integration_open_engines, name="api_integration_open_engines"),
]
