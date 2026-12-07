from django.test import TestCase
from django.urls import reverse

from apps.access import permissions as perms
from apps.access.models import Role, RoleAssignment
from apps.accounts.models import Company, User
from apps.activity.models import Comment
from apps.ideas.models import Idea


class IdeaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.jan = User.objects.create_user("jan")
        cls.ola = User.objects.create_user("ola")
        cls.boss = User.objects.create_user("szef")
        role = Role.objects.create(code="konf", name="Konfiguracja", permissions=[perms.CONFIG_MANAGE])
        RoleAssignment.objects.create(role=role, user=cls.boss)
        cls.external = User.objects.create_user("serwis", company=Company.objects.create(name="Serwis"))

    def create(self, user, title="Eksport do Excela"):
        self.client.force_login(user)
        response = self.client.post(
            reverse("ideas:idea_create"), {"title": title, "description": "Chcę wyeksportować listę zgłoszeń."}
        )
        idea = Idea.objects.get(title=title)
        self.assertRedirects(response, idea.get_absolute_url())
        return idea

    def test_any_user_can_propose_and_it_is_stored(self):
        idea = self.create(self.jan)
        self.assertEqual((idea.author, idea.status), (self.jan, Idea.Status.NEW))
        self.assertEqual(list(idea.supporters.all()), [self.jan])  # autor od razu popiera
        self.client.force_login(self.ola)
        self.assertContains(self.client.get(reverse("ideas:idea_list")), "Eksport do Excela")

    def test_support_toggle_and_sorting(self):
        first = self.create(self.jan, "Pierwsza")
        second = self.create(self.jan, "Druga")
        self.client.force_login(self.ola)
        self.client.post(reverse("ideas:idea_support", args=[first.pk]))
        self.assertEqual(first.supporters.count(), 2)
        response = self.client.get(reverse("ideas:idea_list"))
        self.assertEqual([i.pk for i in response.context["ideas"]], [first.pk, second.pk])
        self.client.post(reverse("ideas:idea_support", args=[first.pk]), {"next": "list"})
        self.assertEqual(first.supporters.count(), 1)

    def test_author_edits_until_decision(self):
        idea = self.create(self.jan)
        url = idea.get_absolute_url()
        self.client.post(url, {"edit": "1", "edit-title": "Eksport CSV", "edit-description": "Opis"})
        idea.refresh_from_db()
        self.assertEqual(idea.title, "Eksport CSV")
        self.client.force_login(self.ola)  # ktoś inny nie poprawi
        self.assertEqual(self.client.post(url, {"edit": "1", "edit-title": "X", "edit-description": "Y"}).status_code, 403)

        self.client.force_login(self.boss)
        self.client.post(url, {"decide": "1", "decide-status": "planned", "decide-response": "Zrobimy w etapie 3."})
        idea.refresh_from_db()
        self.assertEqual((idea.status, idea.decided_by), (Idea.Status.PLANNED, self.boss))
        self.client.force_login(self.jan)
        response = self.client.get(url)
        self.assertContains(response, "Zrobimy w etapie 3.")
        self.assertIsNone(response.context["edit_form"])

    def test_only_managers_decide(self):
        idea = self.create(self.jan)
        self.client.force_login(self.ola)
        response = self.client.post(idea.get_absolute_url(), {"decide": "1", "decide-status": "rejected"})
        self.assertEqual(response.status_code, 403)
        idea.refresh_from_db()
        self.assertEqual(idea.status, Idea.Status.NEW)

    def test_status_filter(self):
        idea = self.create(self.jan)
        Idea.objects.filter(pk=idea.pk).update(status=Idea.Status.DONE)
        url = reverse("ideas:idea_list")
        self.assertNotContains(self.client.get(url), "Eksport do Excela")  # domyślnie tylko otwarte
        self.assertContains(self.client.get(url, {"status": "done"}), "Eksport do Excela")

    def test_external_users_see_only_own(self):
        internal = self.create(self.jan, "Wewnętrzna")
        own = self.create(self.external, "Od serwisu")
        response = self.client.get(reverse("ideas:idea_list"))
        self.assertEqual([i.pk for i in response.context["ideas"]], [own.pk])
        self.assertEqual(self.client.get(internal.get_absolute_url()).status_code, 403)
        self.client.force_login(self.jan)
        self.assertContains(self.client.get(reverse("ideas:idea_list")), "Od serwisu")

    def test_comments(self):
        idea = self.create(self.jan)
        self.client.force_login(self.ola)
        self.client.post(reverse("activity:add_comment", args=["idea", idea.pk]), {"body": "Też by mi się przydało"})
        self.assertEqual(Comment.objects.for_entity(idea).get().author, self.ola)
        self.assertContains(self.client.get(idea.get_absolute_url()), "Też by mi się przydało")
