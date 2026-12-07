from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.catalog.models import Asset, ObjectType


class AuditTests(TestCase):
    def test_create_update_delete_are_logged(self):
        t = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        asset = Asset.objects.create(object_type=t, name="Hala")
        asset.name = "Hala główna"
        asset.save()
        asset_id = str(asset.pk)  # delete() zeruje pk instancji
        asset.delete()

        events = list(AuditEvent.objects.filter(object_id=asset_id).order_by("id"))
        self.assertEqual([e.action for e in events], ["create", "update", "delete"])
        self.assertEqual(events[1].changes, {"name": ["Hala", "Hala główna"]})

    def test_save_without_changes_is_not_logged(self):
        t = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        asset = Asset.objects.create(object_type=t, name="Hala")
        asset.save()
        self.assertEqual(AuditEvent.objects.filter(object_id=str(asset.pk)).count(), 1)

    def test_password_is_never_logged(self):
        user = User.objects.create_user("ania", password="tajne-haslo-123")
        user.set_password("inne-haslo-456")
        user.save()
        for event in AuditEvent.objects.filter(object_id=str(user.pk)):
            self.assertNotIn("password", event.changes)

    def test_login_success_and_failure_with_actor_and_ip(self):
        User.objects.create_user("ania", password="tajne-haslo-123")
        self.client.post(reverse("login"), {"username": "ania", "password": "zle"}, REMOTE_ADDR="10.0.0.5")
        self.client.post(reverse("login"), {"username": "ania", "password": "tajne-haslo-123"}, REMOTE_ADDR="10.0.0.5")
        failed = AuditEvent.objects.get(action="login_failed")
        ok = AuditEvent.objects.get(action="login")
        self.assertEqual(failed.object_repr, "login: ania")
        self.assertEqual((ok.actor_name, ok.ip_address), ("ania", "10.0.0.5"))

    def test_changes_made_in_request_have_actor(self):
        admin = User.objects.create_superuser("admin", password="x")
        self.client.force_login(admin)
        self.client.post(
            reverse("admin:catalog_objecttype_add"),
            {
                "code": "budynek",
                "name": "Budynek",
                "order": 0,
                "is_active": "on",
                "attribute_definitions-TOTAL_FORMS": "0",
                "attribute_definitions-INITIAL_FORMS": "0",
            },
        )
        event = AuditEvent.objects.get(action="create", object_repr="Budynek")
        self.assertEqual(event.actor, admin)
