from django.contrib.auth.backends import BaseBackend

from apps.catalog.models import Asset

from . import services
from .permissions import PERMISSION_CODES


class ScopedPermissionBackend(BaseBackend):
    """Pozwala pisać `user.has_perm("asset.view", obiekt)` w kodzie i szablonach.

    Obsługuje tylko kody PSOZ (np. „asset.view”); uprawnienia Django („app.akcja_model”)
    pozostają w ModelBackend i dotyczą wyłącznie panelu konfiguracji.
    """

    def authenticate(self, request, **kwargs):
        return None

    def has_perm(self, user_obj, perm, obj=None):
        if perm not in PERMISSION_CODES:
            return False
        if obj is not None and not isinstance(obj, Asset):
            return False
        return services.has_perm(user_obj, perm, obj)
