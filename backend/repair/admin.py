from django.contrib import admin

from .models import IntegrationMessage, LineSnapshot, RepairCase, RepairEvent, RepairOccurrence


class ReadOnlyAdmin(admin.ModelAdmin):
    """Dados de produção só mudam pelos comandos (regras + auditoria), nunca pelo admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class EventInline(admin.TabularInline):
    model = RepairEvent
    extra = 0
    can_delete = False
    fields = ("sequence_number", "event_type", "from_status", "to_status", "occurred_at", "actor_username", "comment")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class OccurrenceInline(admin.TabularInline):
    model = RepairOccurrence
    extra = 0
    can_delete = False
    fields = ("created_at", "origin", "description", "created_by", "source_system")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(RepairCase)
class RepairCaseAdmin(ReadOnlyAdmin):
    list_display = (
        "engine_serial",
        "visit_number",
        "current_status",
        "origin",
        "engine_type",
        "rework_count",
        "direct_run",
        "opened_at",
        "closed_at",
    )
    list_filter = ("current_status", "origin", "engine_type", "entry_mode", "direct_run")
    search_fields = ("engine_serial",)
    date_hierarchy = "opened_at"
    inlines = [OccurrenceInline, EventInline]


@admin.register(RepairEvent)
class RepairEventAdmin(ReadOnlyAdmin):
    list_display = (
        "case",
        "sequence_number",
        "event_type",
        "from_status",
        "to_status",
        "occurred_at",
        "actor_username",
        "source_system",
    )
    list_filter = ("event_type", "source_system")
    search_fields = ("case__engine_serial", "actor_username")


@admin.register(RepairOccurrence)
class RepairOccurrenceAdmin(ReadOnlyAdmin):
    list_display = ("case", "origin", "description", "created_by", "created_at")
    list_filter = ("origin",)
    search_fields = ("case__engine_serial", "description")


@admin.register(LineSnapshot)
class LineSnapshotAdmin(ReadOnlyAdmin):
    list_display = ("source", "read_at", "received_at")


@admin.register(IntegrationMessage)
class IntegrationMessageAdmin(ReadOnlyAdmin):
    list_display = ("source_system", "source_record_id", "action", "result_code", "attempts", "received_at", "case")
    list_filter = ("action", "result_code", "source_system")
    search_fields = ("source_record_id",)
