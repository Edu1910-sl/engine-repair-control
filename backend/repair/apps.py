from django.apps import AppConfig


class RepairConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "repair"
    verbose_name = "Engine Repair Control"

    def ready(self) -> None:
        # Valida o catálogo JSON na subida: erro de configuração aparece cedo.
        from . import checks_registry  # noqa: F401
