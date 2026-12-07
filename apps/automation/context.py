"""Dane, które widzą warunki i szablony reguł („asset.…”, „ticket.…”)."""

from django.conf import settings
from django.utils import timezone


def asset_context(asset):
    return {
        "id": str(asset.pk),
        "name": asset.name,
        "code": asset.code,
        "type": asset.object_type.code,
        "type_name": asset.object_type.name,
        "active": asset.is_active,
        "depth": asset.depth,
        "attributes": dict(asset.attributes or {}),
        "url": settings.PSOZ_BASE_URL.rstrip("/") + asset.get_absolute_url(),
    }


def _hours(since, now):
    return round((now - since).total_seconds() / 3600, 2) if since else None


def ticket_context(ticket, now):
    return {
        "id": ticket.pk,
        "number": ticket.number,
        "title": ticket.title,
        "type": ticket.ticket_type.code,
        "type_name": ticket.ticket_type.name,
        "state": ticket.state.code,
        "state_name": ticket.state.name,
        "state_category": ticket.state.category,
        "closed": ticket.state.is_closed,
        "priority": ticket.priority,
        "assigned": bool(ticket.assignee_id or ticket.assignee_company_id),
        "assignee": ticket.assignee.username if ticket.assignee_id else "",
        "company": ticket.assignee_company.name if ticket.assignee_company_id else "",
        "reporter": ticket.reporter.username if ticket.reporter_id else "",
        "age_hours": _hours(ticket.created_at, now),
        "hours_in_state": _hours(ticket.state_changed_at, now),
        "hours_since_activity": _hours(ticket.last_activity_at, now),
        "due_date": ticket.due_date.isoformat() if ticket.due_date else None,
        "url": settings.PSOZ_BASE_URL.rstrip("/") + ticket.get_absolute_url(),
    }


def build(obj, now=None):
    from apps.tickets.models import Ticket

    now = now or timezone.now()
    data = {"now": timezone.localtime(now).isoformat(), "today": timezone.localdate(now).isoformat()}
    if isinstance(obj, Ticket):
        data["ticket"] = ticket_context(obj, now)
        data["asset"] = asset_context(obj.asset)
    else:
        data["asset"] = asset_context(obj)
    return data


# Podpowiedzi pól w edytorze warunków.
ASSET_FIELDS = [
    ("asset.name", "obiekt: nazwa"),
    ("asset.code", "obiekt: oznaczenie"),
    ("asset.type", "obiekt: kod typu"),
    ("asset.active", "obiekt: aktywny"),
]
TICKET_FIELDS = [
    ("ticket.type", "zgłoszenie: kod typu"),
    ("ticket.state", "zgłoszenie: kod stanu"),
    ("ticket.state_category", "zgłoszenie: kategoria stanu (new/open/waiting/closed)"),
    ("ticket.priority", "zgłoszenie: priorytet (1–4)"),
    ("ticket.assigned", "zgłoszenie: przypisane (true/false)"),
    ("ticket.assignee", "zgłoszenie: login przypisanej osoby"),
    ("ticket.company", "zgłoszenie: przypisana firma"),
    ("ticket.age_hours", "zgłoszenie: wiek w godzinach"),
    ("ticket.hours_in_state", "zgłoszenie: godzin w bieżącym stanie"),
    ("ticket.hours_since_activity", "zgłoszenie: godzin od ostatniej aktywności"),
    ("ticket.due_date", "zgłoszenie: termin"),
]


def field_suggestions():
    from apps.catalog.models import AttributeDefinition

    fields = list(TICKET_FIELDS) + list(ASSET_FIELDS)
    seen = set()
    for definition in AttributeDefinition.objects.filter(is_active=True).select_related("object_type"):
        key = f"asset.attributes.{definition.code}"
        if key not in seen:
            seen.add(key)
            fields.append((key, f"atrybut: {definition.label} ({definition.object_type.name})"))
    return fields
