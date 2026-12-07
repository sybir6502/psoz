"""Rozbiór e-maila: nadawca, treść bez cytatu, załączniki, rozpoznanie wiadomości automatycznych."""

import re
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr

from django.utils.html import strip_tags

TICKET_NUMBER = re.compile(r"\b(\d{4}-\d{5})\b")

# Początek cytowanej wiadomości w odpowiedzi (Outlook, Gmail, Thunderbird; PL i EN).
QUOTE_MARKERS = [
    re.compile(r"^-{2,}\s*(Original Message|Wiadomość oryginalna|Oryginalna wiadomość)", re.I),
    re.compile(r"^_{10,}\s*$"),
    re.compile(r"^(W dniu|Dnia|On)\b.+(napisał|napisała|napisał\(a\)|wrote)\s*:?\s*$", re.I),
    re.compile(r"^(Od|From)\s*:\s.+", re.I),
    re.compile(r"^-- ?$"),  # podpis
    re.compile(r"^PSOZ · wiadomość wysłana automatycznie"),
]


class Parsed:
    def __init__(self, raw):
        self.msg = BytesParser(policy=policy.default).parsebytes(raw)
        self.message_id = (self.msg.get("Message-ID") or "").strip()[:500]
        name, address = parseaddr(str(self.msg.get("From", "")))
        self.from_name = name
        self.from_address = address.strip().lower()
        self.subject = str(self.msg.get("Subject", "")).strip()[:500]

    @property
    def ticket_number(self):
        match = TICKET_NUMBER.search(self.subject)
        return match.group(1) if match else None

    def is_automatic(self, own_addresses=()):
        """Autoodpowiedzi, zwroty i listy mailingowe: nie odpowiadamy i nie tworzymy zgłoszeń (pętle!)."""
        msg = self.msg
        auto = (msg.get("Auto-Submitted") or "no").strip().lower()
        if auto != "no":
            return True
        if (msg.get("Precedence") or "").strip().lower() in {"bulk", "junk", "list", "auto_reply"}:
            return True
        if msg.get("X-Autoreply") or msg.get("X-Autorespond") or msg.get("List-Id"):
            return True
        if (msg.get("X-Auto-Response-Suppress") or "").strip().lower() in {"all", "oof"}:
            return True
        local = self.from_address.split("@", 1)[0]
        if local in {"mailer-daemon", "postmaster", "noreply", "no-reply"}:
            return True
        return self.from_address in {a.lower() for a in own_addresses if a}

    def text(self):
        part = self.msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        content = part.get_content()
        if part.get_content_type() == "text/html":
            content = re.sub(r"(?is)<(script|style).*?</\1>", "", content)
            content = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", content)
            content = strip_tags(content)
        return content

    def reply_text(self):
        """Nowa treść odpowiedzi, bez cytatu poprzedniej wiadomości i podpisu."""
        lines = []
        for line in self.text().replace("\r\n", "\n").split("\n"):
            stripped = line.strip()
            if stripped.startswith(">"):
                continue
            if any(p.match(stripped) for p in QUOTE_MARKERS):
                break
            lines.append(line.rstrip())
        text = "\n".join(lines).strip()
        return re.sub(r"\n{3,}", "\n\n", text)

    def attachments(self):
        """Lista (nazwa, typ, bajty)."""
        result = []
        for part in self.msg.iter_attachments():
            name = part.get_filename()
            if not name:
                continue
            payload = part.get_payload(decode=True) or b""
            result.append((name[:255], part.get_content_type()[:100], payload))
        return result
