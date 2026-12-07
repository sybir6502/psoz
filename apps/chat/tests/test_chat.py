from django.urls import reverse

from apps.automation.models import Job
from apps.chat import services as chat
from apps.chat.models import Member, Message
from apps.tickets.tests.test_tickets import TicketFixture


class ChatTests(TicketFixture):
    def setUp(self):
        self.ticket = self.new_ticket()

    def send(self, user, body, internal=False, fetch=False):
        self.client.force_login(user)
        data = {"body": body}
        if internal:
            data["is_internal"] = "on"
        headers = {"HTTP_X_REQUESTED_WITH": "fetch"} if fetch else {}
        return self.client.post(reverse("chat:send", args=["ticket", self.ticket.pk]), data, **headers)

    def test_post_and_poll(self):
        response = self.send(self.reporter, "Woda kapie na maszynę", fetch=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Woda kapie", response.json()["html"])
        first_id = response.json()["last_id"]
        self.client.force_login(self.tech)
        response = self.client.get(reverse("chat:poll", args=["ticket", self.ticket.pk]), {"po": first_id})
        self.assertEqual(response.json()["count"], 0)
        self.send(self.tech, "Będę za 15 minut")
        self.client.force_login(self.reporter)
        data = self.client.get(reverse("chat:poll", args=["ticket", self.ticket.pk]), {"po": first_id}).json()
        self.assertEqual(data["count"], 1)
        self.assertIn("Będę za 15 minut", data["html"])

    def test_html_is_escaped(self):
        data = self.send(self.reporter, "<script>alert(1)</script>", fetch=True).json()
        self.assertNotIn("<script>", data["html"])
        self.assertIn("&lt;script&gt;", data["html"])

    def test_outsider_cannot_read_or_post(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("chat:poll", args=["ticket", self.ticket.pk])).status_code, 403)
        self.assertEqual(self.send(self.outsider, "hej").status_code, 403)
        self.assertFalse(Message.objects.exists())

    def test_internal_messages_hidden_from_reporter(self):
        self.send(self.tech, "Tylko dla nas", internal=True)
        self.client.force_login(self.reporter)
        data = self.client.get(reverse("chat:poll", args=["ticket", self.ticket.pk])).json()
        self.assertEqual(data["count"], 0)
        self.assertNotContains(self.client.get(self.ticket.get_absolute_url()), "Tylko dla nas")
        # zgłaszający nie może wysłać wiadomości wewnętrznej
        self.assertEqual(self.send(self.reporter, "x", internal=True).status_code, 403)

    def test_unread_counts_and_parties(self):
        self.send(self.tech, "Proszę o zdjęcie wycieku")
        # zgłaszający jest stroną zgłoszenia, więc dostaje rozmowę do „Rozmów”
        self.assertEqual(chat.unread_total(self.reporter), 1)
        self.client.force_login(self.reporter)
        self.assertContains(self.client.get(reverse("chat:inbox")), self.ticket.number)
        self.client.get(self.ticket.get_absolute_url())  # otwarcie = przeczytane
        self.assertEqual(chat.unread_total(self.reporter), 0)
        # wiadomość wewnętrzna nie podbija licznika osobie, która jej nie zobaczy
        self.send(self.tech, "notatka", internal=True)
        self.assertEqual(chat.unread_total(self.reporter), 0)

    def test_mentions_notify_only_people_with_access(self):
        self.send(self.reporter, "@technik możesz zerknąć? @obcy też @nieistniejacy")
        message = Message.objects.get()
        self.assertEqual(list(message.mentions.all()), [self.tech])
        self.assertTrue(Member.objects.filter(user=self.tech).exists())
        self.assertFalse(Member.objects.filter(user=self.outsider).exists())
        emails = Job.objects.filter(kind="send_email")
        self.assertEqual([j.payload["to"] for j in emails], ["t@test.local"])
        self.assertIn("możesz zerknąć", emails[0].payload["body"])

    def test_mute(self):
        self.send(self.tech, "pierwsza")
        self.client.force_login(self.reporter)
        self.client.post(reverse("chat:mute", args=["ticket", self.ticket.pk]))
        self.send(self.tech, "druga")
        self.assertEqual(chat.unread_total(self.reporter), 0)

    def test_without_javascript_redirects_back(self):
        response = self.send(self.reporter, "bez JS")
        self.assertRedirects(response, self.ticket.get_absolute_url() + "#rozmowa", fetch_redirect_response=False)

    def test_chat_on_asset_page(self):
        self.client.force_login(self.tech)
        self.client.post(reverse("chat:send", args=["asset", self.hall_a.pk]), {"body": "Klucz do hali jest u ochrony"})
        self.assertContains(self.client.get(self.hall_a.get_absolute_url()), "Klucz do hali jest u ochrony")
