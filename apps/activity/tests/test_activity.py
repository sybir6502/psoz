import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.access import permissions as perms
from apps.access.models import Role, RoleAssignment
from apps.accounts.models import Company, User
from apps.activity.models import Attachment, Comment
from apps.catalog.models import Asset, ObjectType

MEDIA = tempfile.mkdtemp(prefix="psoz-test-media-")


@override_settings(MEDIA_ROOT=MEDIA, PSOZ_MAX_UPLOAD_MB=1)
class ActivityTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        t = ObjectType.objects.create(code="lokalizacja", name="Lokalizacja")
        cls.asset = Asset.objects.create(object_type=t, name="Kotłownia")
        cls.other = Asset.objects.create(object_type=t, name="Magazyn")
        staff = Role.objects.create(code="staff", name="Pracownik", permissions=[perms.ASSET_VIEW, perms.INTERNAL_VIEW])
        viewer = Role.objects.create(code="podglad", name="Podgląd", permissions=[perms.ASSET_VIEW])
        cls.employee = User.objects.create_user("pracownik")
        cls.external = User.objects.create_user("serwis", company=Company.objects.create(name="Serwis"))
        cls.external_with_internal = User.objects.create_user(
            "serwis2", company=Company.objects.get(name="Serwis")
        )
        RoleAssignment.objects.create(role=staff, user=cls.employee, scope=cls.asset)
        RoleAssignment.objects.create(role=viewer, user=cls.external, scope=cls.asset)
        # Nawet z rolą „internal.view” firma zewnętrzna nie widzi wpisów wewnętrznych.
        RoleAssignment.objects.create(role=staff, user=cls.external_with_internal, scope=cls.asset)

    def comment_url(self, asset):
        return reverse("activity:add_comment", args=["asset", asset.pk])

    def upload_url(self, asset):
        return reverse("activity:add_attachment", args=["asset", asset.pk])

    def test_comment_and_internal_visibility(self):
        self.client.force_login(self.employee)
        self.client.post(self.comment_url(self.asset), {"body": "Publiczny"})
        self.client.post(self.comment_url(self.asset), {"body": "Wewnętrzny", "is_internal": "on"})
        self.assertEqual(Comment.objects.for_entity(self.asset).count(), 2)

        for user in (self.external, self.external_with_internal):
            self.client.force_login(user)
            page = self.client.get(self.asset.get_absolute_url()).content.decode()
            self.assertIn("Publiczny", page)
            self.assertNotIn("Wewnętrzny", page)

    def test_external_cannot_post_internal(self):
        self.client.force_login(self.external_with_internal)
        response = self.client.post(self.comment_url(self.asset), {"body": "x", "is_internal": "on"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Comment.objects.exists())

    def test_no_access_to_entity(self):
        self.client.force_login(self.employee)
        self.assertEqual(self.client.post(self.comment_url(self.other), {"body": "x"}).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("activity:add_comment", args=["user", self.employee.pk]), {"body": "x"}).status_code,
            404,
        )

    def test_attachment_upload_and_download_permissions(self):
        self.client.force_login(self.employee)
        self.client.post(
            self.upload_url(self.asset),
            {"file": SimpleUploadedFile("schemat.pdf", b"%PDF-1.4 test", content_type="application/pdf")},
        )
        self.client.post(
            self.upload_url(self.asset),
            {"file": SimpleUploadedFile("koszty.xlsx", b"tajne"), "is_internal": "on"},
        )
        public = Attachment.objects.get(original_name="schemat.pdf")
        internal = Attachment.objects.get(original_name="koszty.xlsx")
        self.assertNotIn("schemat", public.file.name)  # nazwa na dysku jest losowa

        response = self.client.get(reverse("activity:download", args=[public.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4 test")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

        self.client.force_login(self.external)
        self.assertEqual(self.client.get(reverse("activity:download", args=[public.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("activity:download", args=[internal.pk])).status_code, 403)

        outsider = User.objects.create_user("obcy")
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(reverse("activity:download", args=[public.pk])).status_code, 403)

    def test_upload_size_limit(self):
        self.client.force_login(self.employee)
        big = SimpleUploadedFile("duzy.bin", b"x" * (1024 * 1024 + 1))
        self.client.post(self.upload_url(self.asset), {"file": big})
        self.assertFalse(Attachment.objects.exists())
