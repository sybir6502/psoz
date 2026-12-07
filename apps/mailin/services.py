"""Poczta przychodząca → komentarze i zgłoszenia.

- Odpowiedź na powiadomienie (numer zgłoszenia w temacie, np. „Re: Nowy komentarz w zgłoszeniu 2026-00012”)
  staje się komentarzem nadawcy, z załącznikami.
- Nowa wiadomość bez numeru tworzy zgłoszenie, jeśli ustawiono PSOZ_MAIL_TICKET_TYPE i PSOZ_MAIL_ASSET.
- Nadawca musi być aktywnym użytkownikiem PSOZ (po adresie e-mail) z dostępem do zgłoszenia/obiektu.
  Obcych nie odpisujemy (to byłby spam zwrotny); wszystko trafia do dziennika poczty.
- Wiadomości automatyczne (autoodpowiedzi, zwroty) są pomijane – inaczej dwa automaty potrafią
  odpisywać sobie w nieskończoność.

Uwaga: adres nadawcy da się podrobić. Serwer pocztowy powinien odrzucać pocztę z zewnątrz
podszywającą się pod domenę firmy (SPF/DKIM/DMARC) albo skrzynka PSOZ powinna przyjmować pocztę
tylko z sieci wewnętrznej.
"""

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import transaction

from apps.access import permissions as perms
from apps.access import services as access

from .models import InboundMessage
from .parsing import Parsed

logger = logging.getLogger(__name__)
Result = InboundMessage.Result


def _record(parsed, result, note="", user=None, ticket=None):
    return InboundMessage.objects.create(
        message_id=parsed.message_id,
        from_address=parsed.from_address[:300],
        subject=parsed.subject,
        result=result,
        note=note,
        user=user,
        ticket=ticket,
    )


def _sender(address):
    if not address:
        return None
    users = list(get_user_model().objects.filter(email__iexact=address, is_active=True)[:2])
    return users[0] if len(users) == 1 else None  # adres wspólny dla kilku kont: nie zgadujemy


def _save_attachments(parsed, ticket, user):
    from apps.activity.models import Attachment

    limit = settings.PSOZ_MAX_UPLOAD_MB * 1024 * 1024
    skipped = []
    for name, content_type, payload in parsed.attachments():
        if len(payload) > limit:
            skipped.append(name)
            continue
        Attachment.objects.create(
            entity=ticket, file=ContentFile(payload, name=name), original_name=name, size=len(payload),
            mime_type=content_type, uploaded_by=user,
        )
    return skipped


def _comment(parsed, user, number):
    from apps.activity.models import Comment
    from apps.tickets.models import Ticket
    from apps.tickets.services import can_view, comment_added

    ticket = Ticket.objects.filter(number=number).select_related("asset").first()
    if ticket is None or not can_view(user, ticket):
        return _record(parsed, Result.REJECTED, f"Brak zgłoszenia {number} albo brak do niego dostępu.", user)
    body = parsed.reply_text()
    files = parsed.attachments()
    if not body and not files:
        return _record(parsed, Result.REJECTED, "Pusta odpowiedź.", user, ticket)
    skipped = _save_attachments(parsed, ticket, user)
    if body:
        comment = Comment.objects.create(entity=ticket, author=user, body=body[:10000])
        comment_added(user, ticket, comment)
    note = f"Pominięto za duże pliki: {', '.join(skipped)}" if skipped else ""
    return _record(parsed, Result.COMMENT, note, user, ticket)


def _new_ticket(parsed, user):
    from apps.catalog.models import Asset
    from apps.notifications.services import queue_email
    from apps.tickets.models import TicketType
    from apps.tickets.services import create_ticket

    type_code, asset_ref = settings.PSOZ_MAIL_TICKET_TYPE, settings.PSOZ_MAIL_ASSET
    if not type_code or not asset_ref:
        return _record(parsed, Result.REJECTED, "Brak numeru zgłoszenia w temacie (zakładanie zgłoszeń e-mailem jest wyłączone).", user)
    ticket_type = TicketType.objects.filter(code=type_code, is_active=True).first()
    asset = Asset.objects.filter(code=asset_ref).first()
    if asset is None:
        try:
            asset = Asset.objects.filter(pk=asset_ref).first()
        except Exception:  # noqa: BLE001 - nie-UUID
            asset = None
    if ticket_type is None or asset is None:
        logger.error("Poczta: nieprawidłowe PSOZ_MAIL_TICKET_TYPE/PSOZ_MAIL_ASSET")
        return _record(parsed, Result.ERROR, "Nieprawidłowa konfiguracja typu zgłoszenia lub obiektu dla poczty.", user)
    if not access.has_perm(user, perms.TICKET_CREATE, asset):
        return _record(parsed, Result.REJECTED, "Nadawca nie może tworzyć zgłoszeń dla tego obiektu.", user)
    ticket = create_ticket(
        user,
        ticket_type=ticket_type,
        asset=asset,
        title=(parsed.subject or "Zgłoszenie e-mailem")[:200],
        description=parsed.text().strip()[:20000],
    )
    _save_attachments(parsed, ticket, user)
    url = settings.PSOZ_BASE_URL.rstrip("/") + ticket.get_absolute_url()
    queue_email(
        user.email,
        f"Przyjęto zgłoszenie {ticket.number}: {ticket.title}",
        f"Twoja wiadomość została zarejestrowana jako zgłoszenie {ticket.number}.\n\n"
        f"Odpowiedz na tę wiadomość, aby dodać komentarz.\n\nSzczegóły: {url}\n\n--\nPSOZ · wiadomość wysłana automatycznie\n",
    )
    return _record(parsed, Result.TICKET, "", user, ticket)


def process(raw):
    """Przetwarza jedną wiadomość (bajty RFC 822). Zwraca wpis dziennika albo None, gdy była już przetworzona."""
    parsed = Parsed(raw)
    if not parsed.message_id:
        import hashlib

        parsed.message_id = "<bez-id-" + hashlib.sha256(raw).hexdigest()[:40] + ">"
    if InboundMessage.objects.filter(message_id=parsed.message_id).exists():
        return None
    if parsed.is_automatic(own_addresses=[settings.DEFAULT_FROM_EMAIL, settings.PSOZ_IMAP_USER]):
        return _record(parsed, Result.IGNORED, "Wiadomość automatyczna.")
    user = _sender(parsed.from_address)
    if user is None:
        return _record(parsed, Result.REJECTED, "Nadawca nie jest (jednoznacznie) użytkownikiem PSOZ.")
    try:
        with transaction.atomic():
            number = parsed.ticket_number
            return _comment(parsed, user, number) if number else _new_ticket(parsed, user)
    except Exception as exc:  # noqa: BLE001 - jeden zły e-mail nie może blokować skrzynki
        logger.exception("Poczta: błąd przetwarzania %s", parsed.message_id)
        return _record(parsed, Result.ERROR, f"{type(exc).__name__}: {exc}"[:2000], user)


def is_configured():
    return bool(settings.PSOZ_IMAP_HOST and settings.PSOZ_IMAP_USER)
