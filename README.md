# Engine Repair Control

**Painel de controle do reparo de motores de carro** em uma linha de montagem: acompanha cada motor reprovado
(NOK) desde o registro do desvio, passando pela mecânica e pelo teste, até a liberação (OK) — com previsões de
chegada, linha do tempo auditável, histórico e exportação para Excel.

É uma réplica de portfólio de uma tela industrial feita originalmente no **Ignition Perspective** (scripts em
Jython), reescrita do zero em **Python/Django + Java + JSON + SQL**. Todos os dados são fictícios.

![Painel principal](docs/screenshots/painel.png)

## Telas

| Detalhes do motor (dock) | Cadastro de motor NOK |
| --- | --- |
| ![Dock de detalhes com linha do tempo](docs/screenshots/dock-detalhes.png) | ![Cadastro de NOK com prévia do que vai acontecer](docs/screenshots/cadastro-nok.png) |

| Histórico com filtros e exportação | Celular |
| --- | --- |
| ![Histórico de visitas e eventos](docs/screenshots/historico.png) | <img src="docs/screenshots/celular.png" alt="Painel no celular" width="260"> |

## O que a tela faz

- **KPIs** de motores em NOK, em reparo, aguardando teste e liberados hoje.
- **Três colunas de cards** (NOK → EM REPARO → AGUARDANDO TESTE) com os desvios, o tempo no status e a
  **previsão** de cada motor: saída estimada da linha, liberação para a sequência ou retrabalho, com contagem
  regressiva.
- **Dock de detalhes** com dados da visita, ocorrências e linha do tempo completa (quem fez o quê e quando).
- **Ações** pelos popups: iniciar reparo, concluir reparo (com Direct Run), reprovar no teste, aprovar,
  **OK Direto** (exceção auditada, só supervisores), nova ocorrência e comentário.
- **Cadastro de NOK** com prévia: avisa antes de gravar se o desvio abre uma visita, entra como ocorrência
  ou devolve o motor para NOK; e alerta quando o motor tem **NDR permanente**.
- **Reparo externo**: motor que já chega reparado entra direto em AGUARDANDO TESTE.
- **Chegada automática à mecânica**: um agendador move NOK → EM REPARO quando a previsão vence.
- **Histórico** por visita ou por evento, com filtros e **exportação para Excel**.
- **Integração** com o chão de fábrica por API JSON com token — demonstrada por um **simulador de linha em Java**.
- Atualização automática, filtros na URL, link direto para um motor e layout responsivo.

## Do Ignition para Django + Java + JSON + SQL

| Ignition (original) | Esta versão |
| --- | --- |
| Views Perspective (JSON) | Templates Django + HTML, CSS e JavaScript puro |
| Scripts Jython 2.7 | Serviços Python 3 (Django 5.2) |
| Named Queries | Arquivos `.sql` + contratos em JSON, conferidos no CI |
| Stored procedures (SQL Server) | Comandos Python em transação + constraints no banco (PostgreSQL / SQLite) |
| Gateway Timer Script | Comando agendado `run_auto_arrival` |
| Tags OPC da linha | JSON publicado na API pelo simulador **Java 21** |

O mapeamento completo, incluindo as funções `system.*` do Ignition e o que melhorou na reescrita, está em
[docs/MIGRACAO_IGNITION.md](docs/MIGRACAO_IGNITION.md).

## Arquitetura

```mermaid
flowchart LR
    UI["Navegador<br/>painel e histórico"] -- "JSON + CSRF" --> DJ["Django<br/>API, comandos e leituras"]
    SIM["Simulador de linha<br/>Java 21"] -- "JSON + token" --> DJ
    SCH["Agendador<br/>chegada automática"] --> DJ
    DJ -- "named queries .sql" --> DB[("PostgreSQL<br/>ou SQLite")]
```

- **Escrita** em comandos transacionais com idempotência (`DUPLICATE_COMMAND` é sucesso), concorrência
  otimista (`rowVersion`) e evento de auditoria para cada ação.
- **Leitura** só por named queries em SQL portátil, com contrato de parâmetros e colunas.
- **Previsões** em funções puras, alimentadas pela última leitura da linha.

Mais detalhes em [docs/ARQUITETURA.md](docs/ARQUITETURA.md).

## Como rodar

### Com Docker (tudo junto)

Sobe PostgreSQL, a aplicação (com dados de demonstração), o agendador e o simulador Java:

```bash
cp .env.example .env
```

```bash
docker compose up --build
```

Abra <http://localhost:8000>. Antes de publicar em algum servidor, troque `DJANGO_SECRET_KEY`,
`ERC_INTEGRATION_TOKEN` e `POSTGRES_PASSWORD` no `.env`.

### Sem Docker (desenvolvimento, SQLite)

Requisitos: Python 3.11 ou mais novo. Na raiz do projeto:

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r backend/requirements.txt
```

```bash
cd backend
```

```bash
python manage.py migrate
```

```bash
python manage.py seed_demo
```

```bash
ERC_INTEGRATION_TOKEN=token-local python manage.py runserver
```

O `seed_demo` cria 30 dias de histórico fictício e os usuários de demonstração. Sem `DATABASE_URL`, o banco
é um SQLite em `backend/db.sqlite3`; para usar PostgreSQL, defina por exemplo
`DATABASE_URL=postgres://erc:senha@localhost:5432/erc`.

### Usuários de demonstração

| Usuário | Senha | Pode |
| --- | --- | --- |
| `mecanico` | `demo1234` | registrar desvios e movimentar motores |
| `supervisor` | `demo1234` | tudo do mecânico + **OK Direto** + admin do Django |

Sem login, o painel abre em modo leitura (sem nomes de usuários). Para exigir login também para ver, use
`ERC_PUBLIC_READ=false`.

### Simulador de linha (Java 21 + Maven)

Com o servidor rodando, em outro terminal na raiz do projeto:

```bash
cd line-simulator
```

```bash
mvn -q package
```

```bash
java -jar target/line-simulator.jar --base-url http://localhost:8000 --token token-local
```

A cada 5 s ele publica a leitura da linha (takt, cronômetros e fila de sequenciamento) e, de vez em
quando, um desvio de uma origem aleatória. Opções: `--interval`, `--deviation-rate`, `--seed`, `--once`,
`--dry-run` (mostra o JSON sem enviar) e `--help`.

### Chegada automática

```bash
python manage.py run_auto_arrival --loop --interval 60
```

Modo controlado por `ERC_AUTO_ARRIVAL_MODE` (`OFF`, `DRY_RUN` ou `ON`). Sem `--loop`, roda um ciclo só
(útil num cron).

## Testes e qualidade

Dentro de `backend/`, com o ambiente virtual ativo:

```bash
pip install -r requirements-dev.txt
```

```bash
python manage.py test
```

```bash
ruff check . && ruff format --check .
```

```bash
python manage.py check_contracts
```

Os testes de concorrência usam conexões paralelas reais e só rodam no PostgreSQL (para isso, instale
`requirements-postgres.txt` e defina `DATABASE_URL`). O simulador tem testes JUnit:

```bash
cd line-simulator && mvn -B verify
```

O CI no GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) roda lint, migrações,
contratos e testes em SQLite e PostgreSQL, além do build e dos testes do simulador.

## Configuração

Todas as variáveis estão comentadas em [.env.example](.env.example). As principais:

| Variável | Padrão | Para quê |
| --- | --- | --- |
| `DJANGO_DEBUG` | `true` | `false` em produção (exige `DJANGO_SECRET_KEY`) |
| `DJANGO_SECRET_KEY` | — | chave secreta do Django |
| `DATABASE_URL` | SQLite local | `postgres://usuario:senha@host:5432/banco` |
| `ERC_INTEGRATION_TOKEN` | vazio (integração desligada) | token Bearer do simulador e de outros sistemas |
| `ERC_PUBLIC_READ` | `true` | painel visível sem login (sem nomes de usuários) |
| `ERC_AUTO_ARRIVAL_MODE` | `ON` | `OFF`, `DRY_RUN` ou `ON` |
| `TIME_ZONE` | `America/Sao_Paulo` | fuso das telas e da janela útil |

Origens de desvio, tipos de motor, locais de reparo, regras de previsão e a janela útil ficam em
[`backend/repair/data/catalog.json`](backend/repair/data/catalog.json).

## Estrutura

```text
.
├── backend/                    Django (Python)
│   ├── config/                 settings, URLs, WSGI
│   ├── repair/
│   │   ├── services/           regras: comandos, leituras, previsões, histórico, exportação
│   │   ├── data/               catalog.json e contracts.json
│   │   ├── management/         seed_demo, run_auto_arrival, check_contracts
│   │   ├── templates/, static/ telas (HTML, CSS e JavaScript sem build)
│   │   └── tests/              testes automatizados
│   └── sql/
│       ├── queries/            named queries (.sql)
│       └── schema/             DDL gerado para PostgreSQL e SQLite
├── line-simulator/             simulador de linha (Java 21 + Maven)
├── docs/                       arquitetura, API, regras de negócio, migração e capturas de tela
├── docker-compose.yml          PostgreSQL + web + agendador + simulador
└── .github/workflows/ci.yml    integração contínua
```

## Documentação

- [Regras de negócio](docs/REGRAS_DE_NEGOCIO.md) — status, transições, NDR, OK Direto e previsões
- [Arquitetura](docs/ARQUITETURA.md) — camadas, modelo de dados, segurança e testes
- [API JSON](docs/API.md) — rotas, exemplos com `curl` e códigos de resultado
- [Migração do Ignition](docs/MIGRACAO_IGNITION.md) — de Jython/Perspective para Django, Java, JSON e SQL

## Aviso

Projeto de estudo e portfólio. Os nomes de origens, tipos de motor, números de série, defeitos e usuários
são inventados e não têm relação com nenhuma empresa.

## Licença

[MIT](LICENSE)
