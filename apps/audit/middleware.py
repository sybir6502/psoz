"""Zapamiętuje bieżącego użytkownika i adres IP na czas żądania, dla dziennika zdarzeń."""

import contextvars

_request = contextvars.ContextVar("psoz_audit_request", default=None)


def current_request():
    return _request.get()


def client_ip(request):
    if request is None:
        return None
    # Za reverse proxy (Caddy) adres klienta jest w X-Forwarded-For. Bierzemy ostatni wpis,
    # bo dopisał go nasz proxy; wcześniejsze mógł podać sam klient.
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    ip = forwarded.split(",")[-1].strip() if forwarded else request.META.get("REMOTE_ADDR")
    return ip or None


class AuditContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _request.set(request)
        try:
            return self.get_response(request)
        finally:
            _request.reset(token)
