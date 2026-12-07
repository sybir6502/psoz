from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.access import permissions as perms
from apps.access.models import Role, RoleAssignment
from apps.accounts.models import Company, User
from apps.activity.models import Comment
from apps.automation.jobs import process_jobs
from apps.automation.models import Job
from apps.catalog.models import Asset, ObjectType
from apps.tickets import services
from apps.tickets.models import State, Ticket, TicketType, Transition, Workflow


class TicketFixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        t = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        cls.site = Asset.objects.create(object_type=t, name="Zakład")
        cls.hall_a = Asset.objects.create(object_type=t, name="Hala A", parent=cls.site)
        cls.hall_b = Asset.objects.create(object_type=t, name="Hala B", parent=cls.site)

        cls.workflow = services.create_workflow("awarie", "Awarie")
        services.publish_workflow(cls.workflow)
        cls.workflow.refresh_from_db()
        cls.ttype = TicketType.objects.create(code="awaria", name="Awaria", workflow_code="awarie")

        reporter_role = Role.objects.create(
            code="pracownik", name="Pracownik", permissions=[perms.TICKET_CREATE, perms.TICKET_VIEW]
        )
        tech_role = Role.objects.create(
            code="technik", name="Technik", permissions=[perms.TICKET_HANDLE, perms.TICKET_CREATE, perms.INTERNAL_VIEW]
        )
        cls.company = Company.objects.create(name="Serwis")
        cls.reporter = User.objects.create_user("zglaszajacy", email="z@test.local")
        cls.tech = User.objects.create_user("technik", email="t@test.local")
        cls.tech_b = User.objects.create_user("technik_b", email="tb@test.local")
        cls.external = User.objects.create_user("serwisant", email="s@serwis.local", company=cls.company)
        cls.outsider = User.objects.create_user("obcy", email="o@test.local")
        RoleAssignment.objects.create(role=reporter_role, user=cls.reporter, scope=cls.hall_a)
        RoleAssignment.objects.create(role=tech_role, user=cls.tech, scope=cls.site)
        RoleAssignment.objects.create(role=tech_role, user=cls.tech_b, scope=cls.hall_b)

    def transition(self, name):
        return Transition.objects.get(workflow=self.workflow, name=name)

    def new_ticket(self, **kwargs):
        defaults = {"ticket_type": self.ttype, "asset": self.hall_a, "title": "Cieknie dach", "description": "Nad linią 3"}
        defaults.update(kwargs)
        return services.create_ticket(self.reporter, **defaults)


class WorkflowTests(TestCase):
    def test_default_workflow_is_valid_and_published(self):
        workflow = services.create_workflow("test", "Test")
        self.assertEqual(services.validate_workflow(workflow), [])
        services.publish_workflow(workflow)
        workflow.refresh_from_db()
        self.assertEqual(workflow.status, Workflow.Status.PUBLISHED)

    def test_validation_finds_problems(self):
        workflow = services.create_workflow("test", "Test")
        State.objects.create(workflow=workflow, code="sierota", name="Sierota")
        workflow.states.filter(code="nowe").update(is_initial=False)
        problems = " ".join(services.validate_workflow(workflow))
        self.assertIn("dokładnie jeden stan początkowy", problems)
        self.assertIn("Sierota", problems)
        with self.assertRaises(ValidationError):
            services.publish_workflow(workflow)

    def test_new_version_keeps_old_for_open_tickets(self):
        v1 = services.create_workflow("test", "Test")
        services.publish_workflow(v1)
        draft = services.create_draft(v1)
        self.assertEqual((draft.version, draft.status), (2, Workflow.Status.DRAFT))
        self.assertEqual(draft.states.count(), v1.states.count())
        self.assertEqual(draft.transitions.count(), v1.transitions.count())
        self.assertTrue(all(t.from_state.workflow_id == draft.pk for t in draft.transitions.all()))
        with self.assertRaises(ValidationError):
            services.create_draft(v1)  # tylko jeden szkic naraz
        services.publish_workflow(draft)
        v1.refresh_from_db()
        self.assertEqual(v1.status, Workflow.Status.ARCHIVED)


class TicketLifecycleTests(TicketFixture):
    def test_create_assigns_number_and_initial_state(self):
        first = self.new_ticket()
        second = self.new_ticket()
        self.assertEqual(first.state.code, "nowe")
        self.assertEqual(first.workflow, self.workflow)
        self.assertNotEqual(first.number, second.number)
        self.assertRegex(first.number, r"^\d{4}-\d{5}$")
        self.assertEqual(first.events.get().kind, "created")

    def test_create_requires_permission_on_asset(self):
        with self.assertRaises(PermissionDenied):
            self.new_ticket(asset=self.hall_b)

    def test_type_limited_to_object_types(self):
        other = ObjectType.objects.create(code="inny", name="Inny")
        self.ttype.object_types.add(other)
        with self.assertRaises(ValidationError):
            self.new_ticket()

    def test_transition_permissions(self):
        ticket = self.new_ticket()
        accept = self.transition("Przyjmij")
        with self.assertRaises(PermissionDenied):
            services.perform_transition(self.reporter, ticket, accept)
        with self.assertRaises(PermissionDenied):
            services.perform_transition(self.tech_b, ticket, accept)  # technik z innej hali
        ticket = services.perform_transition(self.tech, ticket, accept)
        self.assertEqual(ticket.state.code, "w_realizacji")
        # Przejście z innego stanu niż bieżący jest niedostępne.
        with self.assertRaises(ValidationError):
            services.perform_transition(self.tech, ticket, accept)

    def test_required_comment_and_closing(self):
        ticket = self.new_ticket()
        services.perform_transition(self.tech, ticket, self.transition("Przyjmij"))
        finish = self.transition("Zakończ")
        with self.assertRaises(ValidationError):
            services.perform_transition(self.tech, ticket, finish, comment="  ")
        ticket = services.perform_transition(self.tech, ticket, finish, comment="Uszczelnione")
        self.assertTrue(ticket.is_closed)
        self.assertIsNotNone(ticket.closed_at)
        self.assertEqual(Comment.objects.for_entity(ticket).get().body, "Uszczelnione")

    def test_reporter_can_reopen(self):
        ticket = self.new_ticket()
        services.perform_transition(self.tech, ticket, self.transition("Odrzuć"), comment="Duplikat")
        ticket = services.perform_transition(
            self.reporter, ticket, self.transition("Otwórz ponownie"), comment="To nie duplikat"
        )
        self.assertEqual(ticket.state.code, "w_realizacji")
        self.assertIsNone(ticket.closed_at)

    def test_require_assignee(self):
        accept = self.transition("Przyjmij")
        accept.require_assignee = True
        accept.save()
        ticket = self.new_ticket()
        with self.assertRaises(ValidationError):
            services.perform_transition(self.tech, ticket, accept)
        services.assign(self.tech, ticket, assignee=self.tech)
        services.perform_transition(self.tech, ticket, accept)

    def test_external_company_sees_and_handles_only_assigned(self):
        ticket = self.new_ticket()
        other = self.new_ticket(title="Inne")
        self.assertFalse(services.can_view(self.external, ticket))
        services.assign(self.tech, ticket, company=self.company)
        self.assertEqual(list(services.tickets_for(self.external)), [ticket])
        self.assertFalse(services.can_view(self.external, other))
        self.assertTrue(services.can_handle(self.external, ticket))
        self.assertFalse(services.can_see_internal(self.external, ticket))
        services.perform_transition(self.external, ticket, self.transition("Przyjmij"))
        with self.assertRaises(PermissionDenied):
            services.perform_transition(
                self.external, ticket, self.transition("Wstrzymaj"), comment="x", comment_internal=True
            )

    def test_visibility(self):
        ticket = self.new_ticket()
        self.assertTrue(services.can_view(self.reporter, ticket))
        self.assertTrue(services.can_view(self.tech, ticket))
        self.assertFalse(services.can_view(self.tech_b, ticket))
        self.assertFalse(services.can_view(self.outsider, ticket))
        self.assertEqual(services.tickets_for(self.outsider).count(), 0)

    def test_assign_requires_handle_permission(self):
        ticket = self.new_ticket()
        with self.assertRaises(PermissionDenied):
            services.assign(self.reporter, ticket, assignee=self.reporter)


@override_settings(PSOZ_BASE_URL="https://psoz.test")
class NotificationTests(TicketFixture):
    """E-maile idą przez kolejkę zadań; process_jobs() robi to, co worker."""

    def test_created_notifies_nobody_but_assigned_later(self):
        ticket = self.new_ticket()
        process_jobs()
        self.assertEqual(len(mail.outbox), 0)  # zgłaszający jest autorem, nikt inny nie jest przypisany
        services.assign(self.tech, ticket, assignee=self.tech_b)
        process_jobs()
        # technik_b nie ma uprawnień do Hali A, ale jest przypisany, więc widzi zgłoszenie.
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["tb@test.local", "z@test.local"])
        self.assertIn(ticket.number, mail.outbox[0].subject)
        self.assertIn(f"https://psoz.test/zgloszenia/{ticket.number}/", mail.outbox[0].body)

    def test_each_recipient_gets_own_message_and_actor_is_skipped(self):
        ticket = self.new_ticket()
        services.assign(self.tech, ticket, assignee=self.tech, company=self.company)
        process_jobs()
        mail.outbox.clear()
        services.perform_transition(self.tech, ticket, self.transition("Przyjmij"))
        process_jobs()
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["s@serwis.local", "z@test.local"])
        self.assertTrue(all(len(m.to) == 1 for m in mail.outbox))

    def test_internal_comment_not_sent_to_external_or_reporter(self):
        ticket = self.new_ticket()
        services.assign(self.tech, ticket, assignee=self.tech_b, company=self.company)
        process_jobs()
        mail.outbox.clear()
        services.perform_transition(
            self.tech, ticket, self.transition("Przyjmij"), comment="Tajne: koszt 5000 zł", comment_internal=True
        )
        process_jobs()
        # reporter nie ma internal.view, firma zewnętrzna nigdy; technik_b ma internal.view tylko w Hali B.
        self.assertEqual(mail.outbox, [])

    def test_smtp_failure_is_retried_and_does_not_break_operation(self):
        ticket = self.new_ticket()
        with override_settings(EMAIL_BACKEND="apps.tickets.tests.test_tickets.BrokenBackend"):
            services.assign(self.tech, ticket, assignee=self.tech)
            with self.assertLogs("apps.automation", "WARNING"):
                process_jobs()
        ticket.refresh_from_db()
        self.assertEqual(ticket.assignee, self.tech)
        job = Job.objects.get(kind="send_email")
        self.assertEqual((job.status, job.attempts), (Job.Status.PENDING, 1))
        self.assertIn("SMTP nie działa", job.last_error)
        # Po naprawie SMTP ponowienie (gdy nadejdzie jego czas) wysyła wiadomość.
        process_jobs(now=job.run_at)
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.DONE)
        self.assertEqual(len(mail.outbox), 1)


class BrokenBackend:
    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise OSError("SMTP nie działa")


class TicketViewTests(TicketFixture):
    def test_full_flow_through_views(self):
        self.client.force_login(self.reporter)
        response = self.client.post(
            reverse("tickets:ticket_create") + f"?obiekt={self.hall_a.pk}",
            {
                "asset": self.hall_a.pk,
                "ticket_type": self.ttype.pk,
                "title": "Nie działa brama",
                "description": "",
                "priority": 3,
            },
        )
        ticket = Ticket.objects.get(title="Nie działa brama")
        self.assertRedirects(response, ticket.get_absolute_url())
        page = self.client.get(ticket.get_absolute_url()).content.decode()
        self.assertNotIn("Przyjmij", page)  # zgłaszający nie ma tego przejścia

        self.client.force_login(self.tech)
        page = self.client.get(ticket.get_absolute_url()).content.decode()
        self.assertIn("Przyjmij", page)
        accept = self.transition("Przyjmij")
        self.client.post(
            reverse("tickets:ticket_transition", args=[ticket.number, accept.pk]),
            {f"t{accept.pk}-transition": accept.pk, f"t{accept.pk}-comment": "Jadę"},
        )
        ticket.refresh_from_db()
        self.assertEqual(ticket.state.code, "w_realizacji")

    def test_detail_forbidden_for_outsider(self):
        ticket = self.new_ticket()
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(ticket.get_absolute_url()).status_code, 403)

    def test_list_filters(self):
        mine = self.new_ticket(title="Moje")
        self.new_ticket(title="Nie moje")
        services.assign(self.tech, mine, assignee=self.tech)
        self.client.force_login(self.tech)
        page = self.client.get(reverse("tickets:ticket_list"), {"scope": "mine"}).content.decode()
        self.assertIn("Moje", page)
        self.assertNotIn("Nie moje", page)

    def test_config_requires_global_role(self):
        self.client.force_login(self.tech)
        self.assertEqual(self.client.get(reverse("tickets:config")).status_code, 403)
        admin_role = Role.objects.create(code="admin", name="Admin", permissions=[perms.CONFIG_MANAGE])
        RoleAssignment.objects.create(role=admin_role, user=self.tech, scope=self.site)
        self.assertEqual(self.client.get(reverse("tickets:config")).status_code, 403)  # rola z zakresem nie wystarcza
        RoleAssignment.objects.create(role=admin_role, user=self.tech, scope=None)
        self.assertEqual(self.client.get(reverse("tickets:config")).status_code, 200)

    def test_published_workflow_cannot_be_edited_via_post(self):
        admin = User.objects.create_superuser("admin", password="x")
        self.client.force_login(admin)
        url = reverse("tickets:workflow_edit", args=[self.workflow.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {"name": "Zmienione"})
        self.workflow.refresh_from_db()
        self.assertEqual(self.workflow.name, "Awarie")

    def test_workflow_editor_save_and_publish(self):
        admin = User.objects.create_superuser("admin", password="x")
        self.client.force_login(admin)
        self.client.post(reverse("tickets:workflow_new_version", args=[self.workflow.pk]))
        draft = Workflow.objects.get(code="awarie", status=Workflow.Status.DRAFT)
        url = reverse("tickets:workflow_edit", args=[draft.pk])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)

        data = {"name": "Awarie v2", "description": ""}
        for prefix, formset in (("states", page.context["states"]), ("trans", page.context["transitions"])):
            data[f"{prefix}-TOTAL_FORMS"] = str(len(formset.forms))
            data[f"{prefix}-INITIAL_FORMS"] = str(len(formset.forms))
            data[f"{prefix}-MIN_NUM_FORMS"] = "0"
            data[f"{prefix}-MAX_NUM_FORMS"] = "1000"
            for i, form in enumerate(formset.forms):
                for name, field in form.fields.items():
                    value = form[name].value()
                    if isinstance(value, bool):
                        if value:
                            data[f"{prefix}-{i}-{name}"] = "on"
                    elif value is not None:
                        data[f"{prefix}-{i}-{name}"] = value
        data["publish"] = "1"
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual((draft.name, draft.status), ("Awarie v2", Workflow.Status.PUBLISHED))
        self.assertEqual(self.ttype.current_workflow(), draft)
