from io import StringIO
from unittest import mock

from django.contrib.auth import authenticate
from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.accounts import ldap
from apps.accounts.models import DirectoryGroup, User

LDAP_SETTINGS = {
    "SERVER_URI": "ldaps://dc.test.local",
    "START_TLS": False,
    "CA_CERT_FILE": "",
    "BIND_DN": "CN=svc-psoz,OU=Serwis,DC=test,DC=local",
    "BIND_PASSWORD": "svc",
    "USER_BASE_DN": "DC=test,DC=local",
    "USER_FILTER": "(&(objectClass=user)(sAMAccountName={username}))",
    "GROUP_BASE_DN": "",
    "REQUIRE_GROUP_DN": "",
    "TIMEOUT": 5,
}

JAN_DN = "CN=Jan Kowalski,OU=Uzytkownicy,DC=test,DC=local"
GROUP_DN = "CN=PSOZ-Technicy,OU=Grupy,DC=test,DC=local"


class FakeConnection:
    def unbind(self):
        pass


class FakeDirectory(ldap.DirectoryClient):
    """Udaje AD: jeden użytkownik jkowalski z hasłem „Haslo123!”."""

    users = {}
    groups = {}

    def service_connection(self):
        return FakeConnection()

    def find_user(self, conn, username):
        entry = self.users.get(username.lower())
        return (entry["dn"], entry["attributes"]) if entry else None

    def check_password(self, user_dn, password):
        return any(u["dn"] == user_dn and u["password"] == password for u in self.users.values())

    def user_groups(self, conn, user_dn):
        return {g.lower() for g in self.groups.get(user_dn, set())}


def jan(uac=512):
    return {
        "dn": JAN_DN,
        "password": "Haslo123!",
        "attributes": {
            "sAMAccountName": "JKowalski",
            "givenName": "Jan",
            "sn": "Kowalski",
            "mail": "jan.kowalski@test.local",
            "department": "Utrzymanie ruchu",
            "telephoneNumber": ["123"],
            "userAccountControl": uac,
        },
    }


@override_settings(LDAP=LDAP_SETTINGS)
class LDAPBackendTests(TestCase):
    def setUp(self):
        FakeDirectory.users = {"jkowalski": jan()}
        FakeDirectory.groups = {JAN_DN: {GROUP_DN, "CN=Inna,DC=test,DC=local"}}
        patcher = mock.patch.object(ldap.LDAPBackend, "client_class", FakeDirectory)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_login_creates_user_with_registered_groups(self):
        group = DirectoryGroup.objects.create(dn=GROUP_DN, name="Technicy")
        user = authenticate(username="jkowalski", password="Haslo123!")
        self.assertIsNotNone(user)
        self.assertEqual(user.username, "jkowalski")
        self.assertEqual(user.source, User.Source.LDAP)
        self.assertEqual((user.first_name, user.email, user.phone), ("Jan", "jan.kowalski@test.local", "123"))
        self.assertFalse(user.has_usable_password())
        # Rejestrujemy tylko grupy znane PSOZ.
        self.assertEqual(list(user.directory_groups.all()), [group])

    def test_domain_prefixes_are_accepted(self):
        self.assertIsNotNone(authenticate(username="FIRMA\\jkowalski", password="Haslo123!"))
        self.assertIsNotNone(authenticate(username="jkowalski@test.local", password="Haslo123!"))

    def test_wrong_or_empty_password(self):
        self.assertIsNone(authenticate(username="jkowalski", password="zle"))
        self.assertIsNone(authenticate(username="jkowalski", password=""))
        self.assertFalse(User.objects.exists())

    def test_disabled_account_rejected(self):
        FakeDirectory.users = {"jkowalski": jan(uac=514)}
        self.assertIsNone(authenticate(username="jkowalski", password="Haslo123!"))

    def test_required_group(self):
        with override_settings(LDAP={**LDAP_SETTINGS, "REQUIRE_GROUP_DN": "CN=Brak,DC=test,DC=local"}):
            self.assertIsNone(authenticate(username="jkowalski", password="Haslo123!"))
        with override_settings(LDAP={**LDAP_SETTINGS, "REQUIRE_GROUP_DN": GROUP_DN.upper()}):
            self.assertIsNotNone(authenticate(username="jkowalski", password="Haslo123!"))

    def test_local_account_is_not_taken_over(self):
        local = User.objects.create_user("jkowalski", password="lokalne-haslo-123")
        self.assertIsNone(authenticate(username="jkowalski", password="Haslo123!"))
        local.refresh_from_db()
        self.assertEqual(local.source, User.Source.LOCAL)
        # Konto lokalne nadal loguje się swoim hasłem (ModelBackend).
        self.assertEqual(authenticate(username="jkowalski", password="lokalne-haslo-123"), local)

    def test_disabled_backend_when_not_configured(self):
        with override_settings(LDAP={**LDAP_SETTINGS, "SERVER_URI": ""}):
            self.assertIsNone(authenticate(username="jkowalski", password="Haslo123!"))


@override_settings(LDAP=LDAP_SETTINGS)
class SyncCommandTests(TestCase):
    def setUp(self):
        FakeDirectory.users = {"jkowalski": jan()}
        FakeDirectory.groups = {JAN_DN: {GROUP_DN}}
        patcher = mock.patch("apps.accounts.management.commands.sync_ldap.DirectoryClient", FakeDirectory)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.group = DirectoryGroup.objects.create(dn=GROUP_DN, name="Technicy")
        self.user = User.objects.create(username="jkowalski", source=User.Source.LDAP)
        self.gone = User.objects.create(username="zwolniony", source=User.Source.LDAP)
        self.local = User.objects.create(username="serwisant", source=User.Source.LOCAL)

    def test_sync_updates_and_deactivates(self):
        out = StringIO()
        call_command("sync_ldap", stdout=out)
        self.user.refresh_from_db()
        self.gone.refresh_from_db()
        self.local.refresh_from_db()
        self.assertEqual(self.user.last_name, "Kowalski")
        self.assertEqual(list(self.user.directory_groups.all()), [self.group])
        self.assertFalse(self.gone.is_active)
        self.assertTrue(self.local.is_active)
        self.assertIn("dezaktywowano: 1", out.getvalue())

    def test_sync_deactivates_disabled_in_ad(self):
        FakeDirectory.users = {"jkowalski": jan(uac=514)}
        call_command("sync_ldap", stdout=StringIO())
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)


class RealClientFilterTests(TestCase):
    """Sprawdza budowę zapytań prawdziwego klienta (bez serwera)."""

    def test_username_is_escaped_in_filter(self):
        client = ldap.DirectoryClient(LDAP_SETTINGS)
        conn = mock.Mock(response=[])
        client.find_user(conn, "a*)(cn=*")
        search_filter = conn.search.call_args.args[1]
        self.assertNotIn("a*)(cn=*", search_filter)
        self.assertIn(r"a\2a\29\28cn=\2a", search_filter)

    def test_nested_group_filter(self):
        client = ldap.DirectoryClient(LDAP_SETTINGS)
        conn = mock.Mock(response=[{"type": "searchResEntry", "dn": GROUP_DN}])
        self.assertEqual(client.user_groups(conn, JAN_DN), {GROUP_DN.lower()})
        self.assertIn(ldap.LDAP_MATCHING_RULE_IN_CHAIN, conn.search.call_args.args[1])
