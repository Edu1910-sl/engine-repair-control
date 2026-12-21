# API JSON (v1)

Todas as rotas ficam sob `/api/v1/`, respondem JSON em UTF-8 com chaves em camelCase e nunca são guardadas
em cache (`Cache-Control: max-age=0, no-cache, no-store, must-revalidate, private`). Datas vêm em ISO 8601 com fuso (`occurredAt`) e, quando a
tela precisa, também formatadas no fuso configurado (`occurredAtText`, ex.: `21/12/2026 08:51`).

São três grupos:

| Grupo | Método | Autenticação |
| --- | --- | --- |
| [Leitura](#leitura) | `GET` | pública com `ERC_PUBLIC_READ=true`; senão, sessão |
| [Comandos do painel](#comandos-do-painel) | `POST` | sessão + CSRF + permissão |
| [Integração](#integração-chão-de-fábrica) | `POST`/`GET` | `Authorization: Bearer <ERC_INTEGRATION_TOKEN>` |

## Erros e códigos de resultado

Erros fora dos comandos têm sempre o mesmo formato:

```json
{"success": false, "resultCode": "METHOD_NOT_ALLOWED", "message": "Método não permitido."}
```

| HTTP | `resultCode` | Quando |
| --- | --- | --- |
| 200 | `OK` | comando gravado |
| 200 | `DUPLICATE_COMMAND` | a mesma `idempotencyKey` já foi processada: **é sucesso** (duplo clique, resposta perdida, reenvio) |
| 400 | `VALIDATION_ERROR` | entrada inválida (série, textos, token de versão, filtros) |
| 401 | `UNAUTHORIZED` | sem sessão (painel) ou token inválido (integração) |
| 403 | `FORBIDDEN` | usuário sem a permissão exigida |
| 403 | `CSRF_FAILED` | comando do painel sem o cabeçalho `X-CSRFToken` válido |
| 404 | `CASE_NOT_FOUND` / `NOT_FOUND` | visita inexistente / rota inexistente (JSON com `DJANGO_DEBUG=false`; em modo debug o Django mostra a página de diagnóstico) |
| 405 | `METHOD_NOT_ALLOWED` | método HTTP errado |
| 409 | `CONCURRENCY_CONFLICT` | o `rowVersion` enviado não é mais o atual (outra pessoa alterou a visita) |
| 409 | `CASE_CLOSED` | a visita já foi liberada (OK) |
| 409 | `OPEN_CASE_EXISTS` | já existe visita aberta para o motor (reparo externo) |
| 409 | `INVALID_TRANSITION` | a transição não existe a partir do status atual |
| 409 | `TRANSITION_NOT_ALLOWED` | OK Direto sem retrabalho anterior |
| 409 | `OCCURRENCE_NOT_ALLOWED` | ocorrência fora de NOK / EM REPARO |
| 503 | `DATABASE_ERROR` | falha de banco (nada foi gravado) |
| 503 | `INTEGRATION_DISABLED` | `ERC_INTEGRATION_TOKEN` não configurado |
| 500 | `SERVER_ERROR` | erro inesperado (detalhes só no log do servidor) |

## Leitura

Visitantes anônimos (quando a leitura pública está ligada) recebem `"—"` no lugar de nomes de usuário
(`actor`, `createdBy`, `okBy`...) e de sistemas de origem (`sourceSystem`).

| Rota | Retorna |
| --- | --- |
| `GET /api/v1/me` | usuário atual e o que ele pode fazer (`canOperate`, `canDirectOk`) |
| `GET /api/v1/catalog` | origens, tipos de motor, locais de reparo, regra de liberação e janela útil |
| `GET /api/v1/summary` | KPIs do painel + estado da leitura da linha |
| `GET /api/v1/queue/{status}` | uma página de cards da coluna `NOK`, `IN_REPAIR` ou `REPAIRED` (50 por página, mais antigos primeiro) |
| `GET /api/v1/today-ok` | motores liberados hoje |
| `GET /api/v1/cases/{id}` | dados do dock: card, visita, desvios, linha do tempo e NDR do motor |
| `GET /api/v1/engines/{serial}/preview` | o que um novo desvio faria com este motor (prévia do cadastro) |
| `GET /api/v1/engines/{serial}/ndr` | se o motor tem NDR permanente |
| `GET /api/v1/line-status` | idade e origem da última leitura da linha |
| `GET /api/v1/history/options` | opções dos filtros do histórico |
| `GET /api/v1/history/cases` | histórico por visita (100 por página, até 5000 linhas) |
| `GET /api/v1/history/events` | histórico por evento |
| `GET /historico/exportar.xlsx?kind=cases\|events` | o mesmo histórico em Excel (mesmos filtros) |

**Filtros do painel** (`summary`, `queue`, `today-ok`): `search` (parte do número de série), `engineType`,
`origin` (casa com a origem da visita **ou** de qualquer ocorrência dela) e `page`.

**Filtros do histórico**: `serial` (prefixo), `dateFrom` e `dateTo` (`AAAA-MM-DD`, inclusivos), `status`,
`directRun` (`SIM`/`DR` ou `NAO`/`NDR`), `origins` e `engineTypes` (repetidos ou separados por vírgula) e `page`.

### Exemplo: resumo do painel

```bash
curl -s http://localhost:8000/api/v1/summary
```

```json
{
  "available": true,
  "message": "",
  "counts": {"nok": 9, "inRepair": 4, "repaired": 5, "okToday": 4},
  "display": {"nok": "9", "inRepair": "4", "repaired": "5", "okToday": "4"},
  "oldestOpenAt": "2026-12-21T06:51:55+00:00",
  "filters": {"search": "", "engineType": "", "origin": ""},
  "generatedAt": "2026-12-21T11:51:58.950882+00:00",
  "line": {"available": true, "source": "LINE_SIMULATOR", "readAt": "2026-12-21T11:51:55+00:00", "ageSeconds": 3}
}
```

`available: false` (com `message: "SEM CONEXÃO COM O BANCO"`) é como as leituras avisam que o banco está
fora — a tela mostra o aviso em vez de zeros.

### Exemplo: um card da fila

Cada card já vem pronto para a tela: textos, previsão e quais botões ficam ativos. O `rowVersion` é o
token que o próximo comando precisa devolver.

```bash
curl -s "http://localhost:8000/api/v1/queue/NOK?origin=TESTE_QUENTE&page=1"
```

```jsonc
{
  "status": "NOK", "statusDisplay": "NOK", "page": 1, "pageSize": 50, "hasMore": false,
  "cards": [
    {
      "caseId": 271,
      "engineSerial": "MT262600271",
      "visitNumber": 1,
      "engineType": "2.0 TURBO",
      "origin": "TESTE_QUENTE",
      "originLabel": "TESTE A QUENTE",
      "entryMode": "LOCAL_NOK",
      "entryModeLabel": "Desvio local",
      "currentStatus": "NOK",
      "statusDisplay": "NOK",
      "reworkCount": 0,
      "rowVersion": "0000000000000001",
      "summaryText": "Rosca danificada no furo do bloco",
      "metaText": "ENTRADA 21/12 07:41 | NO STATUS 1h 10min",
      "occurrenceLines": [
        {"origin": "TESTE_QUENTE", "originLabel": "TESTE A QUENTE", "description": "Falha de ignição no cilindro 2"},
        {"origin": "QG1", "originLabel": "QG1 · BLOCO", "description": "Rosca danificada no furo do bloco"}
      ],
      "moreDeviations": 0,
      "prediction": {
        "visible": true,
        "type": "LINE_EXIT",
        "state": "DUE",
        "reason": "OK",
        "title": "SAÍDA ESTIMADA DA LINHA",
        "value": "Prazo atingido",
        "at": "PREV. 21/12 07:47",
        "detail": "Tempo fixo de 6 min desde o registro",
        "dueAt": "2026-12-21T07:47:55-03:00",
        "countdown": "MINUTES"
      },
      "actions": {
        "startRepair": true, "completeRepair": false, "returnToNok": false, "confirmOk": false,
        "directOk": false, "addOccurrence": true, "addComment": true
      }
    }
    // ... demais cards
  ]
}
```

### Exemplo: prévia do cadastro

Antes de gravar, a tela pergunta o que vai acontecer com o motor:

```bash
curl -s http://localhost:8000/api/v1/engines/MT0012345/preview
```

```json
{
  "available": true,
  "valid": true,
  "engineSerial": "MT0012345",
  "openCase": null,
  "action": "OPENED",
  "message": "Nenhuma visita aberta: será aberta uma nova visita NOK.",
  "ndr": {"available": true, "engineSerial": "MT0012345", "ndr": false, "at": null, "visitNumber": null, "message": ""}
}
```

`action` pode ser `OPENED` (nova visita), `OCCURRENCE_ADDED` (motor já em NOK ou EM REPARO: o desvio entra
na visita aberta) ou `RETURNED_TO_NOK` (motor AGUARDANDO TESTE: volta para NOK com retrabalho +1).

### Dock de detalhes

`GET /api/v1/cases/{id}` devolve `card` (o mesmo objeto da fila), `case` (todos os dados da visita),
`occurrences`, `events` (linha do tempo, mais recente primeiro) e `ndr` (só para visitas abertas; `null`
nas encerradas). Um evento:

```json
{
  "eventId": 1377,
  "caseId": 283,
  "sequenceNumber": 3,
  "eventType": "REPAIR_COMPLETED",
  "eventLabel": "Reparo concluído",
  "fromStatus": "IN_REPAIR",
  "fromStatusDisplay": "EM REPARO",
  "toStatus": "REPAIRED",
  "toStatusDisplay": "AGUARDANDO TESTE",
  "occurredAt": "2026-12-21T11:51:59.142801+00:00",
  "occurredAtText": "21/12/2026 08:51",
  "actor": "mecanico",
  "origin": "QG1",
  "originLabel": "QG1 · BLOCO",
  "reasonCode": null,
  "comment": "",
  "repairDescription": "Junta do cabeçote substituída",
  "repairLocation": "",
  "directRun": true,
  "directRunText": "DR",
  "sourceSystem": "WEB_PANEL"
}
```

## Comandos do painel

Requisitos: sessão do Django (login em `/entrar/`), cabeçalho `X-CSRFToken` com o valor do cookie
`csrftoken` e a permissão `repair.operate_panel` (grupo **Mecânicos**). O OK Direto exige também
`repair.direct_ok` (grupo **Supervisores**). O corpo é sempre um objeto JSON.

| Rota | Corpo | Efeito |
| --- | --- | --- |
| `POST /api/v1/deviations` | `engineSerial`, `engineType`, `origin`, `description` | abre visita NOK, soma ocorrência ou retorna para NOK |
| `POST /api/v1/external-repairs` | `engineSerial`, `engineType`, `origin`, `occurrence`, `repairDescription`, `repairLocation` | abre a visita já AGUARDANDO TESTE |
| `POST /api/v1/cases/{id}/start-repair` | `rowVersion` | NOK → EM REPARO |
| `POST /api/v1/cases/{id}/complete-repair` | `rowVersion`, `repairDescription`, `directRun` (`true`/`false`) | EM REPARO → AGUARDANDO TESTE |
| `POST /api/v1/cases/{id}/return-to-nok` | `rowVersion`, `reason` | AGUARDANDO TESTE → NOK (retrabalho +1) |
| `POST /api/v1/cases/{id}/confirm-ok` | `rowVersion`, `comment` (opcional) | AGUARDANDO TESTE → OK |
| `POST /api/v1/cases/{id}/direct-ok` | `rowVersion`, `justification` (mín. 10 caracteres) | NOK → OK, exceção auditada |
| `POST /api/v1/cases/{id}/occurrences` | `rowVersion`, `description`, `origin` (opcional) | nova ocorrência na visita |
| `POST /api/v1/cases/{id}/comments` | `comment` | comentário na linha do tempo |

Todos aceitam `idempotencyKey` (UUID). A tela gera uma chave por formulário aberto e a reutiliza nas
novas tentativas; sem chave, o servidor gera uma e o comando deixa de ser idempotente.

### Resposta (`CommandResult`)

| Campo | Sempre | Descrição |
| --- | --- | --- |
| `success` | sim | `true` para `OK` e `DUPLICATE_COMMAND` |
| `resultCode` | sim | ver a [tabela de códigos](#erros-e-códigos-de-resultado) |
| `message` | sim | texto pronto para o toast da tela |
| `caseId`, `currentStatus`, `rowVersion` | sim (podem ser `null`) | estado da visita **depois** do comando |
| `visitNumber` | quando há visita | número da visita do motor |
| `action`, `createdNow` | desvios | `OPENED` / `OCCURRENCE_ADDED` / `RETURNED_TO_NOK`; se a visita nasceu agora |
| `directRunApplied`, `ndrKept` | conclusão de reparo | Direct Run gravado; `ndrKept: true` quando o pedido foi DR mas o motor já tinha NDR permanente |

### Exemplo de ciclo completo com `curl`

```bash
BASE=http://localhost:8000
# 1) sessão + token CSRF
curl -s -c cookies.txt "$BASE/entrar/" -o /dev/null
CSRF=$(awk '$6 == "csrftoken" {print $7}' cookies.txt)
curl -s -b cookies.txt -c cookies.txt "$BASE/entrar/" -o /dev/null \
  --data-urlencode "username=mecanico" --data-urlencode "password=demo1234" \
  --data-urlencode "csrfmiddlewaretoken=$CSRF"
CSRF=$(awk '$6 == "csrftoken" {print $7}' cookies.txt)   # o Django troca o token no login

# 2) registra o desvio
curl -s -b cookies.txt -X POST "$BASE/api/v1/deviations" \
  -H "Content-Type: application/json" -H "X-CSRFToken: $CSRF" \
  -d '{"engineSerial": "MT0012345", "engineType": "1.6 FLEX", "origin": "QG1",
       "description": "Ruído anormal no cabeçote",
       "idempotencyKey": "3f2b8c1e-5a4d-4e8f-9b7a-1c2d3e4f5a6b"}'
```

```json
{"success": true, "resultCode": "OK", "message": "Visita aberta.", "caseId": 283, "currentStatus": "NOK",
 "rowVersion": "0000000000000001", "visitNumber": 1, "action": "OPENED", "createdNow": true}
```

Reenviar exatamente o mesmo corpo não grava de novo:

```json
{"success": true, "resultCode": "DUPLICATE_COMMAND", "message": "Desvio já registrado.", "caseId": 283,
 "currentStatus": "NOK", "rowVersion": "0000000000000001", "visitNumber": 1, "action": "OPENED", "createdNow": false}
```

Iniciar o reparo devolvendo o `rowVersion` atual:

```bash
curl -s -b cookies.txt -X POST "$BASE/api/v1/cases/283/start-repair" \
  -H "Content-Type: application/json" -H "X-CSRFToken: $CSRF" \
  -d '{"rowVersion": "0000000000000001", "idempotencyKey": "6a1c9f40-2b7e-4d55-8f0a-93e1c2b4d7aa"}'
```

```json
{"success": true, "resultCode": "OK", "message": "Reparo iniciado: motor EM REPARO.", "caseId": 283,
 "currentStatus": "IN_REPAIR", "rowVersion": "0000000000000002", "visitNumber": 1}
```

Um segundo comando (outra chave) com o token antigo `0000000000000001` é recusado sem alterar nada:

```json
{"success": false, "resultCode": "CONCURRENCY_CONFLICT",
 "message": "O caso foi alterado por outra ação. Recarregue e tente novamente.", "caseId": 283,
 "currentStatus": "IN_REPAIR", "rowVersion": "0000000000000002", "visitNumber": 1}
```

## Integração (chão de fábrica)

Usada pelo simulador Java e por qualquer sistema externo. Exige `Authorization: Bearer <token>` com o valor
de `ERC_INTEGRATION_TOKEN` (comparação em tempo constante). Sem token configurado as rotas respondem
`503 INTEGRATION_DISABLED`; token errado responde `401` com `WWW-Authenticate: Bearer`.

### `POST /api/v1/integration/line-snapshot`

A leitura da linha que substitui as tags OPC: takt e cronômetro por linha e a fila de sequenciamento.
Até 20 linhas e 500 itens na fila; `readAt` é opcional (padrão: agora).

```bash
curl -s -X POST http://localhost:8000/api/v1/integration/line-snapshot \
  -H "Authorization: Bearer $ERC_INTEGRATION_TOKEN" -H "Content-Type: application/json" \
  -d '{
    "source": "LINE_SIMULATOR",
    "readAt": "2026-12-21T12:00:00-03:00",
    "lines": {
      "BASE":  {"running": true, "taktSeconds": 150, "timeLeftSeconds": 95},
      "FINAL": {"running": true, "taktSeconds": 150, "timeLeftSeconds": 40}
    },
    "sequence": {
      "running": true, "taktSeconds": 150, "remainingSeconds": 60,
      "queue": [
        {"engineSerial": "SM26122100001", "position": 28, "local": "LINHA"},
        {"engineSerial": "SM26122100002", "position": 31, "local": "MECANICA/TESTE"}
      ]
    }
  }'
```

```json
{"success": true, "resultCode": "OK", "readAt": "2026-12-21T12:00:00-03:00", "lines": 2, "queueItems": 2}
```

Uso nas previsões: `lines.<LINHA>.taktSeconds` e `timeLeftSeconds` alimentam a saída estimada da linha
(estações × takt e o cronômetro congelado das origens `TIMER`); a posição do motor em `sequence.queue`
alimenta a previsão de liberação para a sequência (alvo: posição 30). Um motor cujo item na fila tem
`local` igual a `MECANICA/TESTE` aparece como retido. Leituras com mais de 75 s são tratadas como
desatualizadas.

### `POST /api/v1/integration/deviations`

Mesmo comando do cadastro de NOK do painel, identificado pelo sistema de origem:

```bash
curl -s -X POST http://localhost:8000/api/v1/integration/deviations \
  -H "Authorization: Bearer $ERC_INTEGRATION_TOKEN" -H "Content-Type: application/json" \
  -d '{"sourceSystem": "TESTE_QUENTE", "sourceRecordId": "TQ-2026-000123",
       "engineSerial": "MT0098765", "engineType": "2.0 TURBO", "origin": "TESTE_QUENTE",
       "description": "Pressão de óleo abaixo do mínimo", "detectedAt": "2026-12-21T09:15:00-03:00"}'
```

```json
{"success": true, "resultCode": "OK", "message": "Visita aberta.", "caseId": 284, "currentStatus": "NOK",
 "rowVersion": "0000000000000001", "visitNumber": 1, "action": "OPENED", "createdNow": true}
```

- `sourceSystem`: 2 a 60 caracteres `A-Z 0-9 _ . -`; `sourceRecordId`: até 100 caracteres ASCII.
- Sem `idempotencyKey`, a chave é derivada de forma determinística:
  `uuid5(NAMESPACE_URL, "engine-repair/integration/{sourceSystem}/{sourceRecordId}")`. Reenviar a mesma
  mensagem responde `DUPLICATE_COMMAND`.
- Cada mensagem fica auditada na tabela `integration_message` (uma linha por sistema + registro, com o
  número de tentativas, o último resultado e o payload recebido).

### `GET /api/v1/integration/open-engines`

Lista enxuta das visitas abertas, para sistemas externos sincronizarem:

```json
{"available": true, "message": "", "engines": [
  {"caseId": 280, "engineSerial": "MT262600280", "currentStatus": "REPAIRED"},
  {"caseId": 282, "engineSerial": "MT262600282", "currentStatus": "NOK"}
]}
```

## Outras rotas

| Rota | Uso |
| --- | --- |
| `GET /` | painel |
| `GET /historico/` | histórico |
| `GET /entrar/`, `POST /sair/` | login e logout |
| `GET /healthz` | verificação de saúde (banco incluído), usada pelo Docker |
| `/admin/` | admin do Django (usuários, grupos e consulta dos registros) |
