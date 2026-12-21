# Arquitetura

## Visão geral

```mermaid
flowchart LR
    subgraph Navegador
        UI["Painel e Histórico<br/>HTML + CSS + JavaScript puro"]
    end
    subgraph Backend["Backend Django (Python)"]
        API["API JSON v1<br/>views + permissões"]
        CMD["Comandos (escrita)<br/>transações + regras"]
        READ["Leituras<br/>named queries .sql"]
        PRED["Previsões<br/>funções puras"]
        AUTO["Chegada automática<br/>run_auto_arrival"]
    end
    DB[("SQLite (dev)<br/>PostgreSQL (prod)")]
    SIM["Simulador de linha<br/>Java 21"]
    CAT[/"catalog.json<br/>contracts.json"/]

    UI -- "fetch + CSRF" --> API
    SIM -- "Bearer token" --> API
    API --> CMD
    API --> READ
    READ --> PRED
    CMD --> DB
    READ --> DB
    AUTO --> READ
    AUTO --> CMD
    CAT -.-> PRED
    CAT -.-> READ
```

| Peça | Onde | Papel |
| --- | --- | --- |
| Telas | `backend/repair/templates`, `backend/repair/static` | Painel (KPIs, 3 colunas de cards, dock de detalhes, popups) e Histórico. Sem framework e sem etapa de build. |
| API JSON | `backend/repair/api.py`, `urls.py` | Leitura (GET), comandos do painel (POST com sessão + CSRF) e integração (POST/GET com token). |
| Comandos | `backend/repair/services/commands.py` | Lado de escrita: valida, abre transação, trava a visita, aplica a máquina de estados e grava o evento. |
| Leituras | `backend/repair/services/reads.py`, `history.py`, `exports.py` | Lado de consulta: executa as named queries e monta o JSON da tela e a planilha Excel. |
| Named queries | `backend/sql/queries/*.sql` + `repair/data/contracts.json` | Todo SELECT da aplicação em SQL puro, com contrato de parâmetros e colunas. |
| Previsões | `backend/repair/services/predictions.py` | Saída da linha, liberação para a sequência, textos e ações do card (sem I/O). |
| Telemetria | `backend/repair/services/telemetry.py` | Valida e guarda a última leitura da linha (takt, cronômetros e fila de sequenciamento). |
| Catálogo | `backend/repair/data/catalog.json` | Origens, tipos de motor, regras de previsão e janela útil; validado na carga. |
| Chegada automática | `backend/repair/services/auto_arrival.py` | Ciclo agendado que move NOK → EM REPARO quando a previsão vence. |
| Simulador | `line-simulator/` | Chão de fábrica fictício em Java: publica leituras e envia desvios pela API de integração. |

## Escrita: comandos

Cada ação de negócio é uma função (`start_repair`, `complete_repair`, `return_to_nok`, `confirm_ok`,
`direct_ok`, `add_occurrence`, `add_comment`, `register_deviation`, `open_external_case`). Todas seguem o
mesmo roteiro:

1. **Validação de entrada** (`services/checks.py`) — erro vira `VALIDATION_ERROR` sem tocar no banco.
2. **Uma transação** (`transaction.atomic`).
3. **Trava da visita** com `SELECT ... FOR UPDATE` e, logo depois, a **chave de idempotência**: um duplo
   clique simultâneo espera o primeiro terminar e recebe `DUPLICATE_COMMAND` em vez de erro.
4. **Concorrência otimista**: o `UPDATE` é condicional ao `row_version` lido (`WHERE row_version = ?`), o
   que funciona até no SQLite.
5. **Máquina de estados** + **evento de auditoria** com número de sequência por visita.
6. **Resultado padronizado** (`CommandResult`): nunca lança exceção para a tela; vira JSON em camelCase com
   o status HTTP coerente (200, 400, 404, 409, 503).

Corrida entre duas sessões que tentam abrir a mesma visita ao mesmo tempo esbarra no índice único do banco;
o comando repete uma vez e a segunda tentativa já enxerga a visita da outra sessão (o desvio entra como
ocorrência). Esses cenários têm testes com conexões paralelas reais no PostgreSQL
(`repair/tests/test_concurrency.py`).

## Leitura: named queries com contrato

Todo SELECT fica em um arquivo `.sql` (um por consulta), escrito em SQL portátil entre SQLite e PostgreSQL:

```sql
-- backend/sql/queries/open_queue.sql (trecho)
FROM repair_case c
WHERE c.closed_at IS NULL
  AND c.current_status = %(status)s
  AND (%(search)s = '' OR c.engine_serial LIKE '%%' || %(search)s || '%%')
  AND (%(engine_type)s = '' OR c.engine_type = %(engine_type)s)
  -- ... filtro de origem (da visita ou de qualquer ocorrência dela)
ORDER BY c.current_status_at ASC, c.id ASC
LIMIT %(page_size)s OFFSET %(offset)s;
```

O contrato de cada consulta (`repair/data/contracts.json`) declara os parâmetros e os tipos das colunas:

```json
"engine_ndr": {
  "description": "Última conclusão de reparo com Direct Run = Não em qualquer visita do motor.",
  "params": {"engine_serial": "str"},
  "maxRows": 1,
  "columns": {"OCCURRED_AT": "datetime", "VISIT_NUMBER": "int", "CASE_ID": "int"}
}
```

O executor (`services/queries.py`):

- recusa parâmetros desconhecidos ou faltando e tipos errados;
- expande listas (`IN (%(origins)s)`) em um placeholder por item e cria `<nome>_count`;
- adapta datas com fuso para o banco em uso e converte o resultado de volta para datetime com fuso;
- confere se as colunas devolvidas são exatamente as do contrato.

`python manage.py check_contracts` executa todas as consultas contra o banco e falha se algum contrato
divergir — roda no CI nos dois bancos.

## Telemetria da linha

No lugar das tags OPC do projeto original, o chão de fábrica publica um JSON em
`POST /api/v1/integration/line-snapshot`. A última leitura fica em uma linha da tabela `line_snapshot`.
As previsões usam essa leitura; leituras com mais de 75 s são tratadas como desatualizadas.

## Modelo de dados

```mermaid
erDiagram
    repair_case ||--o{ repair_event : "linha do tempo"
    repair_case ||--o{ repair_occurrence : "desvios"
    repair_case |o--o{ integration_message : "auditoria da integração"
    repair_case {
        bigint id PK
        varchar engine_serial "6 a 15 caracteres"
        int visit_number "único por motor"
        varchar current_status "NOK, IN_REPAIR, REPAIRED, OK"
        varchar entry_mode "LOCAL_NOK, AFTER_SALES, EXTERNAL_REPAIRED"
        varchar origin
        int rework_count
        bool direct_run "NULL = não informado"
        timestamptz line_exit_due_at "prazo congelado (TIMER)"
        bigint row_version "concorrência otimista"
        timestamptz closed_at "NULL = visita aberta"
    }
    repair_event {
        bigint id PK
        int sequence_number "único por visita"
        varchar event_type
        varchar from_status
        varchar to_status
        varchar actor_username
        bool direct_run "escolha desta conclusão"
        uuid idempotency_key "único"
    }
    repair_occurrence {
        bigint id PK
        varchar origin
        text description
        uuid idempotency_key "único"
    }
    integration_message {
        bigint id PK
        varchar source_system
        varchar source_record_id "único por sistema"
        int attempts
        varchar result_code
    }
    line_snapshot {
        bigint id PK
        timestamptz read_at
        jsonb payload "takt, cronômetros e fila"
    }
```

Regras garantidas pelo próprio banco (defesa em profundidade):

| Constraint | Garante |
| --- | --- |
| `ux_repair_case_open_engine` | uma visita aberta por motor (índice único parcial) |
| `ux_repair_case_engine_visit` | número de visita único por motor |
| `ck_repair_case_status`, `ck_repair_case_entry_mode` | só valores conhecidos |
| `ck_repair_case_closed_state` | aberta ⇔ NOK / EM REPARO / AGUARDANDO TESTE sem datas de encerramento; encerrada ⇔ OK com `closed_at` e `ok_at` |
| `ck_repair_case_serial_length`, `ck_repair_case_visit_number` | número de série entre 6 e 15 caracteres; visita ≥ 1 |
| `ux_repair_event_case_seq` | número de sequência único por visita (linha do tempo sem eventos duplicados) |
| `idempotency_key` único (eventos e ocorrências) | a mesma chave nunca grava duas vezes |
| `ux_integration_message_source` | uma mensagem por sistema + identificador de origem |

O DDL gerado a partir das migrações está em [`backend/sql/schema/postgresql.sql`](../backend/sql/schema/postgresql.sql)
e [`backend/sql/schema/sqlite.sql`](../backend/sql/schema/sqlite.sql).

## Interface

- **Sem framework e sem build**: `common.js` (cliente da API, relógio sincronizado com o servidor, modais
  com foco preso, toasts e construção segura do DOM só com `textContent`), `panel.js` e `history.js`.
- **Configuração inicial** vai em `<script type="application/json">` (`json_script`), então a página não tem
  nenhum script ou estilo inline e a CSP pode ser `'self'`.
- **Atualização automática** a cada 30 s (pausa com a aba oculta); contagens regressivas atualizadas a
  cada segundo no navegador a partir do `dueAt` calculado no servidor.
- **Filtros na URL** (`?search=&engineType=&origin=`) e link direto para um motor (`?case=ID`), usado pelo
  histórico.
- **Responsiva**: 3 colunas no desktop, 1 coluna no celular.

## Segurança

| Tema | Como |
| --- | --- |
| Autenticação | Sessão do Django; grupos Mecânicos e Supervisores com permissões próprias |
| CSRF | Obrigatório em todos os comandos do painel (cabeçalho `X-CSRFToken`); falha responde JSON 403 |
| Integração | Token Bearer comparado em tempo constante (`hmac.compare_digest`); sem token configurado a integração fica desligada (503) |
| Cabeçalhos | CSP restrita a `'self'`, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`, COOP |
| Cache | Respostas da API com `never_cache` |
| Privacidade | Com leitura pública ligada (`ERC_PUBLIC_READ`), visitantes anônimos veem o painel mas não os nomes de usuário nem os sistemas de origem |
| Excel | Textos que começam com `=`, `+`, `-` ou `@` são gravados como texto (sem fórmula) |
| Produção | `DJANGO_SECRET_KEY` obrigatória com `DEBUG=false`; cookies seguros, HSTS e redirecionamento HTTPS por variável de ambiente |

## Testes

| Arquivo | Cobre |
| --- | --- |
| `repair/tests/test_commands.py` | máquina de estados, idempotência, conflito, OK Direto, NDR, desvios, constraints do banco |
| `repair/tests/test_predictions.py` | janela útil, saída da linha, liberação, cards, telemetria |
| `repair/tests/test_queries.py` | contratos, filtros e tipos de todas as named queries |
| `repair/tests/test_reads.py` | KPIs, filas paginadas, dock, prévia de cadastro, histórico e Excel |
| `repair/tests/test_api.py` | páginas, permissões, CSRF, token de integração, cabeçalhos de segurança |
| `repair/tests/test_auto_arrival.py` | decisão da chegada automática e ciclo completo |
| `repair/tests/test_concurrency.py` | conexões paralelas reais (só PostgreSQL) |
| `repair/tests/test_management.py` | dados de demonstração, contratos e migrações em dia |
| `line-simulator/src/test/...` | UUID v5 igual ao Python, fila de sequenciamento, simulador e cliente HTTP (JUnit 5) |
