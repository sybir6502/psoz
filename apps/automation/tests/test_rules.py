import datetime
from zoneinfo import ZoneInfo

from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.access import permissions as perms
from apps.access.models import Role, RoleAssignment
from apps.accounts.models import Company, User
from apps.activity.models import Comment
from apps.automation import engine
from apps.automation.jobs import process_jobs
from apps.automation.models import BusinessCalendar, Job, Rule, RuleExecution
from apps.catalog.attributes import DataType
from apps.catalog.models import Asset, AttributeDefinition, ObjectType
from apps.tickets import services as tickets
from apps.tickets.models import State, Ticket, TicketType

WAW = ZoneInfo("Europe/Warsaw")


def at(*args):
    return datetime.datetime(*args, tzinfo=WAW)


class RuleFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.site_type = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        cls.ac_type = ObjectType.objects.create(code="klimatyzator", name="Klimatyzator")
        AttributeDefinition.objects.create(
            object_type=cls.ac_type, code="ostatni_przeglad", label="Ostatni przegląd", data_type=DataType.DATE
        )
        AttributeDefinition.objects.create(
            object_type=cls.ac_type, code="okres_przegladu", label="Okres", data_type=DataType.INTEGER
        )
        cls.site = Asset.objects.create(object_type=cls.site_type, name="Biuro")
        cls.other_site = Asset.objects.create(object_type=cls.site_type, name="Magazyn")
        cls.ac_old = Asset.objects.create(
            object_type=cls.ac_type,
            name="KL-1",
            parent=cls.site,
            attributes={"ostatni_przeglad": "2026-01-10", "okres_przegladu": 180},
        )
        cls.ac_new = Asset.objects.create(
            object_type=cls.ac_type,
            name="KL-2",
            parent=cls.site,
            attributes={"ostatni_przeglad": "2026-11-01", "okres_przegladu": 180},
        )

        cls.workflow = tickets.create_workflow("awarie", "Awarie")
        tickets.publish_workflow(cls.workflow)
        cls.failure = TicketType.objects.create(code="awaria", name="Awaria", workflow_code="awarie")
        cls.inspection = TicketType.objects.create(code="przeglad", name="Przegląd", workflow_code="awarie")

        cls.manager_role = Role.objects.create(
            code="kierownik", name="Kierownik", permissions=[perms.TICKET_HANDLE, perms.TICKET_CREATE]
        )
        cls.manager = User.objects.create_user("kierownik", email="k@test.local")
        cls.manager_other = User.objects.create_user("kierownik2", email="k2@test.local")
        cls.reporter = User.objects.create_user("jan", email="jan@test.local")
        RoleAssignment.objects.create(role=cls.manager_role, user=cls.manager, scope=cls.site)
        RoleAssignment.objects.create(role=cls.manager_role, user=cls.manager_other, scope=cls.other_site)
        RoleAssignment.objects.create(role=cls.manager_role, user=cls.reporter, scope=cls.site)
        cls.calendar = BusinessCalendar.objects.create(
            name="Domyślny", hours={str(d): ["08:00", "16:00"] for d in range(5)}, is_default=True
        )

    def rule(self, **kwargs):
        object_types = kwargs.pop("object_types", [])
        rule = Rule(**kwargs)
        rule.full_clean()
        rule.save()
        rule.object_types.set(object_types)
        return rule


class ScheduledRuleTests(RuleFixture):
    def overdue_rule(self):
        return self.rule(
            name="Przegląd po terminie",
            trigger=Rule.Trigger.SCHEDULE,
            target=Rule.Target.ASSET,
            frequency=Rule.Frequency.DAILY,
            at_time=datetime.time(6, 0),
            object_types=[self.ac_type],
            condition={
                ">=": [
                    {"days_since": [{"var": "asset.attributes.ostatni_przeglad"}]},
                    {"var": "asset.attributes.okres_przegladu"},
                ]
            },
            actions=[
                {
                    "type": "create_ticket",
                    "ticket_type": "przeglad",
                    "title": "Przegląd: {{ asset.name }} (ostatni {{ asset.attributes.ostatni_przeglad }})",
                    "skip_if_open": True,
                }
            ],
        )

    def test_overdue_inspection_creates_ticket_once(self):
        rule = self.overdue_rule()
        now = at(2026, 12, 7, 6, 1)
        engine.schedule_due(now)  # pierwsze wywołanie tylko wylicza termin
        rule.refresh_from_db()
        self.assertEqual(rule.next_run_at, at(2026, 12, 7, 6, 0) + datetime.timedelta(days=1))
        rule.next_run_at = at(2026, 12, 7, 6, 0)
        rule.save()
        self.assertEqual(engine.schedule_due(now), 1)
        self.assertEqual(engine.schedule_due(now), 0)  # nie kolejkuje dwa razy
        process_jobs()

        created = Ticket.objects.get()
        self.assertEqual(created.asset, self.ac_old)
        self.assertEqual(created.title, "Przegląd: KL-1 (ostatni 2026-01-10)")
        self.assertIsNone(created.reporter)
        run = rule.runs.get()
        self.assertEqual((run.checked, run.matched), (2, 1))

        # Kolejne uruchomienie nie dubluje zgłoszenia, dopóki poprzednie jest otwarte.
        engine.run_rule(rule)
        self.assertEqual(Ticket.objects.count(), 1)

    def test_simulation_changes_nothing(self):
        rule = self.overdue_rule()
        run = engine.simulate(rule)
        self.assertEqual(run.matched, 1)
        self.assertIn("utworzyłoby zgłoszenie", run.log[0]["result"][0])
        self.assertFalse(Ticket.objects.exists())
        self.assertFalse(rule.runs.exists())

    def test_limit_of_actions_per_run(self):
        rule = self.overdue_rule()
        rule.condition = {}
        rule.max_actions_per_run = 1
        rule.save()
        run = engine.run_rule(rule)
        self.assertEqual(Ticket.objects.count(), 1)
        self.assertIn("limit", run.log[-1]["result"][0])

    def test_failing_action_rolls_back_and_is_retried(self):
        rule = self.overdue_rule()
        rule.actions = [
            {"type": "comment", "message": "Zaczynam", "internal": True},
            {"type": "create_ticket", "ticket_type": "nie_ma", "title": "x"},
        ]
        rule.once_per_target = True
        rule.save()
        with self.assertLogs("apps.automation", "WARNING"):
            run = engine.run_rule(rule)
        self.assertTrue(run.log[0]["result"][0].startswith("BŁĄD"))
        self.assertFalse(Comment.objects.exists())  # pierwsza akcja wycofana
        self.assertFalse(RuleExecution.objects.exists())  # więc następnym razem spróbuje ponownie


class TimerRuleTests(RuleFixture):
    def escalation(self, **kwargs):
        defaults = dict(
            name="Eskalacja: nowe bez reakcji 4h",
            trigger=Rule.Trigger.TIMER,
            timer_basis=Rule.TimerBasis.STATE,
            timer_minutes=240,
            business_time=True,
            condition={"==": [{"var": "ticket.state_category"}, "new"]},
            actions=[
                {"type": "notify", "recipients": "rola:kierownik", "subject": "Eskalacja {{ ticket.number }}", "message": "Brak reakcji."},
                {"type": "set_priority", "priority": 3},
                {"type": "comment", "message": "Eskalowano automatycznie.", "internal": True},
            ],
        )
        defaults.update(kwargs)
        return self.rule(**defaults)

    def make_ticket(self, created):
        ticket = tickets.create_ticket(
            self.reporter, ticket_type=self.failure, asset=self.ac_old, title="Nie chłodzi"
        )
        Ticket.objects.filter(pk=ticket.pk).update(
            created_at=created, state_changed_at=created, last_activity_at=created
        )
        process_jobs()
        mail.outbox.clear()
        ticket.refresh_from_db()
        return ticket

    def test_escalates_after_business_hours_once(self):
        rule = self.escalation()
        ticket = self.make_ticket(at(2026, 12, 4, 14, 0))  # piątek 14:00

        engine.run_timers(now=at(2026, 12, 4, 18, 0))  # tylko 2 h robocze
        self.assertEqual(Ticket.objects.get(pk=ticket.pk).priority, Ticket.Priority.NORMAL)

        engine.run_timers(now=at(2026, 12, 7, 10, 1))  # pn 10:01 = 4 h robocze
        process_jobs()
        ticket.refresh_from_db()
        self.assertEqual(ticket.priority, Ticket.Priority.HIGH)
        # rola:kierownik w zakresie obiektu: kierownik i jan (który i tak widzi zgłoszenie), nie kierownik2.
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["jan@test.local", "k@test.local"])
        self.assertTrue(Comment.objects.filter(author=None, is_internal=True).exists())

        mail.outbox.clear()
        engine.run_timers(now=at(2026, 12, 7, 15, 0))
        process_jobs()
        self.assertEqual(mail.outbox, [])  # raz na wejście w stan
        self.assertEqual(rule.runs.first().skipped, 1)

    def test_paused_state_and_new_state_entry(self):
        self.escalation(condition={})
        ticket = self.make_ticket(at(2026, 12, 1, 9, 0))
        State.objects.filter(workflow=ticket.workflow, code="nowe").update(pauses_sla=True)
        engine.run_timers(now=at(2026, 12, 7, 12, 0))
        process_jobs()
        self.assertEqual(mail.outbox, [])  # stan wstrzymuje SLA

        State.objects.filter(workflow=ticket.workflow, code="nowe").update(pauses_sla=False)
        engine.run_timers(now=at(2026, 12, 7, 12, 0))
        process_jobs()
        self.assertEqual(len(mail.outbox), 2)

    def test_calendar_hours_ignored_when_business_time_off(self):
        self.escalation(business_time=False, timer_minutes=60)
        ticket = self.make_ticket(at(2026, 12, 5, 10, 0))  # sobota
        engine.run_timers(now=at(2026, 12, 5, 11, 30))
        ticket.refresh_from_db()
        self.assertEqual(ticket.priority, Ticket.Priority.HIGH)


class EventRuleTests(RuleFixture):
    def test_critical_ticket_notifies_role_and_extra_address(self):
        self.rule(
            name="Awaria krytyczna",
            trigger=Rule.Trigger.EVENT,
            event=Rule.Event.TICKET_CREATED,
            condition={">=": [{"var": "ticket.priority"}, 4]},
            actions=[
                {
                    "type": "notify",
                    "recipients": "rola:kierownik, email:dyzur@test.local, uzytkownik:kierownik2",
                    "subject": "KRYTYCZNE {{ ticket.number }}: {{ ticket.title }}",
                    "message": "Obiekt: {{ asset.name }}",
                }
            ],
        )
        tickets.create_ticket(self.reporter, ticket_type=self.failure, asset=self.ac_old, title="Zwykłe")
        process_jobs()
        self.assertEqual(mail.outbox, [])
        tickets.create_ticket(
            self.reporter, ticket_type=self.failure, asset=self.ac_old, title="Pożar", priority=Ticket.Priority.CRITICAL
        )
        process_jobs()
        recipients = sorted(m.to[0] for m in mail.outbox)
        # kierownik2 nie widzi zgłoszeń w Biurze, więc go pomijamy mimo wpisania z loginu.
        self.assertEqual(recipients, ["dyzur@test.local", "jan@test.local", "k@test.local"])
        self.assertTrue(all("KRYTYCZNE" in m.subject for m in mail.outbox))
        self.assertIn("Obiekt: KL-1", mail.outbox[0].body)

    def test_auto_assign_to_company_on_create(self):
        company = Company.objects.create(name="Klima-Serwis")
        self.rule(
            name="Klimatyzatory do serwisu",
            trigger=Rule.Trigger.EVENT,
            event=Rule.Event.TICKET_CREATED,
            object_types=[self.ac_type],
            actions=[{"type": "assign", "company": "Klima-Serwis"}, {"type": "transition", "transition": "Przyjmij"}],
        )
        ticket = tickets.create_ticket(self.reporter, ticket_type=self.failure, asset=self.ac_old, title="Hałas")
        process_jobs()
        ticket.refresh_from_db()
        self.assertEqual(ticket.assignee_company, company)
        self.assertEqual(ticket.state.code, "w_realizacji")

    def test_rule_loop_is_stopped(self):
        # Reguła zmienia obiekt, co znowu wywołuje „zmieniono obiekt” – łańcuch musi się zatrzymać.
        self.rule(
            name="Pętla",
            trigger=Rule.Trigger.EVENT,
            event=Rule.Event.ASSET_UPDATED,
            object_types=[self.ac_type],
            actions=[{"type": "set_attribute", "attribute": "okres_przegladu", "value": "{{ asset.attributes.okres_przegladu|add:1 }}"}],
        )
        self.ac_new.name = "KL-2b"
        self.ac_new.save()
        with self.assertLogs("apps.automation", "WARNING"):
            for _ in range(10):
                if not process_jobs():
                    break
        self.ac_new.refresh_from_db()
        self.assertEqual(self.ac_new.attributes["okres_przegladu"], 183)  # głębokość 0, 1, 2 – potem stop
        self.assertFalse(Job.objects.filter(status=Job.Status.PENDING).exists())


class RuleEditorTests(RuleFixture):
    def test_create_rule_through_editor_and_simulate(self):
        admin = User.objects.create_superuser("admin", password="x")
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("automation:rule_create")).status_code, 200)
        data = {
            "name": "Przegląd",
            "is_active": "on",
            "trigger": "schedule",
            "target": "asset",
            "frequency": "daily",
            "at_time": "06:00",
            "object_types": [self.ac_type.pk],
            "condition_mode": "and",
            "max_actions_per_run": 50,
            "cond-TOTAL_FORMS": 1,
            "cond-INITIAL_FORMS": 0,
            "cond-0-field": "asset.attributes.ostatni_przeglad",
            "cond-0-op": "days_since_ge",
            "cond-0-value": "@asset.attributes.okres_przegladu",
            "act-TOTAL_FORMS": 1,
            "act-INITIAL_FORMS": 0,
            "act-0-type": "create_ticket",
            "act-0-ticket_type": "przeglad",
            "act-0-title": "Przegląd {{ asset.name }}",
            "act-0-skip_if_open": "on",
            "simulate": "1",
        }
        response = self.client.post(reverse("automation:rule_create"), data)
        rule = Rule.objects.get(name="Przegląd")
        self.assertRedirects(response, reverse("automation:rule_simulate", args=[rule.pk]))
        self.assertIsNotNone(rule.next_run_at)
        self.assertEqual(rule.actions, [{"type": "create_ticket", "ticket_type": "przeglad", "title": "Przegląd {{ asset.name }}", "skip_if_open": True}])
        page = self.client.get(reverse("automation:rule_simulate", args=[rule.pk])).content.decode()
        self.assertIn("KL-1", page)
        self.assertNotIn("KL-2", page)
        self.assertFalse(Ticket.objects.exists())
        # edytor ponownie wyświetla zapisane wiersze i akcje
        page = self.client.get(reverse("automation:rule_edit", args=[rule.pk])).content.decode()
        self.assertIn("asset.attributes.ostatni_przeglad", page)

    def test_invalid_action_is_rejected(self):
        admin = User.objects.create_superuser("admin", password="x")
        self.client.force_login(admin)
        data = {
            "name": "Zła",
            "trigger": "event",
            "event": "ticket.created",
            "target": "ticket",
            "condition_mode": "and",
            "max_actions_per_run": 50,
            "cond-TOTAL_FORMS": 0,
            "cond-INITIAL_FORMS": 0,
            "act-TOTAL_FORMS": 1,
            "act-INITIAL_FORMS": 0,
            "act-0-type": "notify",
            "act-0-subject": "Bez odbiorców",
            "advanced_condition": '{"exec": 1}',
        }
        response = self.client.post(reverse("automation:rule_create"), data)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Rule.objects.exists())
        self.assertIn("advanced_condition", response.context["form"].errors)
        self.assertTrue(response.context["actions"].forms[0].non_field_errors())

    def test_requires_config_permission(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("automation:rule_list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("automation:queue")).status_code, 403)
