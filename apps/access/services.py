"""Jedno miejsce, w którym zapada decyzja „czy użytkownik może X na obiekcie Y”.

Każdy widok, API, wyszukiwarka, eksport i powiadomienie ma korzystać z tych funkcji,
a nie filtrować obiektów samodzielnie.
"""

from django.db.models import Q

from apps.catalog.models import Asset

from .models import RoleAssignment
from .permissions import GLOBAL_ONLY, expand

GLOBAL = "*"
_CACHE_ATTR = "_psoz_grants"


def _assignments_for(user):
    principal = Q(user=user)
    group_ids = list(user.directory_groups.values_list("pk", flat=True))
    if group_ids:
        principal |= Q(directory_group_id__in=group_ids)
    if user.company_id:
        principal |= Q(company_id=user.company_id)
    return RoleAssignment.objects.filter(principal).select_related("role", "scope")


def grants(user):
    """Słownik {kod_uprawnienia: zbiór ścieżek zakresów}; GLOBAL oznacza wszystkie obiekty.

    Wynik jest zapamiętywany na obiekcie użytkownika (czyli na czas jednego żądania).
    """
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return {}
    cached = getattr(user, _CACHE_ATTR, None)
    if cached is not None:
        return cached

    result = {}
    for assignment in _assignments_for(user):
        scope = GLOBAL if assignment.scope_id is None else assignment.scope.path
        for code in expand(assignment.role.permissions):
            result.setdefault(code, set()).add(scope)
    setattr(user, _CACHE_ATTR, result)
    return result


def clear_cache(user):
    if hasattr(user, _CACHE_ATTR):
        delattr(user, _CACHE_ATTR)


def has_perm(user, code, asset=None):
    """Czy użytkownik ma uprawnienie `code` na obiekcie `asset`.

    Bez obiektu: czy ma je gdziekolwiek (przydatne np. do pokazania przycisku w menu).
    Uprawnienia „tylko globalne” (np. konfiguracja) liczą się wyłącznie z roli bez zakresu.
    """
    if getattr(user, "is_superuser", False) and user.is_active:
        return True
    scopes = grants(user).get(code)
    if not scopes:
        return False
    if GLOBAL in scopes:
        return True
    if code in GLOBAL_ONLY:
        return False
    if asset is None:
        return True
    return any(asset.path.startswith(path) for path in scopes)


def has_global_perm(user, code):
    """Czy użytkownik ma uprawnienie na wszystkich obiektach (rola bez zakresu)."""
    if getattr(user, "is_superuser", False) and user.is_active:
        return True
    return GLOBAL in grants(user).get(code, set())


def assets_for(user, code, queryset=None):
    """Obiekty, na których użytkownik ma uprawnienie `code`."""
    queryset = Asset.objects.all() if queryset is None else queryset
    if getattr(user, "is_superuser", False) and user.is_active:
        return queryset
    scopes = grants(user).get(code)
    if not scopes:
        return queryset.none()
    if GLOBAL in scopes:
        return queryset
    return queryset.within_paths(_minimal_paths(scopes))


def visible_tree(user, code, queryset=None):
    """Obiekty dostępne plus ich przodkowie (do wyświetlenia ścieżki/drzewa).

    Przodek widoczny tylko „nawigacyjnie” nie daje uprawnień do niego samego:
    widoki muszą sprawdzać has_perm przed pokazaniem szczegółów.
    """
    accessible = assets_for(user, code, queryset)
    ancestor_ids = set()
    for path in accessible.values_list("path", flat=True):
        ancestor_ids.update(path.strip("/").split("/")[:-1])
    ancestors = Asset.objects.filter(pk__in=ancestor_ids)
    return accessible, ancestors


def _minimal_paths(paths):
    """Usuwa zakresy zawarte w innych (krótsze zapytanie SQL)."""
    result = []
    for path in sorted(paths, key=len):
        if not any(path.startswith(kept) for kept in result):
            result.append(path)
    return result


def users_with_role(role_code, asset):
    """Aktywni użytkownicy, którzy mają rolę `role_code` w zakresie obejmującym `asset`
    (bezpośrednio, przez grupę AD albo przez firmę)."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    covering = Q(scope__isnull=True)
    for ancestor_id in [*asset.ancestor_ids, asset.pk]:
        covering |= Q(scope_id=ancestor_id)
    assignments = RoleAssignment.objects.filter(covering, role__code=role_code)
    user_q = Q(pk__in=assignments.exclude(user=None).values("user"))
    user_q |= Q(directory_groups__in=assignments.exclude(directory_group=None).values("directory_group"))
    user_q |= Q(company__in=assignments.exclude(company=None).values("company"))
    return User.objects.filter(user_q, is_active=True).distinct()
