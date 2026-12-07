import datetime

from django.urls import reverse
from django.utils import timezone

from apps.tickets.models import Ticket
from apps.tickets.tests.test_tickets import TicketFixture


class ReportTests(TicketFixture):
    def setUp(self):
        self.a1 = self.new_ticket(title="=HYPERLINK(\"http://x\")")
        self.a2 = self.new_ticket(title="Drugie")
        self.b1 = self.new_ticket(asset=self.hall_a, title="Trzecie")
        now = timezone.now()
        closed_state = self.workflow.states.get(category="closed")
        Ticket.objects.filter(pk=self.a2.pk).update(
            state=closed_state, created_at=now - datetime.timedelta(hours=10), closed_at=now
        )
        Ticket.objects.filter(pk=self.b1.pk).update(asset=self.hall_b, due_date=timezone.localdate() - datetime.timedelta(days=1))

    def test_summary_for_technician(self):
        self.client.force_login(self.tech)
        s = self.client.get(reverse("reports:report")).context["s"]
        self.assertEqual((s["created"], s["closed"], s["open"], s["overdue"]), (3, 1, 2, 1))
        self.assertAlmostEqual(s["time"]["median"], 10, places=1)
        self.assertEqual(sum(m["created"] for m in s["months"]), 3)

    def test_only_visible_tickets_count(self):
        self.client.force_login(self.tech_b)  # widzi tylko Halę B
        s = self.client.get(reverse("reports:report")).context["s"]
        self.assertEqual(s["created"], 1)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("reports:report")).context["s"]["created"], 0)

    def test_filter_by_asset(self):
        self.client.force_login(self.tech)
        s = self.client.get(reverse("reports:report"), {"asset": self.hall_b.pk}).context["s"]
        self.assertEqual(s["created"], 1)

    def test_csv_export(self):
        self.client.force_login(self.tech)
        response = self.client.get(reverse("reports:export_csv"))
        text = response.content.decode("utf-8")
        self.assertTrue(text.startswith("﻿Numer;"))
        self.assertEqual(len(text.strip().splitlines()), 4)
        self.assertIn("\"'=HYPERLINK", text)  # ochrona przed formułami w Excelu
        self.assertIn(";10,0", text)
