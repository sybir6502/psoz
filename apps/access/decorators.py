from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from . import permissions as perms
from . import services


def config_required(view):
    """Widok konfiguracji: wymaga globalnej roli z uprawnieniem config.manage."""

    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not services.has_global_perm(request.user, perms.CONFIG_MANAGE):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapper
