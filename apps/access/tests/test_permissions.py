"""Macierz uprawnień: kto widzi co w drzewie obiektów."""

from django.test import TestCase
from django.urls import reverse

from apps.access import permissions as perms
from apps.access import services
from apps.access.models import Role, RoleAssignment
from apps.accounts.models import Company, DirectoryGroup, User
from apps.catalog.models import Asset, ObjectType


class PermissionMatrixTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        t = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        cls.warszawa = Asset.objects.create(object_type=t, name="Warszawa")
        cls.w_b1 = Asset.objects.create(object_type=t, name="W-B1", parent=cls.warszawa)
        cls.w_b1_room = Asset.objects.create(object_type=t, name="W-B1-101", parent=cls.w_b1)
        cls.w_b2 = Asset.objects.create(object_type=t, name="W-B2", parent=cls.warszawa)
        cls.krakow = Asset.objects.create(object_type=t, name="Kraków")
        cls.k_b1 = Asset.objects.create(object_type=t, name="K-B1", parent=cls.krakow)

        cls.viewer = Role.objects.create(code="podglad", name="Podgląd", permissions=[perms.ASSET_VIEW])
        cls.technician = Role.objects.create(
            code="technik", name="Technik", permissions=[perms.ASSET_EDIT, perms.TICKET_HANDLE]
        )

        cls.group = DirectoryGroup.objects.create(dn="CN=PSOZ-Krakow,OU=Grupy,DC=firma,DC=local", name="PSOZ Kraków")
        cls.company = Company.objects.create(name="Serwis Klima Sp. z o.o.")

        cls.alice = User.objects.create_user("alice", password="x")  # rola osobista na W-B1
        cls.bob = User.objects.create_user("bob", password="x")  # przez grupę AD: Kraków
        cls.bob.directory_groups.add(cls.group)
        cls.carol = User.objects.create_user("carol", password="x", company=cls.company)  # firma: W-B2
        cls.dave = User.objects.create_user("dave", password="x")  # globalny podgląd
        cls.eve = User.objects.create_user("eve", password="x")  # brak ról
        cls.admin = User.objects.create_superuser("admin", password="x")

        RoleAssignment.objects.create(role=cls.technician, user=cls.alice, scope=cls.w_b1)
        RoleAssignment.objects.create(role=cls.viewer, directory_group=cls.group, scope=cls.krakow)
        RoleAssignment.objects.create(role=cls.technician, company=cls.company, scope=cls.w_b2)
        RoleAssignment.objects.create(role=cls.viewer, user=cls.dave, scope=None)

    def visible(self, user, code=perms.ASSET_VIEW):
        return set(services.assets_for(user, code).values_list("name", flat=True))

    def test_matrix_view(self):
        expected = {
            "alice": {"W-B1", "W-B1-101"},
            "bob": {"Kraków", "K-B1"},
            "carol": {"W-B2"},
            "dave": {"Warszawa", "W-B1", "W-B1-101", "W-B2", "Kraków", "K-B1"},
            "eve": set(),
            "admin": {"Warszawa", "W-B1", "W-B1-101", "W-B2", "Kraków", "K-B1"},
        }
        for username, names in expected.items():
            with self.subTest(user=username):
                self.assertEqual(self.visible(User.objects.get(username=username)), names)

    def test_matrix_edit(self):
        self.assertEqual(self.visible(self.alice, perms.ASSET_EDIT), {"W-B1", "W-B1-101"})
        self.assertEqual(self.visible(self.bob, perms.ASSET_EDIT), set())
        self.assertEqual(self.visible(self.dave, perms.ASSET_EDIT), set())

    def test_has_perm_inherits_down_not_up(self):
        self.assertTrue(services.has_perm(self.alice, perms.ASSET_EDIT, self.w_b1_room))
        self.assertFalse(services.has_perm(self.alice, perms.ASSET_VIEW, self.warszawa))
        self.assertFalse(services.has_perm(self.alice, perms.ASSET_VIEW, self.w_b2))

    def test_implied_permissions(self):
        # Technik ma ticket.handle, więc ma też ticket.view; edycja obiektu daje podgląd.
        self.assertTrue(services.has_perm(self.alice, perms.TICKET_VIEW, self.w_b1))
        self.assertTrue(services.has_perm(self.alice, perms.ASSET_VIEW, self.w_b1))

    def test_django_has_perm_integration(self):
        self.assertTrue(self.alice.has_perm(perms.ASSET_EDIT, self.w_b1_room))
        self.assertFalse(self.alice.has_perm(perms.ASSET_EDIT, self.krakow))
        self.assertFalse(self.eve.has_perm(perms.ASSET_VIEW))

    def test_inactive_user_has_nothing(self):
        self.dave.is_active = False
        self.assertEqual(self.visible(self.dave), set())

    def test_group_membership_removed(self):
        bob = User.objects.get(pk=self.bob.pk)
        bob.directory_groups.clear()
        self.assertEqual(self.visible(bob), set())

    def test_moving_asset_changes_access(self):
        self.w_b2.parent = self.krakow
        self.w_b2.save()
        bob = User.objects.get(pk=self.bob.pk)
        self.assertIn("W-B2", self.visible(bob))

    def test_assignment_requires_one_principal(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            RoleAssignment(role=self.viewer, user=self.eve, company=self.company).full_clean()


class AssetViewPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        t = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        cls.site = Asset.objects.create(object_type=t, name="Zakład")
        cls.building = Asset.objects.create(object_type=t, name="Hala A", parent=cls.site)
        cls.other = Asset.objects.create(object_type=t, name="Hala B", parent=cls.site)
        role = Role.objects.create(code="podglad", name="Podgląd", permissions=[perms.ASSET_VIEW])
        cls.user = User.objects.create_user("jan", password="x")
        RoleAssignment.objects.create(role=role, user=cls.user, scope=cls.building)

    def setUp(self):
        self.client.force_login(self.user)

    def test_detail_allowed_and_denied(self):
        self.assertEqual(self.client.get(reverse("catalog:asset_detail", args=[self.building.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("catalog:asset_detail", args=[self.other.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("catalog:asset_detail", args=[self.site.pk])).status_code, 403)

    def test_list_shows_ancestor_without_link_and_hides_siblings(self):
        response = self.client.get(reverse("catalog:asset_list"))
        content = response.content.decode()
        self.assertIn("Hala A", content)
        self.assertIn("Zakład", content)  # przodek: widoczny jako tekst
        self.assertNotIn(self.site.get_absolute_url(), content)  # ale bez linku
        self.assertNotIn("Hala B", content)

    def test_search_only_accessible(self):
        response = self.client.get(reverse("catalog:asset_list"), {"q": "Hala"})
        content = response.content.decode()
        self.assertIn("Hala A", content)
        self.assertNotIn("Hala B", content)

    def test_anonymous_redirected_to_login(self):
        self.client.logout()
        response = self.client.get(reverse("catalog:asset_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
