from django.conf import settings

from .catalog import get_catalog


def app_context(request):
    """Dados comuns a todas as páginas (cabeçalho e dica do modo demonstração)."""
    plant = get_catalog().plant
    return {
        "erc_plant_subtitle": plant.get("headerSubtitle", ""),
        "erc_public_read": settings.ERC_PUBLIC_READ,
        "erc_demo_hint": (
            "Demonstração: entre como mecanico ou supervisor (senha definida em ERC_DEMO_PASSWORD, padrão demo1234)."
            if settings.ERC_DEMO_MODE
            else ""
        ),
    }
