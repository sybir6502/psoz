import re

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditEvent

OLD = "stare-haslo-123"
NEW = "Nowe-Haslo-2026!"


@override_settings(PSOZ_BASE_URL="https://psoz.test.local", PASSWORD_RESET_TIMEOUT=2 * 3600)
class PasswordTests(TestCase):
    def setUp(self):
        self.local = User.objects.create_user("serwis1", email="serwis@firma-zew.pl", password=OLD)
        self.ad = User.objects.create(username="jkowalski", email="jan@firma.local", source=User.Source.LDAP)
        self.ad.set_unusable_password()
        self.ad.save()

    # --- zmiana hasła ---------------------------------------------------------------------

    def test_local_user_changes_password(self):
        self.client.force_login(self.local)
        response = self.client.post(
            reverse("password_change"),
            {"old_password": OLD, "new_password1": NEW, "new_password2": NEW},
        )
        self.assertRedirects(response, reverse("catalog:asset_list"), fetch_redirect_response=False)
        self.local.refresh_from_db()
        self.assertTrue(self.local.check_password(NEW))
        self.assertTrue(AuditEvent.objects.filter(action="password_change", object_id=str(self.local.pk)).exists())
        # sesja zostaje zachowana
        self.assertEqual(self.client.session.get("_auth_user_id"), str(self.local.pk))

    def test_wrong_old_password(self):
        self.client.force_login(self.local)
        response = self.client.post(
            reverse("password_change"),
            {"old_password": "zle", "new_password1": NEW, "new_password2": NEW},
        )
        self.assertEqual(response.status_code, 200)
        self.local.refresh_from_db()
        self.assertTrue(self.local.check_password(OLD))

    def test_weak_password_rejected(self):
        self.client.force_login(self.local)
        self.client.post(
            reverse("password_change"),
            {"old_password": OLD, "new_password1": "krotkie", "new_password2": "krotkie"},
        )
        self.local.refresh_from_db()
        self.assertTrue(self.local.check_password(OLD))

    def test_ad_user_is_redirected(self):
        self.client.force_login(self.ad)
        response = self.client.get(reverse("password_change"))
        self.assertRedirects(response, reverse("catalog:asset_list"), fetch_redirect_response=False)

    def test_requires_login(self):
        response = self.client.get(reverse("password_change"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_header_link_only_for_local_users(self):
        self.client.force_login(self.local)
        self.assertContains(self.client.get(reverse("password_reset_done")), reverse("password_change"))
        self.client.force_login(self.ad)
        self.assertNotContains(self.client.get(reverse("password_reset_done")), reverse("password_change"))

    # --- reset hasła ----------------------------------------------------------------------

    def request_reset(self, email):
        return self.client.post(reverse("password_reset"), {"email": email}, HTTP_HOST="localhost")

    def test_reset_flow_for_local_user(self):
        response = self.request_reset("SERWIS@firma-zew.pl")
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("serwis1", body)
        self.assertIn("2 godz.", body)
        link = re.search(r"https://psoz\.test\.local(/haslo/reset/\S+/)", body)
        self.assertIsNotNone(link, body)  # adres z PSOZ_BASE_URL, nie z nagłówka Host

        response = self.client.get(link.group(1), follow=True)
        self.assertTrue(response.context["validlink"])
        response = self.client.post(response.redirect_chain[-1][0], {"new_password1": NEW, "new_password2": NEW})
        self.assertRedirects(response, reverse("password_reset_complete"))
        self.local.refresh_from_db()
        self.assertTrue(self.local.check_password(NEW))
        self.assertTrue(AuditEvent.objects.filter(action="password_reset", object_id=str(self.local.pk)).exists())

        # link działa tylko raz
        response = self.client.get(link.group(1), follow=True)
        self.assertFalse(response.context["validlink"])

    def test_no_mail_for_ad_user(self):
        response = self.request_reset("jan@firma.local")
        self.assertRedirects(response, reverse("password_reset_done"))  # ta sama odpowiedź
        self.assertEqual(mail.outbox, [])

    def test_no_mail_for_unknown_or_inactive(self):
        self.request_reset("nikt@nigdzie.pl")
        self.local.is_active = False
        self.local.save()
        self.request_reset("serwis@firma-zew.pl")
        self.assertEqual(mail.outbox, [])

    def test_confirm_link_rejected_for_ad_user(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        uid = urlsafe_base64_encode(force_bytes(self.ad.pk))
        token = default_token_generator.make_token(self.ad)
        url = reverse("password_reset_confirm", kwargs={"uidb64": uid, "token": token})
        response = self.client.get(url, follow=True)
        self.assertFalse(response.context["validlink"])

    def test_login_page_links_to_reset(self):
        self.assertContains(self.client.get(reverse("login")), reverse("password_reset"))
