"""Modelo de dados: visitas, eventos, ocorrências, telemetria e integrações.

As regras que o banco consegue garantir sozinho ficam como constraints SQL
(defesa em profundidade): uma visita aberta por motor, status válidos, estado
de encerramento consistente e chave de idempotência única por evento.
As regras de transição ficam em `repair.services.commands`.
"""

from __future__ import annotations

from django.db import models
from django.db.models import Q
from django.db.models.functions import Length
from django.utils import timezone

from . import constants as C

models.CharField.register_lookup(Length)


class RepairCase(models.Model):
    """Uma visita do motor à mecânica, do registro como NOK até a liberação (OK)."""

    engine_serial = models.CharField("nº de série", max_length=C.SERIAL_MAX_LENGTH)
    visit_number = models.PositiveIntegerField("visita")
    entry_mode = models.CharField(max_length=30, choices=C.ENTRY_MODE_CHOICES)
    current_status = models.CharField(max_length=20, choices=C.STATUS_CHOICES)
    current_status_at = models.DateTimeField()
    engine_type = models.CharField("tipo", max_length=C.SHORT_TEXT_MAX_LENGTH, null=True, blank=True)
    origin = models.CharField("origem", max_length=C.SHORT_TEXT_MAX_LENGTH)
    opened_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)
    first_repaired_at = models.DateTimeField(null=True, blank=True)
    last_repaired_at = models.DateTimeField(null=True, blank=True)
    ok_at = models.DateTimeField(null=True, blank=True)
    rework_count = models.PositiveIntegerField(default=0)
    # Último Direct Run informado na conclusão do reparo (None = ainda não informado).
    direct_run = models.BooleanField(null=True, blank=True)
    # Prazo de saída da linha congelado no registro (origens com cronômetro).
    # No projeto original ficava em memória do gateway e se perdia ao reiniciar.
    line_exit_due_at = models.DateTimeField(null=True, blank=True)
    line_time_left_seconds = models.PositiveIntegerField(null=True, blank=True)
    created_by = models.CharField(max_length=100)
    created_at = models.DateTimeField(default=timezone.now)
    updated_by = models.CharField(max_length=100)
    updated_at = models.DateTimeField(default=timezone.now)
    # Controle de concorrência otimista: muda a cada alteração de estado da visita.
    row_version = models.PositiveBigIntegerField(default=1)

    class Meta:
        db_table = "repair_case"
        ordering = ["-opened_at"]
        permissions = [
            ("operate_panel", "Pode registrar desvios e movimentar motores no painel"),
            ("direct_ok", "Pode liberar OK direto (exceção auditada)"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["engine_serial"],
                condition=Q(closed_at__isnull=True),
                name="ux_repair_case_open_engine",
            ),
            models.UniqueConstraint(fields=["engine_serial", "visit_number"], name="ux_repair_case_engine_visit"),
            models.CheckConstraint(condition=Q(current_status__in=C.STATUSES), name="ck_repair_case_status"),
            models.CheckConstraint(condition=Q(entry_mode__in=C.ENTRY_MODES), name="ck_repair_case_entry_mode"),
            models.CheckConstraint(
                condition=(
                    Q(current_status__in=C.OPEN_STATUSES, closed_at__isnull=True, ok_at__isnull=True)
                    | Q(current_status=C.OK, closed_at__isnull=False, ok_at__isnull=False)
                ),
                name="ck_repair_case_closed_state",
            ),
            models.CheckConstraint(
                condition=Q(
                    engine_serial__length__gte=C.SERIAL_MIN_LENGTH,
                    engine_serial__length__lte=C.SERIAL_MAX_LENGTH,
                ),
                name="ck_repair_case_serial_length",
            ),
            models.CheckConstraint(condition=Q(visit_number__gte=1), name="ck_repair_case_visit_number"),
        ]
        indexes = [
            models.Index(fields=["current_status", "current_status_at"], name="ix_repair_case_queue"),
            models.Index(fields=["ok_at"], name="ix_repair_case_ok_at"),
            models.Index(fields=["opened_at"], name="ix_repair_case_opened_at"),
        ]

    def __str__(self) -> str:
        return f"{self.engine_serial} · visita {self.visit_number} · {self.current_status}"

    @property
    def is_open(self) -> bool:
        return self.closed_at is None

    @property
    def row_version_token(self) -> str:
        return format_row_version(self.row_version)


def format_row_version(value: int | None) -> str | None:
    """Token público de concorrência: 16 caracteres hexadecimais maiúsculos."""
    if value is None:
        return None
    return f"{int(value):016X}"


class RepairEvent(models.Model):
    """Linha do tempo auditável: toda ação gera um evento com usuário, data e chave."""

    case = models.ForeignKey(RepairCase, on_delete=models.PROTECT, related_name="events")
    sequence_number = models.PositiveIntegerField()
    event_type = models.CharField(max_length=60, choices=C.EVENT_TYPE_CHOICES)
    from_status = models.CharField(max_length=20, null=True, blank=True)
    to_status = models.CharField(max_length=20, null=True, blank=True)
    occurred_at = models.DateTimeField(default=timezone.now)
    actor_username = models.CharField(max_length=100)
    origin = models.CharField(max_length=C.SHORT_TEXT_MAX_LENGTH, null=True, blank=True)
    reason_code = models.CharField(max_length=60, null=True, blank=True)
    comment = models.TextField(null=True, blank=True)
    repair_description = models.TextField(null=True, blank=True)
    repair_location = models.CharField(max_length=C.SHORT_TEXT_MAX_LENGTH, null=True, blank=True)
    # Direct Run escolhido NESTA conclusão de reparo (histórico por conclusão).
    direct_run = models.BooleanField(null=True, blank=True)
    source_system = models.CharField(max_length=60)
    source_record_id = models.CharField(max_length=100, null=True, blank=True)
    idempotency_key = models.UUIDField(unique=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "repair_event"
        ordering = ["case_id", "sequence_number"]
        constraints = [
            models.UniqueConstraint(fields=["case", "sequence_number"], name="ux_repair_event_case_seq"),
        ]
        indexes = [
            models.Index(fields=["occurred_at"], name="ix_repair_event_occurred_at"),
            models.Index(fields=["event_type", "occurred_at"], name="ix_repair_event_type_at"),
        ]

    def __str__(self) -> str:
        return f"#{self.sequence_number} {self.event_type} ({self.case_id})"


class RepairOccurrence(models.Model):
    """Desvio registrado na visita. Cada ocorrência guarda a própria origem."""

    case = models.ForeignKey(RepairCase, on_delete=models.PROTECT, related_name="occurrences")
    origin = models.CharField(max_length=C.SHORT_TEXT_MAX_LENGTH)
    description = models.TextField()
    source_system = models.CharField(max_length=60)
    source_record_id = models.CharField(max_length=100, null=True, blank=True)
    created_by = models.CharField(max_length=100)
    created_at = models.DateTimeField(default=timezone.now)
    idempotency_key = models.UUIDField(unique=True)

    class Meta:
        db_table = "repair_occurrence"
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["case", "created_at"], name="ix_repair_occurrence_case")]

    def __str__(self) -> str:
        return f"{self.origin}: {self.description[:40]}"


class LineSnapshot(models.Model):
    """Última leitura da linha (takt, cronômetros e fila de sequenciamento).

    Substitui a leitura de tags OPC do projeto original: quem publica é o
    simulador Java (ou qualquer sistema de chão de fábrica) via API JSON.
    """

    source = models.CharField(max_length=60)
    read_at = models.DateTimeField()
    received_at = models.DateTimeField(default=timezone.now)
    payload = models.JSONField(default=dict)

    class Meta:
        db_table = "line_snapshot"

    def __str__(self) -> str:
        return f"{self.source} @ {self.read_at:%d/%m %H:%M:%S}"


class IntegrationMessage(models.Model):
    """Auditoria de cada desvio recebido de sistemas externos (antiga 'ponte')."""

    source_system = models.CharField(max_length=60)
    source_record_id = models.CharField(max_length=100)
    received_at = models.DateTimeField(default=timezone.now)
    last_attempt_at = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveIntegerField(default=1)
    action = models.CharField(max_length=30)
    result_code = models.CharField(max_length=40)
    message = models.CharField(max_length=400, null=True, blank=True)
    case = models.ForeignKey(RepairCase, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    payload = models.JSONField(default=dict)

    class Meta:
        db_table = "integration_message"
        ordering = ["-received_at"]
        constraints = [
            models.UniqueConstraint(fields=["source_system", "source_record_id"], name="ux_integration_message_source"),
        ]

    def __str__(self) -> str:
        return f"{self.source_system}/{self.source_record_id} -> {self.action}"
