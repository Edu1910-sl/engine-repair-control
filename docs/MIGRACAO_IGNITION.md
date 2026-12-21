# Do Ignition para Django, Java, JSON e SQL

A tela original foi construída no **Ignition Perspective 8.1**: views em JSON, scripts em **Jython 2.7**,
*Named Queries* e *stored procedures* no **SQL Server**, um *Gateway Timer Script* para a chegada automática e
**tags OPC** para ler a linha de montagem. Esta réplica mantém o propósito e as regras de negócio da tela, mas
foi reescrita do zero com tecnologias abertas — e com dados, nomes, origens e tipos de motor **fictícios**.

## Para onde foi cada parte

| No Ignition | Nesta réplica | Tecnologia |
| --- | --- | --- |
| Views Perspective (painel, card, dock, popups, histórico) | `backend/repair/templates` + `static/repair/js` | HTML, CSS e JavaScript puro |
| Bindings de propriedade com polling | `fetch` na API JSON a cada 30 s e após cada comando | JavaScript |
| Scripts Jython da *project library* | `backend/repair/services/*.py` | Python 3.13 + Django 5.2 |
| Named Queries | `backend/sql/queries/*.sql` + `repair/data/contracts.json` | SQL + JSON |
| *Stored procedures* de escrita | `services/commands.py` + constraints do banco | Python + SQL |
| Coluna `ROWVERSION` do SQL Server | `row_version` (BIGINT) incrementado em todo `UPDATE`, exposto no mesmo formato de 16 hex | SQL |
| Dicas de trava `UPDLOCK` | `select_for_update()` (`SELECT ... FOR UPDATE`) | Django ORM |
| *Gateway Timer Script* | `manage.py run_auto_arrival --loop` (serviço `scheduler` no Docker) | Python |
| Tags OPC da linha (takt, cronômetros, fila de sequenciamento) | `POST /api/v1/integration/line-snapshot` | JSON sobre HTTP |
| PLC / SCADA / sistemas de teste que geram desvios | `line-simulator/` publicando na API de integração | Java 21 |
| Ponte de integração com sistemas externos | `POST /api/v1/integration/deviations` + tabela `integration_message` | Python + SQL |
| Perfis de usuário do Ignition | grupos e permissões do Django (Mecânicos, Supervisores) | Django auth |
| Listas espalhadas em dropdowns, scripts e queries | `repair/data/catalog.json` (fonte única, validada na carga) | JSON |
| Exportação de dataset para Excel | `services/exports.py` | openpyxl |
| SQL Server | PostgreSQL 16 em produção, SQLite no desenvolvimento | SQL |

### Por que Java

O Jython roda sobre a JVM, e o Ignition fala com o chão de fábrica por drivers Java. Na réplica, o papel de
"mundo Java" ficou com quem de fato está do outro lado da fronteira: o **simulador de linha**
(`line-simulator/`), um programa Java 21 sem frameworks (só Jackson para JSON) que faz o papel do CLP/SCADA e
dos sistemas de teste — publica a leitura da linha e envia desvios pela mesma API que um sistema real usaria.
Ele também calcula as chaves de idempotência com UUID v5, com testes garantindo o mesmo resultado do Python.

## Funções `system.*` do Ignition e o equivalente

| Jython (Ignition) | Python (Django) / JavaScript |
| --- | --- |
| `system.db.runNamedQuery` / `runScalarQuery` | `queries.run("nome", **params)` / `queries.run_one(...)` |
| `system.db.beginTransaction` / `commitTransaction` / `rollbackTransaction` | `with transaction.atomic():` |
| `system.db.runUpdateQuery` / `runPrepQuery` | ORM (`QuerySet.update`, `Model.objects.create`) ou named query |
| `system.tag.readBlocking([...])` | `telemetry.latest_snapshot()` |
| `system.util.getGlobals()` (estado na memória do gateway) | colunas no banco: nada de negócio fica só em memória |
| `system.date.now` / `addSeconds` / `format` | `timezone.now()` / `timedelta` / `predictions.format_*` |
| `system.util.getLogger(nome)` | `logging.getLogger(nome)` |
| `system.util.jsonDecode` | `json.loads` / `JsonResponse` |
| `session.props.auth` (usuário e perfis) | `request.user` / `user.has_perm(...)` |
| `system.perspective.openPopup` / `closePopup` | `ERC.modal(...)` em `common.js` |
| `system.perspective.openDock` / `closeDock` | `openDock(id)` / `closeDock()` em `panel.js` |
| `system.perspective.sendMessage` | `refresh()` no `panel.js` depois de cada comando |
| `system.dataset.toExcel` | `exports.export_history` (openpyxl) |
| Timer do gateway com *fixed rate* | `run_auto_arrival --loop --interval 60` |

## Named Queries → arquivos `.sql` com contrato

No Ignition, cada Named Query guarda o SQL e a lista de parâmetros. Aqui, cada consulta é um arquivo `.sql`
versionado no Git, e o contrato vira JSON:

| Named Query | Réplica |
| --- | --- |
| Parâmetros tipados | `params` no `contracts.json` (`str`, `int`, `datetime?`, `list[str]`...) |
| `:parametro` | `%(parametro)s` (formato do driver Python, portável entre SQLite e PostgreSQL) |
| Parâmetro com lista de valores (filtros de origem e tipo) | expansão segura: um placeholder por item + `<nome>_count` |
| Tipos do dataset | `columns` no contrato, conferidas a cada execução |
| Teste manual no Designer | `python manage.py check_contracts` no CI, nos dois bancos |

A sintaxe específica do SQL Server ficou de fora: `TOP n` virou `LIMIT`, `SYSDATETIME()` virou parâmetro
vindo do Python (ex.: `today_start`, para o "agora" ser o mesmo em toda a tela), a concatenação usa `||` e o
tratamento de nulos e de formatação para exibição (`ISNULL`, datas em texto) passou para o Python.

## Regras mantidas

- Máquina de estados **NOK → EM REPARO → AGUARDANDO TESTE → OK**, com retorno para NOK (retrabalho + 1) e o
  **OK Direto** como exceção auditada.
- Uma visita aberta por motor; um novo desvio entra como ocorrência ou devolve a visita para NOK.
- **NDR permanente**: um "Não" de Direct Run em qualquer visita vale para todas as seguintes do motor.
- Concorrência otimista pelo token de versão (`CONCURRENCY_CONFLICT`) e idempotência por chave de comando
  (`DUPLICATE_COMMAND` é sucesso).
- Previsões dos cards: saída estimada da linha (estações × takt, cronômetro ou tempo fixo, contando só a
  janela útil 06:00–23:00), liberação para a sequência (posição na fila × takt) e retrabalho.
- Chegada automática à mecânica com modos `OFF`, `DRY_RUN` e `ON`.
- Filtros do histórico, exportação para Excel e leitura pública sem nomes de usuários.

Detalhes em [REGRAS_DE_NEGOCIO.md](REGRAS_DE_NEGOCIO.md).

## O que melhorou na reescrita

| Antes | Agora |
| --- | --- |
| O prazo das origens com cronômetro ficava na memória do gateway e se perdia ao reiniciar | o prazo é congelado no registro do NOK (`line_exit_due_at`) e sobrevive a reinícios |
| Um desvio em motor aguardando teste podia ficar pela metade (retornava para NOK sem gravar a ocorrência) e precisava de tratamento próprio | retorno + ocorrência em **uma única transação**, com chaves derivadas por passo |
| Listas de origens e tipos repetidas em dropdowns, scripts e queries | `catalog.json` como fonte única, validado na carga |
| SQL preso ao SQL Server | SQL portátil, testado em SQLite e PostgreSQL |
| Leitura da linha presa às tags do gateway | contrato JSON aberto: qualquer sistema publica a leitura com um token |

Também é novo nesta versão: 120+ testes automatizados em Python (incluindo concorrência real com conexões
paralelas no PostgreSQL), testes JUnit no simulador, lint com Ruff, CI no GitHub Actions e empacotamento
com Docker Compose.

## O que ficou de fora

- Dados, nomes, servidores, caminhos de tags, origens, tipos de motor e textos de defeito da empresa
  original: tudo aqui é fictício.
- Recursos específicos da plataforma Ignition (Designer, Vision, alarmes, histórico de tags), que não fazem
  parte do propósito da tela.
