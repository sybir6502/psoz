from . import permissions as perms
from . import services


def navigation(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {"can_configure": services.has_global_perm(user, perms.CONFIG_MANAGE)}
