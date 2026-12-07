"""Akcje reguł. Każda akcja zwraca opis tego, co zrobiła (albo zrobiłaby w symulacji)."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.template import Context, Template, TemplateSyntaxError

from apps.access import permissions as perms
from apps.access import services as access

ACTION_TYPES = [
    ("create_ticket", "utwórz zgłoszenie"),
    ("notify", "wyślij e-mail"),
    ("comment", "dodaj komentarz"),
    ("set_priority", "zmień priorytet zgłoszenia"),
    ("assign", "przypisz zgłoszenie"),
    ("transition", "zmień stan zgłoszenia"),
    ("set_attribute", "ustaw atrybut obiektu"),
]
TICKET_ONLY = {"set_priority", "assign", "transition"}

RECIPIENT_HELP = (
    "Oddziel przecinkami: zglaszajacy, przypisany, firma, rola:KOD_ROLI, uzytkownik:LOGIN, email:ADRES. "
    "„rola:” to osoby z tą rolą w zakresie obiektu."
)


class ActionError(Exception):
    pass


def render(text, data):
    if not text:
        return ""
    try:
        return Template("{% autoescape off %}" + text + "{% endautoescape %}").render(Context(data)).strip()
    except TemplateSyntaxError as exc:
        raise ActionError(f"Błąd w szablonie: {exc}") from exc


def validate_action(action):
    """Zwraca listę błędów konfiguracji akcji (używane w edytorze)."""
    errors = []
    kind = action.get("type")
    if kind not in dict(ACTION_TYPES):
        return [f"Nieznany rodzaj akcji: {kind}"]
    required = {
        "create_ticket": ["ticket_type", "title"],
        "notify": ["recipients", "subject"],
        "comment": ["message"],
        "set_priority": ["priority"],
        "transition": ["transition"],
        "set_attribute": ["attribute", "value"],
    }.get(kind, [])
    for key in required:
        if not str(action.get(key) or "").strip():
            errors.append(f"{dict(ACTION_TYPES)[kind]}: brak pola „{key}”.")
    if kind == "assign" and not (action.get("user") or action.get("company") or action.get("clear")):
        errors.append("przypisz: wskaż osobę lub firmę.")
    for key in ("title", "subject", "message", "value", "description"):
        if action.get(key):
            try:
                Template(action[key])
            except TemplateSyntaxError as exc:
                errors.append(f"Błąd w szablonie „{key}”: {exc}")
    return errors


def execute(action, obj, data, dry_run=False):
    from apps.tickets.models import Ticket

    kind = action["type"]
    ticket = obj if isinstance(obj, Ticket) else None
    asset = obj.asset if ticket else obj
    if kind in TICKET_ONLY and ticket is None:
        raise ActionError(f"Akcja „{kind}” dotyczy tylko zgłoszeń.")
    return globals()[f"_{kind}"](action, ticket, asset, data, dry_run)


def _create_ticket(action, ticket, asset, data, dry_run):
    from apps.tickets import services as tickets
    from apps.tickets.models import State, Ticket, TicketType

    ticket_type = TicketType.objects.filter(code=action["ticket_type"]).first()
    if ticket_type is None:
        raise ActionError(f"Nie ma typu zgłoszenia „{action['ticket_type']}”.")
    if action.get("skip_if_open", True):
        existing = (
            Ticket.objects.filter(asset=asset, ticket_type=ticket_type)
            .exclude(state__category=State.Category.CLOSED)
            .first()
        )
        if existing:
            return f"pominięto: otwarte zgłoszenie {existing.number} już istnieje"
    title = render(action["title"], data)[:200] or ticket_type.name
    if dry_run:
        return f"utworzyłoby zgłoszenie „{title}” ({ticket_type})"
    try:
        created = tickets.create_ticket(
            None,
            ticket_type=ticket_type,
            asset=asset,
            title=title,
            description=render(action.get("description", ""), data),
            priority=int(action.get("priority") or Ticket.Priority.NORMAL),
            system=True,
        )
    except ValidationError as exc:
        raise ActionError(" ".join(exc.messages)) from exc
    return f"utworzono zgłoszenie {created.number}"


def resolve_recipients(spec, ticket, asset):
    """Lista (adres, użytkownik|None). Użytkownicy muszą móc zobaczyć byt, którego dotyczy wiadomość."""
    from apps.tickets import services as tickets

    User = get_user_model()
    users, emails = set(), set()
    for item in [s.strip() for s in str(spec).split(",") if s.strip()]:
        key, _, value = item.partition(":")
        key = key.strip().lower()
        value = value.strip()
        if key == "zglaszajacy" and ticket and ticket.reporter_id:
            users.add(ticket.reporter_id)
        elif key == "przypisany" and ticket and ticket.assignee_id:
            users.add(ticket.assignee_id)
        elif key == "firma" and ticket and ticket.assignee_company_id:
            users.update(User.objects.filter(company_id=ticket.assignee_company_id).values_list("pk", flat=True))
        elif key == "rola" and value:
            users.update(u.pk for u in access.users_with_role(value, asset))
        elif key == "uzytkownik" and value:
            users.update(User.objects.filter(username__iexact=value).values_list("pk", flat=True))
        elif key == "email" and "@" in value:
            emails.add(value)
        else:
            raise ActionError(f"Nieznany odbiorca: „{item}”.")

    result = []
    for user in User.objects.filter(pk__in=users, is_active=True).exclude(email=""):
        allowed = tickets.can_view(user, ticket) if ticket else access.has_perm(user, perms.ASSET_VIEW, asset)
        if allowed:
            result.append((user.email, user))
    known = {address.lower() for address, _ in result}
    result.extend((address, None) for address in sorted(emails) if address.lower() not in known)
    return result


def _notify(action, ticket, asset, data, dry_run):
    from apps.notifications.services import queue_email

    recipients = resolve_recipients(action["recipients"], ticket, asset)
    if not recipients:
        return "brak odbiorców (nikt z listy nie ma dostępu albo adresu e-mail)"
    subject = render(action["subject"], data)
    body = render(action.get("message", ""), data)
    url = data.get("ticket", data.get("asset", {})).get("url", "")
    if url and url not in body:
        body = f"{body}\n\nSzczegóły: {url}"
    addresses = ", ".join(address for address, _ in recipients)
    if dry_run:
        return f"wysłałoby e-mail „{subject}” do: {addresses}"
    for address, _ in recipients:
        queue_email(address, subject, body + "\n\n-- \nPSOZ · wiadomość z reguły automatycznej")
    return f"wysłano e-mail „{subject}” do: {addresses}"


def _comment(action, ticket, asset, data, dry_run):
    from apps.activity.models import Comment

    body = render(action["message"], data)
    internal = bool(action.get("internal", True))
    if dry_run:
        return f"dodałoby komentarz: {body[:80]}"
    Comment.objects.create(entity=ticket or asset, author=None, body=body, is_internal=internal)
    return "dodano komentarz"


def _set_priority(action, ticket, asset, data, dry_run):
    from apps.tickets.models import Ticket, TicketEvent

    priority = int(action["priority"])
    if ticket.priority == priority:
        return "priorytet bez zmian"
    label = Ticket.Priority(priority).label
    if dry_run:
        return f"zmieniłoby priorytet na: {label}"
    old = ticket.get_priority_display()
    ticket.priority = priority
    ticket.save(update_fields=["priority", "updated_at"])
    TicketEvent.objects.create(ticket=ticket, kind=TicketEvent.Kind.EDITED, data={"fields": [f"priorytet: {old} → {label}"]})
    return f"zmieniono priorytet na: {label}"


def _assign(action, ticket, asset, data, dry_run):
    from apps.accounts.models import Company
    from apps.tickets import services as tickets

    User = get_user_model()
    user = company = None
    if action.get("user"):
        user = User.objects.filter(username__iexact=action["user"], is_active=True).first()
        if user is None:
            raise ActionError(f"Nie ma aktywnego użytkownika „{action['user']}”.")
    if action.get("company"):
        company = Company.objects.filter(name=action["company"], is_active=True).first()
        if company is None:
            raise ActionError(f"Nie ma aktywnej firmy „{action['company']}”.")
    who = ", ".join(str(x) for x in (user, company) if x) or "nikt"
    if dry_run:
        return f"przypisałoby: {who}"
    try:
        tickets.assign(None, ticket, assignee=user, company=company, system=True)
    except ValidationError as exc:
        raise ActionError(" ".join(exc.messages)) from exc
    return f"przypisano: {who}"


def _transition(action, ticket, asset, data, dry_run):
    from apps.tickets import services as tickets

    transition = ticket.workflow.transitions.filter(from_state=ticket.state, name=action["transition"]).first()
    if transition is None:
        return f"pominięto: brak przejścia „{action['transition']}” ze stanu „{ticket.state}”"
    if dry_run:
        return f"zmieniłoby stan na: {transition.to_state}"
    tickets.perform_transition(None, ticket, transition, system=True)
    return f"zmieniono stan na: {transition.to_state}"


def _set_attribute(action, ticket, asset, data, dry_run):
    code = action["attribute"]
    value = render(action["value"], data)
    if not asset.object_type.attribute_definitions.filter(code=code, is_active=True).exists():
        return f"pominięto: typ „{asset.object_type}” nie ma atrybutu „{code}”"
    if dry_run:
        return f"ustawiłoby {code} = {value}"
    asset.attributes = {**asset.attributes, code: value}
    try:
        asset.full_clean()
    except ValidationError as exc:
        raise ActionError(" ".join(exc.messages)) from exc
    asset.save()
    return f"ustawiono {code} = {value}"
