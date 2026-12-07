from apps.access import permissions as perms
from apps.access import services as access


def can_manage(user):
    """Decyzje o propozycjach podejmują osoby z uprawnieniem do konfiguracji."""
    return access.has_global_perm(user, perms.CONFIG_MANAGE)


def can_view(user, idea):
    """Pracownicy widzą wszystkie propozycje; firma zewnętrzna tylko swoje."""
    if not user.is_authenticated or not user.is_active:
        return False
    return not user.is_external or idea.author_id == user.pk or can_manage(user)


def can_edit(user, idea):
    """Autor może poprawić treść, dopóki nikt nie podjął decyzji."""
    return idea.author_id == user.pk and idea.status == idea.Status.NEW and idea.decided_at is None


def visible(user, queryset):
    if user.is_external and not can_manage(user):
        return queryset.filter(author=user)
    return queryset
