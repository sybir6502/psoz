"""Logowanie jednym kliknięciem kontem Windows (Kerberos/SPNEGO) przez zaufany serwer pośredniczący.

PSOZ sam nie rozmawia z Kerberosem. Robi to serwer pośredniczący (np. Apache z mod_auth_gssapi
albo IIS), który obsługuje WYŁĄCZNIE adres /logowanie/sso/ i przekazuje do PSOZ nagłówek
z potwierdzoną nazwą użytkownika (np. X-Remote-User: jan.kowalski@FIRMA.LOCAL).

Bezpieczeństwo (koniecznie):
- nagłówek przyjmujemy tylko od adresów z PSOZ_SSO_TRUSTED_PROXIES (bezpośredni nadawca żądania);
- serwer brzegowy (Caddy) musi usuwać ten nagłówek z żądań przeglądarek.
Inaczej każdy mógłby wpisać sobie nagłówek i zalogować się jako dowolna osoba.
"""

import ipaddress
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.backends import BaseBackend
from django.http import Http404
from django.shortcuts import redirect, resolve_url
from django.utils.http import url_has_allowed_host_and_scheme

from . import ldap
from .models import User

logger = logging.getLogger(__name__)


def enabled():
    return bool(settings.PSOZ_SSO_HEADER and settings.PSOZ_SSO_TRUSTED_PROXIES)


def _trusted(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    for entry in settings.PSOZ_SSO_TRUSTED_PROXIES:
        try:
            if ip in ipaddress.ip_network(entry.strip(), strict=False):
                return True
        except ValueError:
            continue
    return False


def remote_user(request):
    """Nazwa użytkownika z nagłówka – tylko od zaufanego serwera pośredniczącego."""
    if not enabled():
        return None
    if not _trusted(request.META.get("REMOTE_ADDR", "")):
        logger.warning("SSO: nagłówek od niezaufanego adresu %s", request.META.get("REMOTE_ADDR"))
        return None
    key = "HTTP_" + settings.PSOZ_SSO_HEADER.upper().replace("-", "_")
    value = request.META.get(key, "").strip()
    realm = settings.PSOZ_SSO_REALM.strip().upper()
    if realm and "@" in value and value.rsplit("@", 1)[1].upper() != realm:
        logger.warning("SSO: obca domena Kerberos %r", value)
        return None
    return value or None


class SSOBackend(BaseBackend):
    """Uwierzytelnia tożsamość potwierdzoną przez serwer pośredniczący. Tylko konta z AD –
    konta lokalne (np. awaryjny administrator) zawsze logują się hasłem."""

    def authenticate(self, request, sso_user=None, **kwargs):
        if not sso_user or request is None or remote_user(request) != sso_user:
            return None
        user = ldap.load_user(sso_user)  # odświeża dane i grupy z AD, sprawdza blokadę konta
        if user is None:
            login_name = ldap.normalize_login(sso_user).lower()
            user = User.objects.filter(username__iexact=login_name, source=User.Source.LDAP, is_active=True).first()
            if user is not None and ldap.DirectoryClient().enabled:
                return None  # AD działa, ale konta nie ma albo jest zablokowane
        if user is None or user.source != User.Source.LDAP or not user.is_active:
            return None
        return user

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None


def sso_login(request):
    if not enabled():
        raise Http404
    next_url = request.GET.get("next", "")
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        next_url = ""
    name = remote_user(request)
    user = authenticate(request, sso_user=name) if name else None
    if user is None:
        messages.error(request, "Nie udało się zalogować automatycznie kontem Windows. Zaloguj się loginem i hasłem.")
        login_url = resolve_url(settings.LOGIN_URL)
        return redirect(f"{login_url}?next={next_url}" if next_url else login_url)
    login(request, user, backend="apps.accounts.sso.SSOBackend")
    return redirect(next_url or resolve_url(settings.LOGIN_REDIRECT_URL))
