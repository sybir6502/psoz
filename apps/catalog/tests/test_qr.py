import shutil
import tempfile
import unittest

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.activity.models import Attachment
from apps.catalog import qr
from apps.tickets.models import Ticket
from apps.tickets.tests.test_tickets import TicketFixture

MEDIA = tempfile.mkdtemp(prefix="psoz-test-qr-")


@override_settings(MEDIA_ROOT=MEDIA, PSOZ_BASE_URL="https://psoz.test")
class QRTests(TicketFixture):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def test_short_link_redirects_to_asset(self):
        url = qr.asset_url(self.hall_a)
        self.assertEqual(url, f"https://psoz.test/q/{self.hall_a.pk.hex}")
        path = url.removeprefix("https://psoz.test")
        response = self.client.get(path)  # niezalogowany: logowanie, potem obiekt
        self.assertRedirects(response, f"/logowanie/?next={self.hall_a.get_absolute_url()}", fetch_redirect_response=False)
        self.client.force_login(self.reporter)
        self.assertRedirects(self.client.get(path), self.hall_a.get_absolute_url())
        self.assertEqual(self.client.get("/q/nie-uuid").status_code, 404)

    def test_labels_respect_permissions(self):
        self.client.force_login(self.tech_b)  # widzi tylko Halę B
        response = self.client.get(reverse("catalog:asset_labels", args=[self.hall_b.pk]))
        self.assertContains(response, "Hala B")
        self.assertEqual(self.client.get(reverse("catalog:asset_labels", args=[self.site.pk])).status_code, 403)
        self.client.force_login(self.tech)
        response = self.client.get(reverse("catalog:asset_labels", args=[self.site.pk]), {"podobiekty": "1"})
        self.assertEqual(len(response.context["labels"]), 3)

    @unittest.skipUnless(qr.available(), "brak biblioteki segno")
    def test_qr_svg(self):
        self.client.force_login(self.tech)
        response = self.client.get(reverse("catalog:asset_qr", args=[self.hall_a.pk]))
        self.assertEqual(response["Content-Type"], "image/svg+xml")
        self.assertIn(b"<svg", response.content)

    def test_ticket_with_photos(self):
        self.client.force_login(self.reporter)
        response = self.client.post(
            reverse("tickets:ticket_create") + f"?obiekt={self.hall_a.pk}",
            {
                "asset": self.hall_a.pk, "ticket_type": self.ttype.pk, "title": "Pęknięta szyba",
                "description": "", "priority": 2,
                "photos": [SimpleUploadedFile("a.jpg", b"JPG1", "image/jpeg"), SimpleUploadedFile("b.jpg", b"JPG2", "image/jpeg")],
            },
        )
        ticket = Ticket.objects.get(title="Pęknięta szyba")
        self.assertRedirects(response, ticket.get_absolute_url())
        names = sorted(a.original_name for a in Attachment.objects.for_entity(ticket))
        self.assertEqual(names, ["a.jpg", "b.jpg"])
