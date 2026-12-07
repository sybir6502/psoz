"""Uwierzytelnianie i synchronizacja z Active Directory (on-prem) przez LDAP(S).

Używamy biblioteki ldap3 (czysty Python): działa na Windows i Linux bez kompilacji.
"""

import logging
import ssl

from django.conf import settings
from django.contrib.auth.backends import BaseBackend
from django.db import transaction
from django.utils import timezone
from ldap3 import NONE, SUBTREE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars

from .models import DirectoryGroup, User

logger = logging.getLogger(__name__)

# Reguła AD rozwijająca członkostwo w grupach zagnieżdżonych po stronie serwera.
LDAP_MATCHING_RULE_IN_CHAIN = "1.2.840.113556.1.4.1941"
UAC_ACCOUNTDISABLE = 0x2

USER_ATTRIBUTES = [
    "sAMAccountName",
    "givenName",
    "sn",
    "displayName",
    "mail",
    "department",
    "telephoneNumber",
    "userAccountControl",
]


class DirectoryError(Exception):
    """Błąd komunikacji z AD (serwer niedostępny, złe konto serwisowe itp.)."""


def _first(attributes, name, default=""):
    value = attributes.get(name, default)
    if isinstance(value, (list, tuple)):
        value = value[0] if value else default
    return value if value is not None else default


class DirectoryClient:
    def __init__(self, config=None):
        self.config = config if config is not None else settings.LDAP

    @property
    def enabled(self):
        return bool(self.config.get("SERVER_URI"))

    # --- połączenie ------------------------------------------------------------------

    def _server(self):
        tls = None
        uri = self.config["SERVER_URI"]
        if uri.startswith("ldaps://") or self.config.get("START_TLS"):
            tls = Tls(
                validate=ssl.CERT_REQUIRED,
                ca_certs_file=self.config.get("CA_CERT_FILE") or None,
            )
        return Server(uri, get_info=NONE, tls=tls, connect_timeout=self.config.get("TIMEOUT", 5))

    def connect(self, user, password):
        """Zwraca związane (bound) połączenie albo zgłasza LDAPException."""
        conn = Connection(
            self._server(),
            user=user,
            password=password,
            receive_timeout=self.config.get("TIMEOUT", 5),
            raise_exceptions=True,
            auto_bind=False,
        )
        conn.open()
        if self.config.get("START_TLS"):
            conn.start_tls()
        conn.bind()
        return conn

    def service_connection(self):
        try:
            return self.connect(self.config["BIND_DN"], self.config["BIND_PASSWORD"])
        except LDAPException as exc:
            raise DirectoryError(f"Nie można połączyć się z AD kontem serwisowym: {exc}") from exc

    # --- zapytania -------------------------------------------------------------------

    def find_user(self, conn, username):
        """Zwraca (dn, atrybuty) albo None."""
        search_filter = self.config["USER_FILTER"].format(username=escape_filter_chars(username))
        conn.search(self.config["USER_BASE_DN"], search_filter, SUBTREE, attributes=USER_ATTRIBUTES)
        results = [r for r in conn.response if r.get("type") == "searchResEntry"]
        if len(results) != 1:
            if len(results) > 1:
                logger.warning("LDAP: filtr zwrócił %s wpisów dla %r", len(results), username)
            return None
        return results[0]["dn"], dict(results[0]["attributes"])

    def user_groups(self, conn, user_dn):
        """DN-y wszystkich grup użytkownika, także pośrednich (małe litery)."""
        base = self.config.get("GROUP_BASE_DN") or self.config["USER_BASE_DN"]
        search_filter = (
            f"(&(objectClass=group)(member:{LDAP_MATCHING_RULE_IN_CHAIN}:={escape_filter_chars(user_dn)}))"
        )
        conn.search(base, search_filter, SUBTREE, attributes=["cn"])
        return {r["dn"].lower() for r in conn.response if r.get("type") == "searchResEntry"}

    def check_password(self, user_dn, password):
        try:
            conn = self.connect(user_dn, password)
        except LDAPException:
            return False
        conn.unbind()
        return True


def is_disabled(attributes):
    try:
        return bool(int(_first(attributes, "userAccountControl", 0)) & UAC_ACCOUNTDISABLE)
    except (TypeError, ValueError):
        return False


@transaction.atomic
def sync_user(username, user_dn, attributes, group_dns):
    """Tworzy lub aktualizuje użytkownika AD na podstawie wpisu z katalogu.

    Zwraca None, jeśli istnieje konto lokalne o tej samej nazwie: AD nie może przejąć
    konta lokalnego (np. awaryjnego administratora).
    """
    username = username.lower()
    user = User.objects.filter(username__iexact=username).first()
    if user is not None and user.source != User.Source.LDAP:
        logger.warning("LDAP: konto lokalne %r ma tę samą nazwę co konto AD, pomijam.", username)
        return None
    if user is None:
        user = User(username=username, source=User.Source.LDAP)
        user.set_unusable_password()

    user.ldap_dn = user_dn
    user.first_name = _first(attributes, "givenName")[:150]
    user.last_name = _first(attributes, "sn")[:150]
    user.email = _first(attributes, "mail")
    user.department = _first(attributes, "department")[:200]
    user.phone = _first(attributes, "telephoneNumber")[:50]
    user.is_active = not is_disabled(attributes)
    user.last_directory_sync = timezone.now()
    user.save()

    lowered = {dn.lower() for dn in group_dns}
    user.directory_groups.set(DirectoryGroup.objects.filter(dn__in=lowered))
    return user


def normalize_login(username):
    """DOMENA\\login, login@domena, login@DOMENA.LOCAL → login."""
    username = (username or "").strip()
    if "\\" in username:
        username = username.split("\\", 1)[1]
    if "@" in username:
        username = username.split("@", 1)[0]
    return username


def load_user(username, password=None, client=None):
    """Znajduje konto w AD, (opcjonalnie) sprawdza hasło i synchronizuje użytkownika PSOZ.

    password=None: bez sprawdzania hasła – tylko dla tożsamości już potwierdzonej
    (logowanie Kerberos przez zaufany serwer pośredniczący)."""
    client = client or DirectoryClient()
    username = normalize_login(username)
    if not client.enabled or not username:
        return None
    try:
        conn = client.service_connection()
    except DirectoryError:
        logger.exception("LDAP: brak połączenia z AD")
        return None
    try:
        found = client.find_user(conn, username)
        if found is None:
            return None
        user_dn, attributes = found
        if is_disabled(attributes):
            return None
        if password is not None and not client.check_password(user_dn, password):
            return None
        groups = client.user_groups(conn, user_dn)
    except LDAPException:
        logger.exception("LDAP: błąd zapytania")
        return None
    finally:
        conn.unbind()

    required = client.config.get("REQUIRE_GROUP_DN", "").strip().lower()
    if required and required not in groups:
        logger.info("LDAP: %r nie należy do wymaganej grupy", username)
        return None

    login = _first(attributes, "sAMAccountName") or username
    user = sync_user(login, user_dn, attributes, groups)
    if user is None or not user.is_active:
        return None
    return user


class LDAPBackend(BaseBackend):
    """Logowanie kontem domenowym. Wyłączony, gdy nie skonfigurowano PSOZ_LDAP_SERVER_URI."""

    client_class = DirectoryClient

    def authenticate(self, request, username=None, password=None, **kwargs):
        # Puste hasło w AD oznacza „unauthenticated bind”, który się udaje: musimy odrzucić.
        if not password:
            return None
        return load_user(username, password=password, client=self.client_class())

    def get_user(self, user_id):
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None
