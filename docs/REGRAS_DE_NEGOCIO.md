# Regras de negócio

Tudo o que está descrito aqui é garantido no backend (`backend/repair/services/commands.py`), com
reforço no banco (constraints SQL) e coberto por testes automatizados. A tela só decide quais botões
mostrar; quem aceita ou recusa uma ação é sempre o comando.

## Conceitos

| Termo | Significado |
| --- | --- |
| **Motor** | Identificado pelo número de série (6 a 15 letras/números, sem acento). |
| **Visita** | Uma passagem do motor pela mecânica, do registro como NOK até a liberação (OK). Um motor pode ter várias visitas ao longo da vida. |
| **Ocorrência / desvio** | Defeito registrado na visita, sempre com a **origem** (onde foi detectado). Uma visita pode ter vários desvios de origens diferentes. |
| **Evento** | Registro de auditoria de toda ação: quem, quando, de qual status para qual, motivo, comentário e sistema de origem. Eventos nunca são apagados. |
| **Retrabalho** | Motor que já foi reparado, reprovou no teste (ou recebeu novo desvio) e voltou para NOK. |
| **Direct Run (DR/NDR)** | Informado na conclusão do reparo: o motor pode seguir direto (Sim/DR) ou não (Não/NDR). |

## Máquina de estados

```mermaid
stateDiagram-v2
    direction LR
    [*] --> NOK: desvio registrado
    [*] --> REPAIRED: reparo externo
    NOK --> IN_REPAIR: iniciar reparo ou chegada automática
    IN_REPAIR --> REPAIRED: concluir reparo com Direct Run
    REPAIRED --> OK: teste aprovado
    REPAIRED --> NOK: reprovado ou novo desvio, retrabalho +1
    NOK --> OK: OK Direto, exceção auditada
    OK --> [*]
```

| Status | Na tela | Coluna |
| --- | --- | --- |
| `NOK` | NOK | MOTORES NOK — aguardando chegada à mecânica |
| `IN_REPAIR` | EM REPARO | MOTORES EM REPARO — prioridade para liberação à sequência |
| `REPAIRED` | AGUARDANDO TESTE | MOTORES REPARADOS — reparo concluído, aguardando teste |
| `OK` | OK | Visita encerrada (lista "Motores OK" do dia e histórico) |

Qualquer outra transição é recusada com `INVALID_TRANSITION`.

## Regras

1. **Uma visita aberta por motor.** Garantido por índice único parcial no banco
   (`engine_serial` onde `closed_at IS NULL`). Cadastrar um desvio para um motor que já está na
   mecânica não abre outra visita: o desvio entra na visita existente (ver regra 6).
2. **Toda ação gera um evento** com usuário, data/hora, status de/para, motivo e sistema de origem
   (`WEB_PANEL`, `AUTO_ARRIVAL`, `LINE_SIMULATOR`...). Anônimos veem a linha do tempo sem nomes de usuário.
3. **Concorrência otimista.** Cada visita tem um `rowVersion` (16 caracteres hexadecimais) que muda a
   cada mudança de status. Se dois mecânicos agirem sobre o mesmo motor ao mesmo tempo, o segundo
   recebe `CONCURRENCY_CONFLICT` e a tela recarrega o card — nada é sobrescrito em silêncio.
4. **Idempotência.** Todo comando leva uma chave (UUID). Repetir a mesma chave (duplo clique, resposta
   perdida na rede, reenvio da integração) devolve `DUPLICATE_COMMAND` com sucesso, sem gravar de novo.
   A mesma chave usada em outra visita é recusada.
5. **Concluir reparo** exige a descrição do reparo e a escolha de Direct Run (Sim ou Não).
6. **Registrar desvio** (painel ou integração) decide sozinho o que fazer, numa única transação:

   | Situação do motor | Resultado (`action`) |
   | --- | --- |
   | Sem visita aberta | `OPENED` — abre visita NOK |
   | NOK ou EM REPARO | `OCCURRENCE_ADDED` — novo desvio na visita, status não muda |
   | AGUARDANDO TESTE | `RETURNED_TO_NOK` — volta para NOK (retrabalho + 1) e recebe o desvio |

   A tela mostra essa prévia enquanto o número de série é digitado.
7. **Teste reprovado** (AGUARDANDO TESTE → NOK) exige o motivo e soma 1 ao retrabalho.
8. **OK Direto** (NOK → OK sem passar pelo reparo) é uma exceção auditada:
   - só depois de pelo menos um retrabalho;
   - justificativa obrigatória com no mínimo 10 caracteres;
   - permissão específica `repair.direct_ok` (grupo Supervisores).
9. **NDR permanente.** Se o motor já recebeu Direct Run = Não em qualquer visita, o Direct Run dele fica
   travado em Não. Se alguém escolher Sim, o sistema grava Não e avisa (`ndrKept: true`).
10. **Ocorrências** só podem ser adicionadas com o motor em NOK ou EM REPARO. **Comentários** valem em
    qualquer status enquanto a visita estiver aberta. Nenhum dos dois muda o `rowVersion`.
11. **Reparo externo**: motor reparado fora da mecânica entra direto como AGUARDANDO TESTE, com a descrição
    e o local do reparo.
12. **Visita encerrada é imutável**: qualquer comando sobre ela devolve `CASE_CLOSED`.

## Cards

- Mostram o desvio mais recente **de cada origem**, com a origem da visita primeiro; no máximo 3 linhas e
  um "+N" quando há mais.
- Depois de um retrabalho, NOK/EM REPARO mostram só os desvios que entraram depois da última conclusão de
  reparo (o dock continua mostrando todos).
- Ordem das colunas: quem está há mais tempo no status aparece primeiro; 50 motores por página.

## Previsões

As previsões são funções puras (`backend/repair/services/predictions.py`), iguais no card e no dock.

### Saída estimada da linha (motores NOK)

Quando o motor reprovado sai da linha de montagem e chega à mecânica. O modo vem do catálogo de cada origem:

| Modo | Cálculo | Origens no catálogo de exemplo |
| --- | --- | --- |
| `STATIONS` | takt da linha × estações até a saída, contado da abertura da visita, só dentro da janela útil (06:00–23:00) | QG1 (18 estações), QG2 (9) |
| `TIMER` | prazo congelado no registro = tempo restante do ciclo da linha + folga | MONTAGEM FINAL (+2 min) |
| `FIXED` | tempo fixo desde a abertura, na janela útil | testes, auditoria, pós-venda |
| `NONE` | sem previsão | MANUAL |

O prazo do modo `TIMER` é gravado na visita (`line_exit_due_at`) no momento do registro, então não se perde
se o servidor reiniciar. Leituras da linha com mais de 75 s, ou desvios detectados há mais de 5 min, não geram
prazo (melhor "sem previsão" do que um prazo falso).

### Liberação para a sequência (EM REPARO, ou NOK/AGUARDANDO TESTE retido na mecânica)

O motor precisa voltar antes que a sua vaga na fila de sequenciamento chegue à posição alvo (30):

```text
motores até o alvo = posição na fila − 30
tempo = ciclo restante (0..takt) + (motores − 1) × takt        (takt padrão: 150 s)
posição ≤ 30  →  "Prazo atingido"
```

Se a leitura da fila estiver velha (> 75 s), o motor não estiver na fila ou aparecer repetido, o card mostra
"Previsão indisponível" com o motivo.

### Retrabalho

NOK que voltou do teste não tem previsão de linha: o card mostra "RETRABALHO — Retorno após teste/reparo".

## Chegada automática à mecânica

Um processo agendado (`python manage.py run_auto_arrival --loop`, serviço `scheduler` do docker-compose) move
NOK → EM REPARO os motores cuja previsão de saída da linha já venceu. Regras:

- só motores NOK, sem retrabalho, que não vieram de reparo externo e cuja origem tem cronômetro;
- ignora motores retidos na fila de sequenciamento e visitas abertas antes de `ERC_AUTO_ARRIVAL_SINCE`;
- lê todas as páginas antes de gravar, move no máximo 25 por ciclo e usa uma chave derivada da visita
  (dois processos ao mesmo tempo nunca movem o mesmo motor duas vezes);
- modos `OFF`, `DRY_RUN` (só registra no log) e `ON`.

## Permissões

| Perfil | Pode |
| --- | --- |
| Anônimo | Ver painel e histórico (se `ERC_PUBLIC_READ=true`), sem nomes de usuário |
| Mecânicos (`repair.operate_panel`) | Registrar desvios, reparo externo, iniciar/concluir reparo, aprovar/reprovar teste, ocorrências e comentários |
| Supervisores (`+ repair.direct_ok`) | Tudo acima + OK Direto + consulta dos registros no admin do Django (somente leitura) |
| Integração (token Bearer) | Publicar leituras da linha, enviar desvios e consultar motores abertos |
