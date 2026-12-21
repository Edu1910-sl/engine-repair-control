"""Valores fixos do domínio. Nenhuma lógica aqui - só dados.

Equivale ao módulo de constantes do projeto Ignition original, já com os nomes
genéricos desta réplica (motor de carro identificado pelo número de série).
"""

# --- Status da visita -------------------------------------------------------
NOK = "NOK"
IN_REPAIR = "IN_REPAIR"
REPAIRED = "REPAIRED"
OK = "OK"

STATUSES = (NOK, IN_REPAIR, REPAIRED, OK)
OPEN_STATUSES = (NOK, IN_REPAIR, REPAIRED)
STATUS_CHOICES = [(NOK, "NOK"), (IN_REPAIR, "Em reparo"), (REPAIRED, "Aguardando teste"), (OK, "OK")]
STATUS_DISPLAY = {NOK: "NOK", IN_REPAIR: "EM REPARO", REPAIRED: "AGUARDANDO TESTE", OK: "OK"}

# --- Modo de entrada da visita ---------------------------------------------
ENTRY_LOCAL_NOK = "LOCAL_NOK"  # desvio detectado na linha ou cadastro manual
ENTRY_AFTER_SALES = "AFTER_SALES"  # motor devolvido pelo pós-venda
ENTRY_EXTERNAL_REPAIRED = "EXTERNAL_REPAIRED"  # já chega reparado de fora da mecânica

ENTRY_MODES = (ENTRY_LOCAL_NOK, ENTRY_AFTER_SALES, ENTRY_EXTERNAL_REPAIRED)
ENTRY_MODE_CHOICES = [
    (ENTRY_LOCAL_NOK, "Desvio local"),
    (ENTRY_AFTER_SALES, "Pós-venda"),
    (ENTRY_EXTERNAL_REPAIRED, "Reparo externo"),
]
ENTRY_MODE_DISPLAY = dict(ENTRY_MODE_CHOICES)

# --- Eventos (linha do tempo / auditoria) -----------------------------------
EVENT_CASE_OPENED = "CASE_OPENED_NOK"
EVENT_EXTERNAL_REPAIR = "EXTERNAL_REPAIR_REGISTERED"
EVENT_REPAIR_STARTED = "REPAIR_STARTED"
EVENT_REPAIR_COMPLETED = "REPAIR_COMPLETED"
EVENT_TEST_FAILED = "TEST_FAILED_RETURNED_TO_NOK"
EVENT_TEST_APPROVED = "TEST_APPROVED_OK"
EVENT_DIRECT_OK = "DIRECT_OK"
EVENT_OCCURRENCE_ADDED = "OCCURRENCE_ADDED"
EVENT_COMMENT_ADDED = "COMMENT_ADDED"

EVENT_DISPLAY = {
    EVENT_CASE_OPENED: "Visita aberta (NOK)",
    EVENT_EXTERNAL_REPAIR: "Reparo externo registrado",
    EVENT_REPAIR_STARTED: "Reparo iniciado",
    EVENT_REPAIR_COMPLETED: "Reparo concluído",
    EVENT_TEST_FAILED: "Teste reprovado · retorno para NOK",
    EVENT_TEST_APPROVED: "Teste aprovado · OK",
    EVENT_DIRECT_OK: "OK direto (exceção)",
    EVENT_OCCURRENCE_ADDED: "Ocorrência adicionada",
    EVENT_COMMENT_ADDED: "Comentário",
}
EVENT_TYPE_CHOICES = list(EVENT_DISPLAY.items())

# --- Reason codes gravados no evento ----------------------------------------
REASON_NEW_VISIT = "NEW_REPAIR_VISIT"
REASON_EXTERNAL_ENTRY = "EXTERNAL_REPAIR_ENTRY"
REASON_REPAIR_STARTED = "REPAIR_STARTED"
REASON_DIRECT_OK = "DIRECT_OK_EXCEPTION"  # único reason code que habilita NOK -> OK
REASON_NEW_OCCURRENCE = "NEW_OCCURRENCE_SAME_VISIT"
REASON_NEW_DEVIATION_RETURN = "NEW_DEVIATION_RETURN"

# --- Máquina de estados -----------------------------------------------------
# (de, para) -> evento. NOK -> OK só vale com REASON_DIRECT_OK (ver commands.direct_ok).
TRANSITIONS = {
    (NOK, IN_REPAIR): EVENT_REPAIR_STARTED,
    (IN_REPAIR, REPAIRED): EVENT_REPAIR_COMPLETED,
    (REPAIRED, NOK): EVENT_TEST_FAILED,
    (REPAIRED, OK): EVENT_TEST_APPROVED,
    (NOK, OK): EVENT_DIRECT_OK,
}

# --- Códigos de resultado dos comandos --------------------------------------
RESULT_OK = "OK"
RESULT_DUPLICATE = "DUPLICATE_COMMAND"
RESULT_VALIDATION = "VALIDATION_ERROR"
RESULT_OPEN_CASE_EXISTS = "OPEN_CASE_EXISTS"
RESULT_CASE_NOT_FOUND = "CASE_NOT_FOUND"
RESULT_CASE_CLOSED = "CASE_CLOSED"
RESULT_CONFLICT = "CONCURRENCY_CONFLICT"
RESULT_INVALID_TRANSITION = "INVALID_TRANSITION"
RESULT_NOT_ALLOWED = "TRANSITION_NOT_ALLOWED"
RESULT_OCCURRENCE_NOT_ALLOWED = "OCCURRENCE_NOT_ALLOWED"
RESULT_DATABASE_ERROR = "DATABASE_ERROR"

# --- Ações do registro de desvio (register_deviation) -----------------------
ACTION_OPENED = "OPENED"
ACTION_OCCURRENCE_ADDED = "OCCURRENCE_ADDED"
ACTION_RETURNED_TO_NOK = "RETURNED_TO_NOK"

# --- Limites de entrada -----------------------------------------------------
SERIAL_MIN_LENGTH = 6
SERIAL_MAX_LENGTH = 15
TEXT_MAX_LENGTH = 1000
SHORT_TEXT_MAX_LENGTH = 50
DIRECT_OK_MIN_JUSTIFICATION = 10
PAGE_SIZE = 50
CARD_MAX_DEVIATION_LINES = 3
HISTORY_MAX_ROWS = 5000

# --- Origem dos comandos (coluna source_system) -----------------------------
SOURCE_WEB_PANEL = "WEB_PANEL"
SOURCE_AUTO_ARRIVAL = "AUTO_ARRIVAL"
SOURCE_DEMO_SEED = "DEMO_SEED"
SOURCE_INTEGRATION_DEFAULT = "LINE_INTEGRATION"

ACTOR_AUTO_ARRIVAL = "sistema.chegada_automatica"
ACTOR_INTEGRATION_DEFAULT = "integracao.linha"

# --- Texto padrão -----------------------------------------------------------
GENERIC_ERROR_MESSAGE = "Não foi possível gravar. Tente novamente ou reabra o caso para atualizar os dados."
UNAVAILABLE = "—"
NO_CONNECTION_TEXT = "SEM CONEXÃO COM O BANCO"
