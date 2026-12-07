import json
import shutil
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from apps.access import permissions as perms
from apps.access.models import Role, RoleAssignment
from apps.activity.models import Attachment
from apps.automation.jobs import process_jobs
from apps.paperless.client import PaperlessClient, PaperlessError
from apps.paperless.models import DocumentLink
from apps.tickets.tests.test_tickets import TicketFixture

MEDIA = tempfile.mkdtemp(prefix="psoz-test-paperless-")
PAPERLESS = {"PSOZ_PAPERLESS_URL": "http://paperless.test", "PSOZ_PAPERLESS_TOKEN": "t", "PSOZ_PAPERLESS_TAGS": ["7"]}


class FakeClient:
    """Paperless w pamięci."""

    def __init__(self):
        self.docs = {12: {"id": 12, "title": "Faktura serwis klimatyzacji", "created": "2026-11-03", "original_file_name": "fv.pdf"}}
        self.uploads = []
        self.tasks = {}

    def search(self, query, page_size=15):
        return [d for d in self.docs.values() if query.lower() in d["title"].lower()]

    def document(self, document_id):
        if int(document_id) not in self.docs:
            raise PaperlessError("Nie ma takiego dokumentu w Paperless (albo brak do niego dostępu).")
        return self.docs[int(document_id)]

    def upload(self, fileobj, filename, title="", tags=()):
        self.uploads.append((filename, fileobj.read(), title, list(tags)))
        self.tasks["task-1"] = {"status": "PENDING", "document_id": None, "message": ""}
        return "task-1"

    def task(self, task_id):
        return self.tasks[task_id]

    def file(self, document_id, variant="preview"):
        response = mock.MagicMock()
        response.headers = {"Content-Type": "application/pdf"}
        response.read.side_effect = [b"%PDF-1.7 test", b""]
        return response


@override_settings(MEDIA_ROOT=MEDIA, **PAPERLESS)
class PaperlessTests(TicketFixture):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        role = Role.objects.create(code="dokumenty", name="Dokumenty", permissions=[perms.DOCUMENTS_LINK])
        RoleAssignment.objects.create(role=role, user=cls.tech, scope=cls.site)

    def setUp(self):
        self.fake = FakeClient()
        patcher = mock.patch("apps.paperless.client.get_client", return_value=self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("apps.paperless.views.get_client", return_value=self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ticket = self.new_ticket()

    def link(self, user, doc_id=12, **extra):
        self.client.force_login(user)
        return self.client.post(
            reverse("paperless:link", args=["ticket", self.ticket.pk]), {"document_id": doc_id, **extra}
        )

    def test_search_and_link(self):
        self.client.force_login(self.tech)
        response = self.client.get(reverse("paperless:search", args=["ticket", self.ticket.pk]), {"q": "faktura"})
        self.assertContains(response, "Faktura serwis klimatyzacji")
        self.link(self.tech)
        link = DocumentLink.objects.get()
        self.assertEqual((link.document_id, link.title, str(link.document_date)), (12, "Faktura serwis klimatyzacji", "2026-11-03"))
        # zgłaszający widzi dokument i może go otworzyć przez PSOZ
        self.client.force_login(self.reporter)
        self.assertContains(self.client.get(self.ticket.get_absolute_url()), "Faktura serwis klimatyzacji")
        response = self.client.get(reverse("paperless:preview", args=[link.pk]))
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.7 test")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_link_requires_permission(self):
        self.client.force_login(self.reporter)
        self.assertEqual(self.client.get(reverse("paperless:search", args=["ticket", self.ticket.pk])).status_code, 403)
        self.assertEqual(self.link(self.reporter).status_code, 403)
        self.assertFalse(DocumentLink.objects.exists())

    def test_link_errors(self):
        self.link(self.tech, doc_id=999)
        self.assertFalse(DocumentLink.objects.exists())
        self.link(self.tech)
        self.link(self.tech)  # drugi raz ten sam
        self.assertEqual(DocumentLink.objects.count(), 1)

    def test_internal_document_hidden(self):
        self.link(self.tech, is_internal="on")
        link = DocumentLink.objects.get()
        self.client.force_login(self.reporter)
        self.assertEqual(list(self.client.get(self.ticket.get_absolute_url()).context["documents"]), [])
        self.assertEqual(self.client.get(reverse("paperless:preview", args=[link.pk])).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("paperless:thumb", args=[link.pk])).status_code, 403)

    def test_unlink(self):
        self.link(self.tech)
        link = DocumentLink.objects.get()
        self.client.force_login(self.reporter)
        self.assertEqual(self.client.post(reverse("paperless:unlink", args=[link.pk])).status_code, 403)
        self.client.force_login(self.tech)
        self.client.post(reverse("paperless:unlink", args=[link.pk]))
        self.assertFalse(DocumentLink.objects.exists())

    def test_send_attachment_through_queue(self):
        attachment = Attachment.objects.create(
            entity=self.ticket, file=SimpleUploadedFile("protokol.pdf", b"PDF!"), original_name="protokol.pdf",
            size=4, uploaded_by=self.tech,
        )
        self.client.force_login(self.tech)
        self.client.post(reverse("paperless:send_attachment", args=[attachment.pk]))
        self.client.post(reverse("paperless:send_attachment", args=[attachment.pk]))  # drugi raz: ostrzeżenie
        link = DocumentLink.objects.get()
        self.assertEqual(link.status, DocumentLink.Status.PENDING)

        process_jobs()  # wysyłka
        self.assertEqual(self.fake.uploads, [("protokol.pdf", b"PDF!", "protokol.pdf", [7])])
        self.fake.tasks["task-1"] = {"status": "SUCCESS", "document_id": 40, "message": ""}
        self.fake.docs[40] = {"id": 40, "title": "Protokół", "created": "2026-12-07", "original_file_name": "protokol.pdf"}
        from django.utils import timezone

        process_jobs(now=timezone.now() + timezone.timedelta(minutes=1))  # sprawdzenie zadania
        link.refresh_from_db()
        self.assertEqual((link.status, link.document_id, link.title), (DocumentLink.Status.LINKED, 40, "Protokół"))

    def test_send_attachment_failure(self):
        attachment = Attachment.objects.create(
            entity=self.ticket, file=SimpleUploadedFile("a.pdf", b"x"), original_name="a.pdf", size=1, uploaded_by=self.tech
        )
        self.client.force_login(self.tech)
        self.client.post(reverse("paperless:send_attachment", args=[attachment.pk]))
        process_jobs()
        self.fake.tasks["task-1"] = {"status": "FAILURE", "document_id": None, "message": "Duplikat dokumentu"}
        from django.utils import timezone

        process_jobs(now=timezone.now() + timezone.timedelta(minutes=1))
        link = DocumentLink.objects.get()
        self.assertEqual((link.status, link.error), (DocumentLink.Status.FAILED, "Duplikat dokumentu"))

    @override_settings(PSOZ_PAPERLESS_URL="")
    def test_disabled_without_configuration(self):
        self.client.force_login(self.tech)
        self.assertNotContains(self.client.get(self.ticket.get_absolute_url()), "Dokumenty (Paperless)")
        self.assertEqual(self.client.get(reverse("paperless:search", args=["ticket", self.ticket.pk])).status_code, 403)


class _Handler(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *args):
        pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.requests.append(("GET", self.path, self.headers.get("Authorization"), b""))
        if self.headers.get("Authorization") != "Token dobry":
            return self._send(401, {"detail": "Invalid token."})
        if self.path.startswith("/api/documents/?"):
            return self._send(200, {"count": 1, "results": [{"id": 5, "title": "Umowa", "created": "2026-01-02T00:00:00+01:00"}]})
        if self.path == "/api/documents/5/":
            return self._send(200, {"id": 5, "title": "Umowa", "created_date": "2026-01-02"})
        if self.path.startswith("/api/tasks/?task_id=abc"):
            return self._send(200, [{"status": "SUCCESS", "related_document": "5", "result": "ok"}])
        return self._send(404, {"detail": "Not found."})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.requests.append(("POST", self.path, self.headers.get("Content-Type"), self.rfile.read(length)))
        return self._send(200, "abc")


class ClientTests(SimpleTestCase):
    """Klient HTTP na prawdziwym (lokalnym) serwerze udającym API Paperless."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        super().tearDownClass()

    def setUp(self):
        _Handler.requests.clear()
        self.client_ = PaperlessClient(self.url, "dobry", timeout=5)

    def test_search_document_task(self):
        self.assertEqual(self.client_.search("umowa"), [{"id": 5, "title": "Umowa", "created": "2026-01-02", "original_file_name": ""}])
        self.assertIn("query=umowa", _Handler.requests[0][1])
        self.assertEqual(self.client_.document(5)["created"], "2026-01-02")
        self.assertEqual(self.client_.task("abc"), {"status": "SUCCESS", "document_id": 5, "message": "ok"})

    def test_upload_multipart(self):
        import io

        task = self.client_.upload(io.BytesIO(b"TRESC"), 'pro"tokol.pdf', title="Protokół", tags=[3, 4])
        self.assertEqual(task, "abc")
        method, path, content_type, body = _Handler.requests[0]
        self.assertEqual((method, path), ("POST", "/api/documents/post_document/"))
        self.assertTrue(content_type.startswith("multipart/form-data; boundary="))
        self.assertIn(b'filename="protokol.pdf"', body)
        self.assertIn(b"TRESC", body)
        self.assertIn("Protokół".encode(), body)
        self.assertEqual(body.count(b'name="tags"'), 2)

    def test_errors(self):
        with self.assertRaisesMessage(PaperlessError, "token"):
            PaperlessClient(self.url, "zly", timeout=5).search("")
        with self.assertRaisesMessage(PaperlessError, "Nie ma takiego dokumentu"):
            self.client_.document(99)
        with self.assertRaises(PaperlessError) as ctx:
            PaperlessClient("http://127.0.0.1:1", "x", timeout=2).search("")
        self.assertTrue(ctx.exception.retry)
