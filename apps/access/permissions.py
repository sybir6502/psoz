"""Katalog uprawnień PSOZ.

Uprawnienie nadaje się przez rolę w zakresie (węzeł drzewa obiektów albo globalnie).
Kody są stałe w kodzie programu; role (zestawy kodów) konfiguruje administrator.
"""

ASSET_VIEW = "asset.view"
ASSET_EDIT = "asset.edit"
ASSET_CREATE = "asset.create"
ASSET_DELETE = "asset.delete"
TICKET_VIEW = "ticket.view"
TICKET_CREATE = "ticket.create"
TICKET_HANDLE = "ticket.handle"
TICKET_APPROVE = "ticket.approve"
INTERNAL_VIEW = "internal.view"
DOCUMENTS_LINK = "documents.link"
# Konfiguracja (typy obiektów, workflow, import). Działa tylko jako rola globalna.
CONFIG_MANAGE = "config.manage"

PERMISSIONS = [
    (ASSET_VIEW, "Obiekty: podgląd"),
    (ASSET_EDIT, "Obiekty: edycja"),
    (ASSET_CREATE, "Obiekty: dodawanie podobiektów"),
    (ASSET_DELETE, "Obiekty: usuwanie"),
    (TICKET_VIEW, "Zgłoszenia: podgląd"),
    (TICKET_CREATE, "Zgłoszenia: tworzenie"),
    (TICKET_HANDLE, "Zgłoszenia: obsługa"),
    (TICKET_APPROVE, "Zgłoszenia: zatwierdzanie"),
    (INTERNAL_VIEW, "Wpisy wewnętrzne: podgląd"),
    (DOCUMENTS_LINK, "Dokumenty Paperless: wyszukiwanie i podpinanie"),
    (CONFIG_MANAGE, "Konfiguracja systemu (tylko rola globalna)"),
]
GLOBAL_ONLY = {CONFIG_MANAGE}
PERMISSION_CODES = {code for code, _ in PERMISSIONS}
PERMISSION_LABELS = dict(PERMISSIONS)

# Każde uprawnienie obiektowe zakłada możliwość oglądania obiektu.
IMPLIES = {
    ASSET_EDIT: {ASSET_VIEW},
    ASSET_CREATE: {ASSET_VIEW},
    ASSET_DELETE: {ASSET_VIEW},
    TICKET_HANDLE: {TICKET_VIEW},
    TICKET_APPROVE: {TICKET_VIEW},
    TICKET_CREATE: {ASSET_VIEW},
    DOCUMENTS_LINK: {ASSET_VIEW},
}


def expand(codes):
    result = set(codes)
    for code in codes:
        result |= IMPLIES.get(code, set())
    return result
