import shutil
import tempfile
from email.message import EmailMessage

from django.test import SimpleTestCase, override_settings

from apps.activity.models import Attachment, Comment
from apps.automation.models import Job
from apps.catalog.models import Asset
from apps.mailin import imap, services
from apps.mailin.models import InboundMessage
from apps.mailin.parsing import Parsed
from apps.tickets.models import Ticket
from apps.tickets.tests.test_tickets import TicketFixture

MEDIA = tempfile.mkdtemp(prefix="psoz-test-mail-")
R = InboundMessage.Result


def mail(subject, body, sender="z@test.local", msg_id=None, headers=None, attachment=None, html=None):
    msg = EmailMessage()
    msg["From"] = f"Zgłaszający <{sender}>"
    msg["To"] = "psoz@test.local"
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id or f"<{abs(hash((subject, body, sender)))}@test.local>"
    for key, value in (headers or {}).items():
        msg[key] = value
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    if attachment:
        msg.add_attachment(attachment[1], maintype="application", subtype="pdf", filename=attachment[0])
    return msg.as_bytes()


class ParsingTests(SimpleTestCase):
    def test_reply_without_quote(self):
        body = "Wymieniłem filtr.\nDziałą.\n\nW dniu 7.12.2026 o 10:00 PSOZ napisał:\n> stara treść\n> Zgłoszenie 2026-00001"
        parsed = Parsed(mail("Re: Nowy komentarz w zgłoszeniu 2026-00001", body))
        self.assertEqual(parsed.ticket_number, "2026-00001")
        self.assertEqual(parsed.reply_text(), "Wymieniłem filtr.\nDziałą.")

    def test_outlook_reply(self):
        body = "OK, jutro.\n\n________________________________\nOd: PSOZ <psoz@test.local>\nWysłano: poniedziałek"
        self.assertEqual(Parsed(mail("ODP: Zgłoszenie 2026-00001: W realizacji", body)).reply_text(), "OK, jutro.")

    def test_html_only(self):
        msg = EmailMessage()
        msg["From"] = "a@b.c"
        msg["Subject"] = "x"
        msg.set_content("<p>Pierwsza<br>druga</p><script>alert(1)</script>", subtype="html")
        self.assertEqual(Parsed(msg.as_bytes()).reply_text(), "Pierwsza\ndruga")

    def test_automatic_messages(self):
        self.assertTrue(Parsed(mail("Out of office", "x", headers={"Auto-Submitted": "auto-replied"})).is_automatic())
        self.assertTrue(Parsed(mail("Undelivered", "x", sender="MAILER-DAEMON@test.local")).is_automatic())
        self.assertTrue(Parsed(mail("x", "x", sender="psoz@test.local")).is_automatic(["psoz@test.local"]))
        self.assertFalse(Parsed(mail("Pytanie", "x")).is_automatic(["psoz@test.local"]))


@override_settings(MEDIA_ROOT=MEDIA, DEFAULT_FROM_EMAIL="psoz@test.local", PSOZ_IMAP_USER="psoz@test.local")
class ProcessTests(TicketFixture):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.ticket = self.new_ticket()
        Job.objects.all().delete()

    def test_reply_becomes_comment_with_attachment(self):
        raw = mail(f"Re: Nowy komentarz w zgłoszeniu {self.ticket.number}", "Załączam protokół.\n\n> cytat",
                   sender="T@TEST.local", attachment=("protokol.pdf", b"%PDF"))
        record = services.process(raw)
        self.assertEqual((record.result, record.user, record.ticket), (R.COMMENT, self.tech, self.ticket))
        comment = Comment.objects.for_entity(self.ticket).get()
        self.assertEqual((comment.author, comment.body), (self.tech, "Załączam protokół."))
        self.assertEqual(Attachment.objects.for_entity(self.ticket).get().original_name, "protokol.pdf")
        # zwykłe powiadomienie o komentarzu do zgłaszającego
        self.assertEqual([j.payload["to"] for j in Job.objects.filter(kind="send_email")], ["z@test.local"])
        self.assertIsNone(services.process(raw))  # ta sama wiadomość drugi raz: pominięta

    def test_unknown_sender_rejected(self):
        record = services.process(mail(f"Re: {self.ticket.number}", "spam", sender="obcy@internet.example"))
        self.assertEqual(record.result, R.REJECTED)
        self.assertFalse(Comment.objects.exists())
        self.assertFalse(Job.objects.exists())  # bez odpowiedzi do obcych

    def test_user_without_access_rejected(self):
        record = services.process(mail(f"Re: {self.ticket.number}", "hej", sender="o@test.local"))
        self.assertEqual(record.result, R.REJECTED)
        self.assertFalse(Comment.objects.exists())

    def test_auto_reply_ignored(self):
        record = services.process(mail(f"Automatyczna odpowiedź: {self.ticket.number}", "Jestem na urlopie",
                                       sender="t@test.local", headers={"Auto-Submitted": "auto-replied"}))
        self.assertEqual(record.result, R.IGNORED)
        self.assertFalse(Comment.objects.exists())

    def test_new_ticket_disabled_by_default(self):
        record = services.process(mail("Nie działa drukarka", "Pomocy", sender="z@test.local"))
        self.assertEqual(record.result, R.REJECTED)

    def test_new_ticket_by_mail(self):
        Asset.objects.filter(pk=self.hall_a.pk).update(code="HALA-A")
        with self.settings(PSOZ_MAIL_TICKET_TYPE="awaria", PSOZ_MAIL_ASSET="HALA-A"):
            record = services.process(mail("Cieknie kran", "W łazience na 1 piętrze", sender="z@test.local"))
        self.assertEqual(record.result, R.TICKET)
        ticket = Ticket.objects.get(title="Cieknie kran")
        self.assertEqual((ticket.reporter, ticket.asset), (self.reporter, self.hall_a))
        confirmation = Job.objects.filter(kind="send_email", payload__to="z@test.local").get()
        self.assertIn(ticket.number, confirmation.payload["subject"])

    def test_new_ticket_without_permission(self):
        Asset.objects.filter(pk=self.hall_b.pk).update(code="HALA-B")
        with self.settings(PSOZ_MAIL_TICKET_TYPE="awaria", PSOZ_MAIL_ASSET="HALA-B"):
            record = services.process(mail("Cieknie", "x", sender="z@test.local"))
        self.assertEqual(record.result, R.REJECTED)

    def test_imap_fetch_marks_seen(self):
        raw = mail(f"Re: {self.ticket.number}", "Zrobione", sender="t@test.local")
        fake = FakeIMAP({b"7": raw})
        with self.settings(PSOZ_IMAP_DONE_FOLDER="Przetworzone"):
            self.assertEqual(imap.fetch(connection_factory=lambda: fake), 1)
        self.assertIn(("STORE", b"7", "+FLAGS", "(\\Seen)"), fake.calls)
        self.assertIn(("COPY", b"7", "Przetworzone"), fake.calls)
        self.assertTrue(fake.expunged and fake.logged_out)
        self.assertEqual(Comment.objects.for_entity(self.ticket).get().body, "Zrobione")


class FakeIMAP:
    def __init__(self, messages):
        self.messages = messages
        self.calls = []
        self.expunged = self.logged_out = False

    def select(self, folder):
        return "OK", [b"1"]

    def uid(self, command, *args):
        self.calls.append((command, *args))
        if command == "SEARCH":
            return "OK", [b" ".join(self.messages)]
        if command == "FETCH":
            return "OK", [(b"1 (UID 7 BODY[] {100}", self.messages[args[0]]), b")"]
        return "OK", [b""]

    def expunge(self):
        self.expunged = True

    def logout(self):
        self.logged_out = True
