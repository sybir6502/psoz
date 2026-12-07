from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts import ldap
from apps.accounts.models import User
from apps.accounts.tests.test_ldap import LDAP_SETTINGS, FakeDirectory, jan

SSO = {"PSOZ_SSO_HEADER": "X-Remote-User", "PSOZ_SSO_TRUSTED_PROXIES": ["10.0.0.5", "192.168.50.0/24"], "PSOZ_SSO_REALM": "TEST.LOCAL"}


@override_settings(LDAP=LDAP_SETTINGS, **SSO)
class SSOTests(TestCase):
    def setUp(self):
        FakeDirectory.users = {"jkowalski": jan()}
        FakeDirectory.groups = {}
        patcher = mock.patch.object(ldap, "DirectoryClient", FakeDirectory)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sso(self, user="jkowalski@TEST.LOCAL", addr="10.0.0.5", next_url=""):
        url = reverse("sso_login") + (f"?next={next_url}" if next_url else "")
        return self.client.get(url, HTTP_X_REMOTE_USER=user, REMOTE_ADDR=addr)

    def logged_in(self):
        return self.client.session.get("_auth_user_id")

    def test_login_from_trusted_proxy(self):
        response = self.sso(next_url="/zgloszenia/")
        self.assertRedirects(response, "/zgloszenia/", fetch_redirect_response=False)
        user = User.objects.get(username="jkowalski")
        self.assertEqual(str(user.pk), self.logged_in())
        self.assertEqual(user.email, "jan.kowalski@test.local")  # dane z AD

    def test_proxy_network_range(self):
        self.sso(addr="192.168.50.17")
        self.assertIsNotNone(self.logged_in())

    def test_header_from_untrusted_address_is_ignored(self):
        response = self.sso(addr="10.0.0.99")
        self.assertRedirects(response, reverse("login"), fetch_redirect_response=False)
        self.assertIsNone(self.logged_in())

    def test_foreign_realm_rejected(self):
        self.sso(user="jkowalski@INNA.LOCAL")
        self.assertIsNone(self.logged_in())

    def test_disabled_ad_account_rejected(self):
        FakeDirectory.users = {"jkowalski": jan(uac=514)}
        self.sso()
        self.assertIsNone(self.logged_in())

    def test_local_account_never_via_sso(self):
        User.objects.create_user("admin", password="x")  # konto lokalne
        FakeDirectory.users = {}
        self.sso(user="admin@TEST.LOCAL")
        self.assertIsNone(self.logged_in())

    def test_open_redirect_blocked(self):
        response = self.sso(next_url="https://evil.example/")
        self.assertRedirects(response, reverse("catalog:asset_list"), fetch_redirect_response=False)

    def test_login_page_shows_button(self):
        self.assertContains(self.client.get(reverse("login")), "Zaloguj kontem Windows")

    @override_settings(PSOZ_SSO_HEADER="")
    def test_disabled(self):
        self.assertEqual(self.sso().status_code, 404)
        self.assertNotContains(self.client.get(reverse("login")), "Zaloguj kontem Windows")
