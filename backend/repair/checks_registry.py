"""Django system check: o catálogo JSON precisa carregar sem erro."""

from django.core import checks
from django.core.exceptions import ImproperlyConfigured


@checks.register()
def catalog_is_valid(app_configs, **kwargs):
    from .catalog import get_catalog

    try:
        get_catalog()
    except ImproperlyConfigured as error:
        return [checks.Error(str(error), id="repair.E001")]
    return []
