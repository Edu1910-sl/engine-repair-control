"""API JSON, páginas e segurança: permissões, CSRF, token de integração e cabeçalhos."""

from __future__ import annotations

import json
import uuid

from django.test import Client, TestCase, override_settings

from repair import constants as C
from repair.models import IntegrationMessage, LineSnapshot, RepairCase

from .factories import NOW, closed_case, mechanic, open_nok, supervisor, user

TOKEN = "token-de-teste-123"


def post(client: Client, url: str, body=None, **extra):
    data = body if isinstance(body, (str, bytes)) else json.dumps(body or {})
    return client.post(url, data=data, content_type="application/json", **extra)


class PageTests(TestCase):
    def test_pages_render_with_config_and_security_headers(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="erc-config"')
        self.assertContains(response, "ENGINE REPAIR CONTROL")
        self.assertIn("script-src 'self'", response["Content-Security-Policy"])
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertIn("camera=()", response["Permissions-Policy"])
        self.assertIn("csrftoken", response.cookies)
        self.assertContains(self.client.get("/historico/"), "HISTÓRICO DE REPAROS")
        self.assertContains(self.client.get("/entrar/"), "csrfmiddlewaretoken")

    def test_no_inline_scripts_or_styles(self):
        html = self.client.get("/").content.decode()
        self.assertNotIn("<script>", html)
        self.assertNotIn(" style=", html)
        self.assertNotIn(" onclick=", html)

    @override_settings(ERC_PUBLIC_READ=False)
    def test_private_mode_requires_login(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/entrar/"))
        self.assertEqual(self.client.get("/api/v1/summary").status_code, 401)
        self.client.force_login(mechanic())
        self.assertEqual(self.client.get("/api/v1/summary").status_code, 200)

    def test_error_pages_in_portuguese(self):
        page = self.client.get("/nao-existe/")
        self.assertEqual(page.status_code, 404)
        self.assertContains(page, "Página não encontrada", status_code=404)
        api = self.client.get("/api/v1/nao-existe")
        self.assertEqual((api.status_code, api.json()["resultCode"]), (404, "NOT_FOUND"))
        from repair.views import server_error

        request = self.client.get("/").wsgi_request
        self.assertContains(server_error(request), "Erro interno", status_code=500)

    def test_healthz(self):
        response = self.client.get("/healthz")
        self.assertEqual((response.status_code, response.json()), (200, {"status": "ok", "database": True}))

    def test_login_and_logout(self):
        mechanic()
        response = self.client.post("/entrar/", {"username": "mecanico.teste", "password": "senha-teste-123"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.client.get("/api/v1/me").json()["authenticated"])
        self.client.post("/sair/")
        self.assertFalse(self.client.get("/api/v1/me").json()["authenticated"])


class ReadApiTests(TestCase):
    def test_me_reflects_permissions(self):
        self.assertEqual(self.client.get("/api/v1/me").json()["canOperate"], False)
        self.client.force_login(mechanic())
        me = self.client.get("/api/v1/me").json()
        self.assertEqual((me["canOperate"], me["canDirectOk"]), (True, False))
        self.client.force_login(supervisor())
        self.assertTrue(self.client.get("/api/v1/me").json()["canDirectOk"])

    def test_read_endpoints(self):
        opened = open_nok("TST000001")
        self.assertEqual(self.client.get("/api/v1/summary").json()["counts"]["nok"], 1)
        queue = self.client.get("/api/v1/queue/NOK", {"search": "TST"}).json()
        self.assertEqual(queue["cards"][0]["caseId"], opened.case_id)
        self.assertEqual(self.client.get("/api/v1/queue/OK").status_code, 400)
        self.assertEqual(self.client.get("/api/v1/catalog").json()["release"]["targetPosition"], 30)
        detail = self.client.get(f"/api/v1/cases/{opened.case_id}").json()
        self.assertEqual(detail["events"][0]["actor"], C.UNAVAILABLE)  # anônimo não vê usuário
        self.assertEqual(self.client.get("/api/v1/cases/999999").status_code, 404)
        preview = self.client.get("/api/v1/engines/tst000001/preview").json()
        self.assertEqual((preview["action"], preview["ndr"]["ndr"]), (C.ACTION_OCCURRENCE_ADDED, False))
        self.assertFalse(self.client.get("/api/v1/engines/TST000001/ndr").json()["ndr"])
        self.assertFalse(self.client.get("/api/v1/line-status").json()["available"])
        self.assertEqual(self.client.get("/api/v1/today-ok").json()["items"], [])
        response = self.client.get("/api/v1/summary")
        self.assertIn("no-cache", response["Cache-Control"])
        self.assertEqual(self.client.post("/api/v1/summary").status_code, 405)

    def test_history_endpoints(self):
        closed_case("TST000001", now=NOW)
        self.assertEqual(self.client.get("/api/v1/history/cases", {"dateFrom": "ontem"}).status_code, 400)
        cases = self.client.get("/api/v1/history/cases", {"serial": "TST"}).json()
        self.assertEqual(cases["total"], 1)
        events = self.client.get("/api/v1/history/events", {"status": "OK"}).json()
        self.assertEqual(events["total"], 1)
        options = self.client.get("/api/v1/history/options").json()
        self.assertEqual(options["origins"][0]["value"], "MANUAL")

    def test_history_export(self):
        closed_case("TST000001", now=NOW)
        response = self.client.get("/historico/exportar.xlsx", {"kind": "events"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn('attachment; filename="historico_eventos_', response["Content-Disposition"])
        self.assertEqual(self.client.get("/historico/exportar.xlsx", {"kind": "x"}).status_code, 400)
        self.assertEqual(self.client.get("/historico/exportar.xlsx", {"status": "x"}).status_code, 400)


class CommandApiTests(TestCase):
    def register(self, serial="TST000001", **extra):
        body = {
            "engineSerial": serial,
            "engineType": "1.6 FLEX",
            "origin": "QG1",
            "description": "Torque fora",
            "idempotencyKey": str(uuid.uuid4()),
            **extra,
        }
        return post(self.client, "/api/v1/deviations", body)

    def test_authentication_and_permissions(self):
        self.assertEqual(self.register().status_code, 401)
        self.client.force_login(user("visitante"))
        self.assertEqual(self.register().status_code, 403)
        self.client.force_login(mechanic())
        response = self.register()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual((data["success"], data["resultCode"], data["action"]), (True, "OK", "OPENED"))
        self.assertEqual(data["rowVersion"], "0000000000000001")
        self.assertEqual(self.client.get("/api/v1/deviations").status_code, 405)

    def test_body_must_be_json_object(self):
        self.client.force_login(mechanic())
        self.assertEqual(post(self.client, "/api/v1/deviations", "não é json").status_code, 400)
        self.assertEqual(post(self.client, "/api/v1/deviations", "[1, 2]").status_code, 400)
        self.assertEqual(self.register(description="").json()["resultCode"], C.RESULT_VALIDATION)

    def test_full_lifecycle_and_direct_ok_permission(self):
        self.client.force_login(mechanic())
        case_id = self.register().json()["caseId"]
        url = f"/api/v1/cases/{case_id}"

        def act(path, body):
            return post(self.client, f"{url}/{path}", {"idempotencyKey": str(uuid.uuid4()), **body})

        version = act("start-repair", {"rowVersion": "0000000000000001"}).json()["rowVersion"]
        stale = act("start-repair", {"rowVersion": "0000000000000001"})
        self.assertEqual((stale.status_code, stale.json()["resultCode"]), (409, C.RESULT_CONFLICT))
        done = act(
            "complete-repair", {"rowVersion": version, "repairDescription": "Torque refeito", "directRun": False}
        )
        self.assertEqual(done.json()["directRunApplied"], False)
        version = act(
            "return-to-nok", {"rowVersion": done.json()["rowVersion"], "reason": "Vazamento no teste"}
        ).json()["rowVersion"]
        self.assertEqual(
            act("occurrences", {"rowVersion": version, "description": "Ruído", "origin": "TESTE_QUENTE"}).status_code,
            200,
        )
        self.assertEqual(act("comments", {"comment": "Aguardando liberação"}).status_code, 200)
        justification = {"rowVersion": version, "justification": "Liberado pela engenharia de produto"}
        self.assertEqual(act("direct-ok", justification).status_code, 403)
        self.client.force_login(supervisor())
        closed = act("direct-ok", justification)
        self.assertEqual((closed.status_code, closed.json()["currentStatus"]), (200, C.OK))
        again = act("start-repair", {"rowVersion": closed.json()["rowVersion"]})
        self.assertEqual((again.status_code, again.json()["resultCode"]), (409, C.RESULT_CASE_CLOSED))
        self.assertEqual(
            post(self.client, "/api/v1/cases/999999/start-repair", {"rowVersion": version}).status_code, 404
        )

    def test_external_repair_and_confirm(self):
        self.client.force_login(mechanic())
        body = {
            "engineSerial": "TST000009",
            "engineType": "3.0 V6",
            "origin": "AUDITORIA",
            "occurrence": "Ruído",
            "repairDescription": "Polia trocada",
            "repairLocation": "FORNECEDOR",
        }
        created = post(self.client, "/api/v1/external-repairs", body).json()
        self.assertEqual(created["currentStatus"], C.REPAIRED)
        confirmed = post(
            self.client,
            f"/api/v1/cases/{created['caseId']}/confirm-ok",
            {"rowVersion": created["rowVersion"], "comment": "Teste aprovado"},
        )
        self.assertEqual(confirmed.json()["currentStatus"], C.OK)

    def test_csrf_is_enforced_for_session_commands(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(mechanic())
        refused = post(client, "/api/v1/deviations", {"engineSerial": "TST000001", "origin": "QG1", "description": "x"})
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.json()["resultCode"], "CSRF_FAILED")
        client.get("/")
        token = client.cookies["csrftoken"].value
        accepted = post(
            client,
            "/api/v1/deviations",
            {"engineSerial": "TST000001", "origin": "QG1", "description": "x"},
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(accepted.status_code, 200)


@override_settings(ERC_INTEGRATION_TOKEN=TOKEN)
class IntegrationApiTests(TestCase):
    auth = {"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"}

    def deviation(self, **extra):
        body = {
            "sourceSystem": "teste_quente",
            "sourceRecordId": "TQ-0001",
            "engineSerial": "TST000001",
            "engineType": "1.6 FLEX",
            "origin": "HOT TEST",
            "description": "Ruído no comando",
            **extra,
        }
        return post(self.client, "/api/v1/integration/deviations", body, **self.auth)

    def test_token_required(self):
        url = "/api/v1/integration/open-engines"
        self.assertEqual(self.client.get(url).status_code, 401)
        wrong = self.client.get(url, HTTP_AUTHORIZATION="Bearer errado")
        self.assertEqual(wrong.status_code, 401)
        self.assertIn("Bearer", wrong["WWW-Authenticate"])
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f"Basic {TOKEN}").status_code, 401)
        self.assertEqual(self.client.get(url, **self.auth).status_code, 200)
        with self.settings(ERC_INTEGRATION_TOKEN=""):
            disabled = self.client.get(url, **self.auth)
        self.assertEqual((disabled.status_code, disabled.json()["resultCode"]), (503, "INTEGRATION_DISABLED"))

    def test_deviation_is_idempotent_and_audited(self):
        client = Client(enforce_csrf_checks=True)  # integração não usa sessão nem CSRF
        body = {
            "sourceSystem": "TESTE_QUENTE",
            "sourceRecordId": "TQ-0001",
            "engineSerial": "TST000001",
            "origin": "TESTE_QUENTE",
            "description": "Ruído",
            "detectedAt": "2026-03-10T09:58:00-03:00",
        }
        first = post(client, "/api/v1/integration/deviations", body, **self.auth)
        self.assertEqual((first.status_code, first.json()["action"]), (200, C.ACTION_OPENED))
        retry = post(client, "/api/v1/integration/deviations", body, **self.auth)
        self.assertEqual((retry.json()["resultCode"], retry.json()["action"]), (C.RESULT_DUPLICATE, C.ACTION_OPENED))
        message = IntegrationMessage.objects.get(source_system="TESTE_QUENTE", source_record_id="TQ-0001")
        self.assertEqual((message.attempts, message.result_code), (2, C.RESULT_DUPLICATE))
        self.assertEqual(message.case_id, first.json()["caseId"])
        self.assertEqual(RepairCase.objects.get().created_by, C.ACTOR_INTEGRATION_DEFAULT)

    def test_deviation_validation(self):
        self.assertEqual(self.deviation(sourceSystem="x").status_code, 400)
        self.assertEqual(self.deviation(sourceRecordId="").status_code, 400)
        self.assertEqual(self.deviation(detectedAt="ontem").status_code, 400)
        self.assertEqual(self.deviation(description="").status_code, 400)
        self.assertEqual(self.deviation().json()["action"], C.ACTION_OPENED)
        self.assertEqual(RepairCase.objects.get().origin, "TESTE_QUENTE")

    def test_line_snapshot(self):
        url = "/api/v1/integration/line-snapshot"
        body = {
            "source": "SIM",
            "readAt": NOW.isoformat(),
            "lines": {"BASE": {"taktSeconds": 96.5, "timeLeftSeconds": 41}},
            "sequence": {
                "taktSeconds": 150,
                "remainingSeconds": 88,
                "queue": [{"engineSerial": "TST000001", "position": 1, "local": "LINHA"}],
            },
        }
        response = post(self.client, url, body, **self.auth)
        self.assertEqual(
            response.json(),
            {"success": True, "resultCode": "OK", "readAt": NOW.isoformat(), "lines": 1, "queueItems": 1},
        )
        self.assertEqual(LineSnapshot.objects.count(), 1)
        self.assertEqual(post(self.client, url, {"lines": [1]}, **self.auth).status_code, 400)
        self.assertEqual(self.client.get(url, **self.auth).status_code, 405)
        status = self.client.get("/api/v1/line-status").json()
        self.assertEqual((status["available"], status["source"]), (True, "SIM"))

    def test_open_engines(self):
        open_nok("TST000001")
        closed_case("TST000002")
        data = self.client.get("/api/v1/integration/open-engines", **self.auth).json()
        self.assertEqual(
            data["engines"],
            [{"caseId": data["engines"][0]["caseId"], "engineSerial": "TST000001", "currentStatus": C.NOK}],
        )
