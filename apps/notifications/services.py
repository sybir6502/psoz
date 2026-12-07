"""Powiadomienia e-mail o zdarzeniach w zgłoszeniach.

Zasady:
- odbiorcy: zgłaszający, osoba przypisana, użytkownicy przypisanej firmy;
  bez autora zdarzenia i bez osób bez adresu e-mail;
- każdy odbiorca musi mieć prawo zobaczyć zgłoszenie, a treść wewnętrzna trafia
  tylko do osób z prawem do wpisów wewnętrznych (nic nie wycieka mailem);
- każdy dostaje osobną wiadomość (adresy innych odbiorców nie są ujawniane);
- wysyłka po zatwierdzeniu transakcji; błąd SMTP nie psuje operacji, tylko trafia do logu.

W etapie 2 wysyłka przejdzie do workera w tle.
"""

import logging

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)

SUBJECTS = {
    "created": "Nowe zgłoszenie {number}: {title}",
    "transition": "Zgłoszenie {number}: {state}",
    "assigned": "Przypisano zgłoszenie {number}: {title}",
    "comment": "Nowy komentarz w zgłoszeniu {number}",
}


def recipients_for(ticket, actor, internal=False):
    from django.contrib.auth import get_user_model

    from apps.tickets.services import can_see_internal, can_view

    User = get_user_model()
    candidates = {ticket.reporter_id, ticket.assignee_id}
    if ticket.assignee_company_id:
        candidates |= set(
            User.objects.filter(company_id=ticket.assignee_company_id, is_active=True).values_list("pk", flat=True)
        )
    candidates.discard(None)
    if actor is not None:
        candidates.discard(actor.pk)

    result = []
    for user in User.objects.filter(pk__in=candidates, is_active=True).exclude(email=""):
        if not can_view(user, ticket):
            continue
        if internal and not can_see_internal(user, ticket):
            continue
        result.append(user)
    return result


def notify_ticket(ticket, event, actor, transition=None, comment=None):
    internal = bool(comment and comment.is_internal)
    if event == "comment" and comment is None:
        return
    recipients = recipients_for(ticket, actor, internal=internal)
    if not recipients:
        return

    ticket_url = settings.PSOZ_BASE_URL.rstrip("/") + ticket.get_absolute_url()
    subject = SUBJECTS[event].format(number=ticket.number, title=ticket.title, state=ticket.state.name)
    context = {
        "ticket": ticket,
        "event": event,
        "actor": actor,
        "transition": transition,
        "comment": comment,
        "url": ticket_url,
    }
    body = render_to_string("notifications/ticket.txt", context)
    messages = [
        EmailMessage(subject=subject, body=body, to=[user.email], from_email=settings.DEFAULT_FROM_EMAIL)
        for user in recipients
    ]
    transaction.on_commit(lambda: _send(messages))


def _send(messages):
    from django.core.mail import get_connection

    try:
        with get_connection() as connection:
            connection.send_messages(messages)
    except Exception:  # noqa: BLE001 - powiadomienie nie może zepsuć obsługi zgłoszenia
        logger.exception("Nie udało się wysłać powiadomień e-mail (%s wiadomości)", len(messages))
